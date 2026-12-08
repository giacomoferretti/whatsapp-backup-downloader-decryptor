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

import json

import click
from rich.console import Console
from rich.table import Table

from ..utils import sizeof_fmt
from ..wabackup import WaBackup
from .common import auth_options, backup_warnings, fetch_backups


def _num(value) -> str:
    return "-" if value is None else f"{value:,}"


@click.command(name="list")
@auth_options
@click.option("--json", "as_json", is_flag=True, default=False, help="Print machine-readable JSON.")
def list_backups(client: WaBackup, as_json: bool):
    """Show the WhatsApp backups in the Google account (reads nothing but their descriptions)."""
    backups = fetch_backups(client)

    if as_json:
        click.echo(json.dumps([b.summary() for b in backups], indent=2))
        return

    console = Console()
    if not backups:
        console.print("No WhatsApp backups found in this Google account.")
        return

    table = Table(title="WhatsApp backups in this Google account")
    table.add_column("Phone number", style="bold")
    table.add_column("Last backup (UTC)")
    table.add_column("Size", justify="right")
    table.add_column("Messages", justify="right")
    table.add_column("Media files", justify="right")
    table.add_column("Encryption")
    table.add_column("Status")
    for b in backups:
        table.add_row(
            b.phone_number,
            f"{b.update_time:%Y-%m-%d %H:%M}",
            sizeof_fmt(b.total_size),
            _num(b.messages),
            _num(b.media_files),
            b.encryption_label,
            "[yellow]Upload unfinished[/]" if b.uploading else "[green]Complete[/]",
        )
    console.print(table)

    for b in backups:
        for note in backup_warnings(b):
            console.print(f"[bold]{b.phone_number}[/]: {note}")

    ids = " ".join(f"--backup {b.id}" for b in backups[:1])
    extra = " --include-uploading" if any(b.uploading for b in backups) else ""
    console.print(f"\nDownload one with: wabdd download {ids}{extra}   (or --all)")
