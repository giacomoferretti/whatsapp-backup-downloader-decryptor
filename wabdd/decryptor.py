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
"""Decrypt a downloaded end-to-end encrypted backup (.crypt15 database, .mcrypt1 media) with the 64-digit key.
No printing here: progress is reported through :class:`DecryptEvents`."""

from __future__ import annotations

import os
import pathlib
import threading
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional, Sequence, Tuple

from Cryptodome.Cipher import AES
from wa_crypt_tools.lib.db.dbfactory import Database15, DatabaseFactory
from wa_crypt_tools.lib.key.key15 import Key15
from wa_crypt_tools.lib.utils import encryptionloop, mcrypt1_metadata_decrypt

from .downloader import FILES_LIST_FILE, MANIFEST_FILE, METADATA_FILE, PART_SUFFIX
from .paths import safe_join

WABDD_FILES = {METADATA_FILE, FILES_LIST_FILE, MANIFEST_FILE}
ENCRYPTED_SUFFIXES = {".crypt15", ".mcrypt1"}
LEGACY_DB_SUFFIXES = {".crypt12", ".crypt14"}


class KeyFormatError(ValueError):
    pass


def parse_key(text: str) -> Key15:
    """Read the 64-digit key (64 hexadecimal characters; spaces and line breaks are ignored)."""
    cleaned = "".join(text.split())
    try:
        key_bytes = bytes.fromhex(cleaned)
    except ValueError:
        raise KeyFormatError("The key must contain only hexadecimal characters (0-9, a-f)") from None
    if len(key_bytes) != 32:
        raise KeyFormatError(f"The key must be 64 hexadecimal digits long, got {len(cleaned)}")
    return Key15(keyarray=key_bytes)


def decrypt_metadata(metadata_file: pathlib.Path, key: Key15):
    with open(metadata_file) as f:
        return mcrypt1_metadata_decrypt(key=key, encoded=f.read())


def decrypt_mcrypt1_file(
    dump_folder: pathlib.Path, encrypted_file: pathlib.Path, key: Key15, ignore_metadata_errors: bool = False
) -> Tuple[pathlib.Path, bytes, Optional[datetime]]:
    # Get filename without `.mcrypt1` extension and convert to bytes
    decryption_hash = bytes.fromhex(encrypted_file.with_suffix("").name)
    decryption_data = encryptionloop(
        first_iteration_data=key.get_root(),
        message=decryption_hash,
        output_bytes=48,
    )

    # Prepare AES
    aes_key = decryption_data[:32]
    aes_iv = decryption_data[32:48]
    cipher = AES.new(aes_key, AES.MODE_GCM, aes_iv)

    # Get metadata
    metadata_file = encrypted_file.with_suffix(".mcrypt1-metadata")
    file_timestamp = None
    if metadata_file.is_file():
        metadata = decrypt_metadata(metadata_file, key)
        output_file = pathlib.Path(metadata["name"])
        file_timestamp = datetime.fromisoformat(metadata["updateTime"])
    elif ignore_metadata_errors:
        # Use the encrypted filename without extension as fallback
        output_file = encrypted_file.relative_to(dump_folder).with_suffix("")
    else:
        raise FileNotFoundError(f"Metadata file not found for {encrypted_file}")

    with open(encrypted_file, "rb") as f:
        return output_file, cipher.decrypt(f.read()), file_timestamp


def decrypt_crypt15_file(
    dump_folder: pathlib.Path, encrypted_file: pathlib.Path, key: Key15
) -> Tuple[pathlib.Path, bytes, None]:
    # Remove .crypt15 extension
    output_file = encrypted_file.relative_to(dump_folder).with_suffix("")

    with open(encrypted_file, "rb") as f:
        db = DatabaseFactory.from_file(f)

        # Check if db is Database15
        if not isinstance(db, Database15):
            raise ValueError("Unsupported database format")

        decrypted_data = db.decrypt(key, f.read())

    # Try to decompress the data
    try:
        z_obj = zlib.decompressobj()
        decrypted_data = z_obj.decompress(decrypted_data)
    except zlib.error:
        pass

    return output_file, decrypted_data, None


@dataclass
class FolderScan:
    encrypted: List[pathlib.Path] = field(default_factory=list)
    legacy_databases: List[pathlib.Path] = field(default_factory=list)
    other: List[pathlib.Path] = field(default_factory=list)


def scan_folder(folder: pathlib.Path) -> FolderScan:
    scan = FolderScan()
    for file in sorted(folder.glob("**/*")):
        if file.is_dir() or file.name in WABDD_FILES or file.name.endswith(PART_SUFFIX):
            continue
        if file.suffix == ".mcrypt1-metadata":
            continue
        if file.suffix in ENCRYPTED_SUFFIXES:
            scan.encrypted.append(file)
        elif file.suffix in LEGACY_DB_SUFFIXES:
            scan.legacy_databases.append(file)
        else:
            scan.other.append(file)
    return scan


class DecryptEvents:
    def on_start(self, total_files: int) -> None:
        pass

    def on_file_done(self, file: pathlib.Path, ok: bool, error: Optional[str] = None) -> None:
        pass


@dataclass
class DecryptResult:
    total: int = 0
    decrypted: int = 0
    failed: List[Tuple[str, str]] = field(default_factory=list)
    cancelled: bool = False

    @property
    def ok(self) -> bool:
        return not self.failed and not self.cancelled


class Decryptor:
    def __init__(
        self,
        key: Key15,
        folder: pathlib.Path,
        output: pathlib.Path,
        threads: int = 2,
        ignore_metadata_errors: bool = False,
        events: Optional[DecryptEvents] = None,
        cancel_event: Optional[threading.Event] = None,
    ):
        self.key = key
        self.folder = pathlib.Path(folder)
        self.output = pathlib.Path(output)
        self.threads = max(1, threads)
        self.ignore_metadata_errors = ignore_metadata_errors
        self.events = events or DecryptEvents()
        self.cancel_event = cancel_event or threading.Event()
        self._lock = threading.Lock()

    def decrypt_file(self, file: pathlib.Path) -> pathlib.Path:
        if file.suffix == ".mcrypt1":
            output_file, data, timestamp = decrypt_mcrypt1_file(
                self.folder, file, self.key, self.ignore_metadata_errors
            )
        elif file.suffix == ".crypt15":
            output_file, data, timestamp = decrypt_crypt15_file(self.folder, file, self.key)
        else:
            raise ValueError(f"Not an encrypted backup file: {file.name}")

        # The name inside the metadata is untrusted: keep the result inside the output folder
        target = safe_join(self.output, output_file)
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "wb") as f:
            f.write(data)
        if timestamp:
            ts = timestamp.timestamp()
            os.utime(target, (ts, ts))
        return target

    def run(self, files: Sequence[pathlib.Path]) -> DecryptResult:
        self.output.mkdir(parents=True, exist_ok=True)
        result = DecryptResult(total=len(files))
        self.events.on_start(len(files))

        def work(file: pathlib.Path):
            if self.cancel_event.is_set():
                return
            try:
                self.decrypt_file(file)
                ok, error = True, None
            except Exception as e:  # One bad file must not stop the rest
                ok, error = False, f"{type(e).__name__}: {e}"
            with self._lock:
                if ok:
                    result.decrypted += 1
                else:
                    result.failed.append((str(file.relative_to(self.folder)), error))
            self.events.on_file_done(file, ok, error)

        executor = ThreadPoolExecutor(max_workers=self.threads)
        futures = [executor.submit(work, f) for f in files]
        try:
            for future in as_completed(futures):
                future.result()
        except KeyboardInterrupt:
            self.cancel_event.set()
        finally:
            executor.shutdown(wait=True, cancel_futures=True)

        result.cancelled = self.cancel_event.is_set()
        return result
