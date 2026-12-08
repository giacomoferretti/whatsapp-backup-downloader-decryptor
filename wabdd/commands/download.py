# Copyright 2024 Giacomo Ferretti
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from __future__ import annotations

import json
import pathlib
import sys
import threading
from typing import Dict, Optional, Tuple

import click
from rich.console import Console, Group
from rich.live import Live
from rich.progress import (
    BarColumn,
    DownloadColumn,
    Progress,
    TaskID,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
    TimeRemainingColumn,
    TransferSpeedColumn,
)

from ..backups import BackupInfo
from ..constants import BACKUP_FOLDER
from ..downloader import (
    FILES_LIST_FILE,
    METADATA_FILE,
    Downloader,
    DownloadEvents,
    DownloadResult,
    RemoteFile,
    database_formats,
    list_remote_files,
    write_manifest,
)
from ..utils import crop_string, sizeof_fmt
from ..wabackup import ApiError, AuthError, WaBackup
from .common import auth_options, backup_warnings, choose_backups, fail, fetch_backups, selection_options

console = Console()


class RichDownloadEvents(DownloadEvents):
    """Show overall progress plus a bar for each file in flight."""

    def __init__(self, overall: Progress, files: Progress):
        self.overall = overall
        self.files = files
        self.overall_task: Optional[TaskID] = None
        self.file_tasks: Dict[str, Tuple[TaskID, int]] = {}
        self.lock = threading.Lock()

    def on_start(self, total_files: int, total_bytes: int) -> None:
        self.overall_task = self.overall.add_task("Files", total=total_files)

    def on_file_start(self, file: RemoteFile) -> None:
        name = crop_string(file.relative_path.split("/")[-1], 28)
        with self.lock:
            self.file_tasks[file.remote_path] = (self.files.add_task(name, total=file.size), 0)

    def on_file_progress(self, file: RemoteFile, nbytes: int) -> None:
        with self.lock:
            task = self.file_tasks.get(file.remote_path)
        if task:
            self.files.update(task[0], advance=nbytes)

    def on_file_retry(self, file: RemoteFile, attempt: int, error: str) -> None:
        with self.lock:
            task = self.file_tasks.get(file.remote_path)
        if task:
            self.files.reset(task[0])
        self.files.console.print(f"[yellow]Retrying {file.relative_path} (attempt {attempt + 1}): {error}")

    def on_file_done(self, file: RemoteFile, status: str, error: Optional[str] = None) -> None:
        with self.lock:
            task = self.file_tasks.pop(file.remote_path, None)
        if task:
            self.files.remove_task(task[0])
        if error:
            self.files.console.print(f"[red]Failed: {file.relative_path}: {error}")
        if self.overall_task is not None:
            self.overall.update(self.overall_task, advance=1)


def print_backup_header(backup: BackupInfo) -> None:
    console.print(f"[bold]Backup {backup.phone_number}[/]  (last updated {backup.update_time:%Y-%m-%d %H:%M} UTC)")
    console.print(f"  Size: {sizeof_fmt(backup.total_size)}", end="")
    if backup.chat_db_size is not None:
        console.print(f", chats {sizeof_fmt(backup.chat_db_size)}", end="")
    console.print(f"   Encryption: {backup.encryption_label}")
    for note in backup_warnings(backup):
        console.print(f"  [yellow]Note:[/] {note}")


def print_result(result: DownloadResult, output_dir: pathlib.Path) -> None:
    parts = [f"{result.downloaded} downloaded ({sizeof_fmt(result.bytes_downloaded)})"]
    if result.already_downloaded:
        parts.append(f"{result.already_downloaded} already present")
    if result.excluded:
        parts.append(f"{result.excluded} excluded")
    if result.failed:
        parts.append(f"{len(result.failed)} failed")
    if result.not_started:
        parts.append(f"{result.not_started} not started")
    colour = "green" if result.ok else "red"
    console.print(f"[{colour}]{', '.join(parts)} of {result.total} files[/] -> {output_dir}")

    if result.fatal_error:
        console.print(f"[red]Stopped: {result.fatal_error}")
    elif result.cancelled:
        console.print("[yellow]Cancelled. Run the same command again to resume; finished files are kept.")
    if result.failed:
        for path, error in result.failed[:20]:
            console.print(f"  [red]{path}[/]: {error}")
        if len(result.failed) > 20:
            console.print(f"  ... and {len(result.failed) - 20} more")
        console.print("Run the same command again to retry the failed files.")


def download_backup(
    client: WaBackup,
    backup: BackupInfo,
    output_dir: pathlib.Path,
    threads: int,
    exclude: Tuple[str, ...],
    decryption_key,
    save_files_list: bool,
    save_backup_metadata: bool,
    retries: int,
) -> DownloadResult:
    print_backup_header(backup)

    if exclude and backup.encryption != "none" and decryption_key is None:
        console.print(
            "[yellow]Warning:[/] --exclude can't see real file names in an end-to-end encrypted backup "
            "unless you also give --decryption-key-file."
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    if save_backup_metadata:
        with open(output_dir / METADATA_FILE, "w") as f:
            json.dump(backup.metadata, f, separators=(",", ":"))

    with console.status("Retrieving the list of files..."):
        raw_files: list = []
        files = list_remote_files(client, backup, raw_files if save_files_list else None)

    write_manifest(output_dir, backup, files)
    if save_files_list:
        with open(output_dir / FILES_LIST_FILE, "w") as f:
            json.dump(raw_files, f, separators=(",", ":"))

    formats = database_formats(files)
    console.print(
        f"  {len(files)} files, {sizeof_fmt(sum(f.size for f in files))}"
        + (f"; chat database: {', '.join(formats)}" if formats else "")
    )
    console.print(f"Downloading to {output_dir}")

    overall = Progress(
        TextColumn("[bold blue]{task.description}"),
        BarColumn(bar_width=None),
        TextColumn("{task.completed}/{task.total}"),
        TaskProgressColumn(),
        TimeElapsedColumn(),
        console=console,
    )
    per_file = Progress(
        TextColumn("  {task.description}"),
        BarColumn(bar_width=None),
        DownloadColumn(binary_units=True),
        TransferSpeedColumn(),
        TimeRemainingColumn(),
        console=console,
    )
    downloader = Downloader(
        client,
        output_dir,
        threads=threads,
        exclude=exclude,
        decryption_key=decryption_key,
        retries=retries,
        events=RichDownloadEvents(overall, per_file),
    )
    with Live(Group(overall, per_file), console=console, refresh_per_second=8):
        result = downloader.run(files)
    if not console.is_terminal:
        console.print()  # Live leaves its last frame without a line break when output isn't a terminal

    print_result(result, output_dir)
    return result


def load_key(path: Optional[str]):
    if not path:
        return None
    from wa_crypt_tools.lib.key.key15 import Key15

    with open(path) as f:
        text = "".join(f.read().split())
    try:
        key_bytes = bytes.fromhex(text)
    except ValueError:
        fail("The key file must contain the 64-digit key as hexadecimal characters")
    if len(key_bytes) != 32:
        fail("The key must be 64 hexadecimal digits (32 bytes) long")
    return Key15(keyarray=key_bytes)


@click.command(name="download")
@auth_options
@selection_options
@click.option(
    "--output",
    help="Folder for the backup (only with a single backup). Default: backups/<phone>_<date>.",
)
@click.option(
    "--output-dir",
    default=BACKUP_FOLDER,
    show_default=True,
    help="Parent folder; each backup goes into <phone>_<date> inside it.",
)
@click.option("--threads", help="Files to download at the same time.", default=8, show_default=True)
@click.option("--retries", help="Retries per file after a network error.", default=3, show_default=True)
@click.option("--save-files-list", is_flag=True, default=False, help="Also save the raw file list to files.json.")
@click.option(
    "--save-backup-metadata/--no-save-backup-metadata",
    default=True,
    show_default=True,
    help="Save the backup's metadata to metadata.json.",
)
@click.option(
    "--exclude",
    "exclude_pattern",
    multiple=True,
    help='Skip files matching a pattern, e.g. "Media/WhatsApp Video/*". Repeatable.',
)
@click.option("--decryption-key-file", help="64-digit key file, to see real file names when excluding.")
def download(
    client: WaBackup,
    wanted: Tuple[str, ...],
    select_all: bool,
    include_uploading: bool,
    output: Optional[str],
    output_dir: str,
    threads: int,
    retries: int,
    save_files_list: bool,
    save_backup_metadata: bool,
    exclude_pattern: Tuple[str, ...],
    decryption_key_file: Optional[str],
):
    """Download WhatsApp backups from Google Drive (read-only: nothing is changed on Google)."""
    decryption_key = load_key(decryption_key_file)
    backups = fetch_backups(client)
    chosen = choose_backups(backups, wanted, select_all, include_uploading)

    if output and len(chosen) > 1:
        fail("--output works with a single backup; use --output-dir for several")

    all_ok = True
    for i, backup in enumerate(chosen):
        if i:
            console.print()
        target = pathlib.Path(output) if output else pathlib.Path(output_dir) / backup.folder_name
        if target.exists() and not target.is_dir():
            fail(f"{target} is not a folder")
        try:
            result = download_backup(
                client,
                backup,
                target,
                threads,
                exclude_pattern,
                decryption_key,
                save_files_list,
                save_backup_metadata,
                retries,
            )
        except (AuthError, ApiError) as e:
            fail(str(e))
        all_ok = all_ok and result.ok
        if result.cancelled or result.fatal_error:
            break

    if all_ok:
        if any(b.encryption != "none" for b in chosen):
            console.print("Next: wabdd decrypt --key-file YOUR_KEY_FILE dump <folder>")
        console.print("Check the files any time with: wabdd verify <folder>")
    sys.exit(0 if all_ok else 1)
