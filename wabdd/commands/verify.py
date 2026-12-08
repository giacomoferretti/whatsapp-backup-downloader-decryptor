# Copyright 2026 wabdd contributors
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
from rich.progress import BarColumn, Progress, TaskProgressColumn, TextColumn

from ..backups import BackupSelectionError, select_backups
from ..downloader import list_remote_files
from ..verify import guess_backup_id, load_manifest, verify_folder
from .common import build_client, fail, fetch_backups

console = Console()


@click.command(name="verify")
@click.argument("folder", type=click.Path(exists=True, file_okay=False))
@click.option("--online", is_flag=True, default=False, help="Check against Google's list instead of manifest.json.")
@click.option("--backup", "-b", "backup_id", metavar="PHONE", help="Which backup FOLDER holds (if not in its name).")
@click.option("--account", "-a", metavar="EMAIL", help="Google account, for --online or folders without a manifest.")
@click.option("--master-token", metavar="FILE", help="Master token file.")
@click.option("--token-file", metavar="FILE", help="Access token file.")
def verify(
    folder: str,
    online: bool,
    backup_id: Optional[str],
    account: Optional[str],
    master_token: Optional[str],
    token_file: Optional[str],
):
    """Check that every file in a downloaded backup FOLDER is present and intact (MD5 checksums).

    Works offline with the manifest.json saved by `wabdd download`; folders downloaded by older versions
    are checked against Google's list (sign-in needed).
    """
    path = pathlib.Path(folder)
    manifest = None if online else load_manifest(path)

    if manifest is not None:
        summary, files = manifest
        console.print(f"Checking {len(files)} files against manifest.json (backup {summary.get('phone_number', '?')})")
    else:
        if not online:
            console.print("No manifest.json in this folder: checking against Google's list instead.")
        wanted = backup_id or guess_backup_id(path)
        if not wanted:
            fail("Can't tell which backup this folder holds; add --backup PHONE")
        client = build_client(account, master_token, token_file)
        try:
            backup = select_backups(fetch_backups(client), [wanted])[0]
        except BackupSelectionError as e:
            fail(str(e))
        with console.status("Retrieving the list of files..."):
            files = list_remote_files(client, backup)
        console.print(f"Checking {len(files)} files against Google's list (backup {backup.phone_number})")

    progress = Progress(
        TextColumn("[bold blue]Verifying"), BarColumn(bar_width=None), TaskProgressColumn(), console=console
    )
    with progress:
        task = progress.add_task("verify", total=len(files))
        result = verify_folder(path, files, lambda done, total: progress.update(task, completed=done))

    if result.passed:
        console.print(f"[green]All {result.ok} files are present and intact.")
    else:
        console.print(
            f"[red]{result.ok} OK, {len(result.missing)} missing, {len(result.mismatched)} damaged "
            f"of {result.checked} files."
        )
        for label, paths in (("Missing", result.missing), ("Damaged", result.mismatched)):
            for p in paths[:20]:
                console.print(f"  {label}: {p}")
            if len(paths) > 20:
                console.print(f"  ... and {len(paths) - 20} more {label.lower()}")
        console.print("Run `wabdd download` again with the same options to fetch them; good files are skipped.")
    sys.exit(0 if result.passed else 1)
