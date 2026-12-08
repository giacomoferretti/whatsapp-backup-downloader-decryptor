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

"""Store and load the Google tokens.

The master token works like a signed-in Android phone for the whole Google account, so by default it goes
into the operating system's credential store (Windows Credential Manager, macOS Keychain, Secret Service on
Linux) through `keyring`. If no store is available it falls back to files under ``tokens/``, readable only by
the current user where the OS supports it. Files written by older wabdd versions are still read.
"""

from __future__ import annotations

import json
import os
import pathlib
import stat
from dataclasses import dataclass
from typing import List, Optional

from .constants import ANDROID_ID_SUFFIX, MASTER_TOKEN_SUFFIX, TOKEN_SUFFIX, TOKENS_FOLDER

KEYRING_SERVICE = "wabdd"
GOOGLE_DEVICES_URL = "https://myaccount.google.com/device-activity"

STORE_KEYRING = "keyring"
STORE_FILE = "file"


@dataclass
class Credentials:
    email: Optional[str]
    master_token: Optional[str]
    android_id: Optional[str] = None
    auth_token: Optional[str] = None
    source: str = ""


def _file_prefix(email: str) -> str:
    return email.replace("@", "_").replace(".", "_")


def token_paths(email: str, tokens_dir: pathlib.Path):
    prefix = _file_prefix(email)
    return (
        tokens_dir / (prefix + MASTER_TOKEN_SUFFIX),
        tokens_dir / (prefix + ANDROID_ID_SUFFIX),
        tokens_dir / (prefix + TOKEN_SUFFIX),
    )


def android_id_path_for(master_token_path: pathlib.Path) -> pathlib.Path:
    return master_token_path.parent / (master_token_path.stem.replace("_mastertoken", "") + ANDROID_ID_SUFFIX)


def default_tokens_dir() -> pathlib.Path:
    return pathlib.Path.cwd() / TOKENS_FOLDER


# -- keyring -------------------------------------------------------------------------------------


def _keyring():
    try:
        import keyring
        from keyring.backends import fail
    except ImportError:
        return None

    backend = keyring.get_keyring()
    if isinstance(backend, fail.Keyring):
        return None
    try:
        if backend.priority <= 0:
            return None
    except Exception:
        return None
    return keyring


def keyring_available() -> bool:
    return _keyring() is not None


# -- files ---------------------------------------------------------------------------------------


def _write_private(path: pathlib.Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(content)
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def _read(path: pathlib.Path) -> Optional[str]:
    try:
        return path.read_text().strip() or None
    except FileNotFoundError:
        return None


# -- public API ----------------------------------------------------------------------------------


def save(creds: Credentials, store: str = STORE_KEYRING, tokens_dir: Optional[pathlib.Path] = None) -> str:
    """Save credentials and return a human-readable description of where they went."""
    if not creds.email:
        raise ValueError("An email address is required to save credentials")

    if store == STORE_KEYRING:
        kr = _keyring()
        if kr is None:
            raise RuntimeError("No system credential store is available; use --store file")
        kr.set_password(
            KEYRING_SERVICE,
            creds.email,
            json.dumps({"master_token": creds.master_token, "android_id": creds.android_id}),
        )
        return "the system credential store"

    tokens_dir = tokens_dir or default_tokens_dir()
    master_path, android_id_path, token_path = token_paths(creds.email, tokens_dir)
    _write_private(master_path, creds.master_token or "")
    if creds.android_id:
        _write_private(android_id_path, creds.android_id)
    if creds.auth_token:
        _write_private(token_path, creds.auth_token)
    return str(tokens_dir)


def load(email: str, tokens_dir: Optional[pathlib.Path] = None) -> Optional[Credentials]:
    """Load the credentials saved for ``email``: credential store first, then token files."""
    kr = _keyring()
    if kr is not None:
        try:
            stored = kr.get_password(KEYRING_SERVICE, email)
        except Exception:
            stored = None
        if stored:
            data = json.loads(stored)
            return Credentials(
                email=email,
                master_token=data.get("master_token"),
                android_id=data.get("android_id"),
                source="the system credential store",
            )

    tokens_dir = tokens_dir or default_tokens_dir()
    master_path, android_id_path, token_path = token_paths(email, tokens_dir)
    master_token = _read(master_path)
    auth_token = _read(token_path)
    if master_token or auth_token:
        return Credentials(
            email=email,
            master_token=master_token,
            android_id=_read(android_id_path),
            auth_token=auth_token,
            source=str(tokens_dir),
        )
    return None


def load_files(master_token_file: Optional[str] = None, token_file: Optional[str] = None) -> Credentials:
    """Load credentials from explicit token file paths (the original wabdd options)."""
    master_token = android_id = auth_token = None
    if master_token_file:
        path = pathlib.Path(master_token_file)
        master_token = _read(path)
        if master_token is None:
            raise FileNotFoundError(f"Master token file {path} not found or empty. Run `wabdd token` first.")
        android_id = _read(android_id_path_for(path))
    if token_file:
        auth_token = _read(pathlib.Path(token_file))
        if auth_token is None:
            raise FileNotFoundError(f"Token file {token_file} not found or empty. Run `wabdd token` first.")
    return Credentials(
        email=None, master_token=master_token, android_id=android_id, auth_token=auth_token, source="files"
    )


def find_saved_accounts(tokens_dir: Optional[pathlib.Path] = None) -> List[pathlib.Path]:
    """Master token files in the tokens folder (accounts saved to the keyring can't be listed)."""
    tokens_dir = tokens_dir or default_tokens_dir()
    if not tokens_dir.is_dir():
        return []
    return sorted(tokens_dir.glob("*" + MASTER_TOKEN_SUFFIX))


def delete(email: str, tokens_dir: Optional[pathlib.Path] = None) -> List[str]:
    """Remove every saved credential for ``email``. Returns what was removed."""
    removed = []
    kr = _keyring()
    if kr is not None:
        try:
            if kr.get_password(KEYRING_SERVICE, email) is not None:
                kr.delete_password(KEYRING_SERVICE, email)
                removed.append("system credential store entry")
        except Exception:
            pass

    tokens_dir = tokens_dir or default_tokens_dir()
    for path in token_paths(email, tokens_dir):
        if path.exists():
            path.unlink()
            removed.append(str(path))
    return removed
