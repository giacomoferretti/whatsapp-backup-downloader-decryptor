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

"""Options and helpers shared by the commands that talk to Google."""

from __future__ import annotations

import functools
import sys
from typing import List, Optional, Sequence

import click

from .. import credentials
from ..backups import BackupInfo, BackupSelectionError, load_backups, select_backups
from ..wabackup import ApiError, AuthError, WaBackup


def fail(message: str, code: int = 1):
    click.secho(f"Error: {message}", fg="red", err=True)
    sys.exit(code)


def auth_options(f):
    """--account / --master-token / --token-file, resolved into a ready WaBackup client as ``client``."""

    @click.option(
        "--account",
        "-a",
        metavar="EMAIL",
        help="Google account saved with `wabdd token` (system credential store or tokens/ folder).",
    )
    @click.option("--master-token", metavar="FILE", help="Master token file (from older wabdd versions).")
    @click.option("--token-file", metavar="FILE", help="Short-lived access token file.")
    @functools.wraps(f)
    def wrapper(*args, account=None, master_token=None, token_file=None, **kwargs):
        kwargs["client"] = build_client(account, master_token, token_file)
        return f(*args, **kwargs)

    return wrapper


def build_client(account: Optional[str], master_token_file: Optional[str], token_file: Optional[str]) -> WaBackup:
    try:
        if master_token_file or token_file:
            creds = credentials.load_files(master_token_file, token_file)
        elif account:
            creds = credentials.load(account)
            if creds is None:
                fail(f"No saved sign-in for {account}. Run `wabdd token {account}` first.")
        else:
            saved = credentials.find_saved_accounts()
            if len(saved) == 1:
                creds = credentials.load_files(str(saved[0]))
            else:
                fail(
                    "Tell me which Google account to use: --account EMAIL (or sign in first with `wabdd token EMAIL`)."
                )
    except FileNotFoundError as e:
        fail(str(e))

    return WaBackup(creds.auth_token, creds.master_token, creds.android_id)


def selection_options(f):
    f = click.option(
        "--include-uploading",
        is_flag=True,
        default=False,
        help="Also use backups whose last upload never finished (common when Google storage is full).",
    )(f)
    f = click.option("--all", "select_all", is_flag=True, default=False, help="Use every backup in the account.")(f)
    f = click.option(
        "--backup",
        "-b",
        "wanted",
        multiple=True,
        metavar="PHONE",
        help="Backup to use, by phone number with country code (e.g. 919876543210). Repeatable.",
    )(f)
    return f


def fetch_backups(client: WaBackup) -> List[BackupInfo]:
    try:
        return load_backups(client.get_backups())
    except AuthError as e:
        fail(str(e))
    except ApiError as e:
        fail(str(e))


def choose_backups(
    backups: Sequence[BackupInfo], wanted: Sequence[str], select_all: bool, include_uploading: bool
) -> List[BackupInfo]:
    try:
        return select_backups(backups, wanted, select_all, include_uploading)
    except BackupSelectionError as e:
        candidates = [b for b in backups if include_uploading or not b.uploading]
        if len(candidates) > 1 and sys.stdin.isatty() and sys.stdout.isatty():
            return _ask(candidates)
        fail(str(e))


def _ask(candidates: Sequence[BackupInfo]) -> List[BackupInfo]:
    import inquirer

    from ..utils import sizeof_fmt

    choices = [(f"{b.phone_number}  ({b.update_time:%Y-%m-%d}, {sizeof_fmt(b.total_size)})", [b]) for b in candidates]
    choices.append(("All of them", list(candidates)))
    answers = inquirer.prompt([inquirer.List("backup", message="Which backup?", choices=choices)])
    if not answers:
        fail("No backup selected")
    return answers["backup"]


def backup_warnings(backup: BackupInfo) -> List[str]:
    """Plain-language notes about a backup, shown before downloading or decrypting."""
    notes = []
    if backup.uploading:
        notes.append(
            "Its last upload never finished (often because Google storage is full). "
            "You get the files that were fully uploaded."
        )
    if backup.encryption == "none":
        notes.append(
            "It is a standard backup (.crypt14), not end-to-end encrypted. Photos, voice notes and documents "
            "are ordinary files, but the chat database can't be decrypted here: restore it on a phone with "
            "WhatsApp to read the messages."
        )
    elif backup.encryption == "e2e-password":
        notes.append(
            "It is end-to-end encrypted with a password. Only backups protected by the 64-digit key can be "
            "decrypted here; restore it on a phone to read it."
        )
    if backup.includes_videos is False:
        notes.append("Videos were not included in this backup.")
    return notes
