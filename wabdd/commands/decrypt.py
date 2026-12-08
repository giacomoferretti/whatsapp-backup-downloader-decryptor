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

import pathlib
import sys
from typing import Optional

import click
from rich.console import Console
from rich.progress import BarColumn, Progress, TaskProgressColumn, TextColumn, TimeElapsedColumn

from ..decryptor import DecryptEvents, Decryptor, KeyFormatError, WrongKeyError, parse_key, scan_folder

console = Console()


class RichDecryptEvents(DecryptEvents):
    def __init__(self, progress: Progress):
        self.progress = progress
        self.task = None

    def on_start(self, total_files: int) -> None:
        self.task = self.progress.add_task("Decrypting", total=total_files)

    def on_file_done(self, file: pathlib.Path, ok: bool, error: Optional[str] = None) -> None:
        if not ok:
            self.progress.console.print(f"[red]Failed: {file.name}: {error}")
        self.progress.update(self.task, advance=1)


@click.group()
@click.option("--key", help="The 64-digit key. Prefer --key-file: a key typed here stays in your shell history.")
@click.option("--key-file", help="File containing the 64-digit key.", default=None)
@click.pass_context
def decrypt(ctx, key, key_file):
    """Decrypt an end-to-end encrypted backup downloaded with `wabdd download`."""
    if key is None and key_file is None:
        console.print("[red]Error:[/] give --key-file (or --key)")
        sys.exit(1)

    if key is not None and key_file is not None:
        console.print("[red]Error:[/] give --key-file or --key, not both")
        sys.exit(1)

    if key_file is not None:
        try:
            with open(key_file, "r") as f:
                key = f.read()
        except OSError as e:
            console.print(f"[red]Error:[/] {e}")
            sys.exit(1)

    try:
        ctx.obj = parse_key(key)
    except KeyFormatError as e:
        console.print(f"[red]Error:[/] {e}")
        sys.exit(1)


@decrypt.command(name="dump")
@click.argument("folder", type=click.Path(exists=True, file_okay=False))
@click.option("--output", help="Output folder. Default: <folder>-decrypted", default=None)
@click.option("--threads", help="Files to decrypt at the same time.", default=2, show_default=True)
@click.option("--ignore-metadata-errors", is_flag=True, help="Continue decryption even when metadata files are missing")
@click.pass_obj
def cmd_decrypt_dump(obj, folder, output, threads, ignore_metadata_errors):
    """Decrypt every .crypt15 / .mcrypt1 file in FOLDER."""
    key = obj
    folder = pathlib.Path(folder)
    output = pathlib.Path(output) if output else pathlib.Path(f"{folder}-decrypted")

    # Check for correct dump structure
    if not (folder / "Databases").is_dir():
        console.print(f"[red]Error:[/] {folder / 'Databases'} not found. Is this a folder made by `wabdd download`?")
        sys.exit(1)

    scan = scan_folder(folder)
    if not scan.encrypted:
        if scan.legacy_databases:
            console.print(
                "[yellow]This is a standard backup (.crypt14), not an end-to-end encrypted one.[/]\n"
                "Its key is kept by WhatsApp, so it can't be decrypted with a 64-digit key.\n"
                "- Photos, voice notes and documents in Media/ are ordinary files: open them directly.\n"
                "- To read the chats, restore the backup on a phone with WhatsApp registered to the same number."
            )
        else:
            console.print("[yellow]No encrypted files (.crypt15, .mcrypt1) found in this folder.")
        sys.exit(1)

    if scan.other:
        console.print(f"{len(scan.other)} files are not encrypted and are left as they are.")

    progress = Progress(
        TextColumn("[bold blue]{task.description}"),
        BarColumn(bar_width=None),
        TextColumn("{task.completed}/{task.total}"),
        TaskProgressColumn(),
        TimeElapsedColumn(),
        console=console,
    )
    decryptor = Decryptor(key, folder, output, threads, ignore_metadata_errors, RichDecryptEvents(progress))

    # Try the key on the chat database before writing anything
    try:
        with console.status("Checking the key..."):
            checked = decryptor.check_key(scan.encrypted)
    except WrongKeyError as e:
        console.print(
            f"[red]This key doesn't open this backup[/] ({e}).\n"
            "Nothing was decrypted. Each phone number has its own 64-digit key: check it's the key for "
            "this backup's number and that all 64 characters were copied."
        )
        sys.exit(1)
    if checked is not None:
        console.print(f"[green]Key checked:[/] it opens {checked.name}.")

    with progress:
        result = decryptor.run(scan.encrypted)

    colour = "green" if result.ok else "red"
    console.print(f"[{colour}]{result.decrypted} of {result.total} files decrypted[/] -> {output}")
    if result.failed:
        for path, error in result.failed[:20]:
            console.print(f"  [red]{path}[/]: {error}")
        if len(result.failed) > 20:
            console.print(f"  ... and {len(result.failed) - 20} more")
    if result.cancelled:
        console.print("[yellow]Cancelled.")
    sys.exit(0 if result.ok else 1)
