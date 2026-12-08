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

"""Download the files of one backup. No printing here: progress is reported through :class:`DownloadEvents`,
so the command line and other front ends can share this code."""

from __future__ import annotations

import base64
import errno
import fnmatch
import hashlib
import json
import os
import pathlib
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import requests

from .backups import BackupInfo
from .paths import UnsafePathError, safe_join
from .utils import get_md5_hash_from_file
from .wabackup import AuthError, WaBackup

MANIFEST_FILE = "manifest.json"
METADATA_FILE = "metadata.json"
FILES_LIST_FILE = "files.json"
PART_SUFFIX = ".part"

DOWNLOADED = "downloaded"
SKIPPED_EXISTING = "already-downloaded"
EXCLUDED = "excluded"
FAILED = "failed"
CANCELLED = "cancelled"


@dataclass
class RemoteFile:
    remote_path: str  # e.g. clients/wa/backups/<id>/files/Media/WhatsApp Images/IMG-1.jpg
    relative_path: str  # e.g. Media/WhatsApp Images/IMG-1.jpg
    md5: bytes
    size: int
    metadata: Optional[str] = None

    @classmethod
    def from_api(cls, raw: Dict[str, Any]) -> "RemoteFile":
        remote_path = raw["name"]
        # Strip the first 5 components (clients/wa/backups/<id>/files)
        relative = "/".join(remote_path.split("/")[5:])
        return cls(
            remote_path=remote_path,
            relative_path=relative,
            md5=base64.b64decode(raw.get("md5Hash", "")),
            size=int(raw.get("sizeBytes", 0)),
            metadata=raw.get("metadata"),
        )

    def to_manifest(self) -> Dict[str, Any]:
        return {"path": self.relative_path, "md5": base64.b64encode(self.md5).decode(), "size": self.size}

    @classmethod
    def from_manifest(cls, entry: Dict[str, Any]) -> "RemoteFile":
        return cls(
            remote_path="",
            relative_path=entry["path"],
            md5=base64.b64decode(entry["md5"]),
            size=int(entry["size"]),
        )


def list_remote_files(client: WaBackup, backup: BackupInfo, raw_out: Optional[list] = None) -> List[RemoteFile]:
    files = []
    for raw in client.backup_files(backup.raw):
        if raw_out is not None:
            raw_out.append(raw)
        files.append(RemoteFile.from_api(raw))
    return files


def database_formats(files: Iterable[RemoteFile]) -> List[str]:
    """Extensions of the chat database files, e.g. ['.crypt14'] or ['.crypt15']."""
    formats = set()
    for f in files:
        if f.relative_path.startswith("Databases/"):
            suffix = pathlib.PurePosixPath(f.relative_path).suffix
            if suffix:
                formats.add(suffix)
    return sorted(formats)


def write_manifest(output_dir: pathlib.Path, backup: BackupInfo, files: Sequence[RemoteFile]) -> pathlib.Path:
    """Record what the server listed, so `wabdd verify` can check the folder later without signing in."""
    path = output_dir / MANIFEST_FILE
    with open(path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "format": 1,
                "backup": backup.summary(),
                "files": [x.to_manifest() for x in files],
            },
            f,
            separators=(",", ":"),
        )
    return path


class DownloadEvents:
    """Progress callbacks. They are called from worker threads; override what you need."""

    def on_start(self, total_files: int, total_bytes: int) -> None:
        pass

    def on_file_start(self, file: RemoteFile) -> None:
        pass

    def on_file_progress(self, file: RemoteFile, nbytes: int) -> None:
        pass

    def on_file_retry(self, file: RemoteFile, attempt: int, error: str) -> None:
        """A download attempt failed and will be retried; progress reported for this file so far is void."""

    def on_file_done(self, file: RemoteFile, status: str, error: Optional[str] = None) -> None:
        pass


@dataclass
class DownloadResult:
    total: int = 0
    downloaded: int = 0
    already_downloaded: int = 0
    excluded: int = 0
    failed: List[Tuple[str, str]] = field(default_factory=list)
    not_started: int = 0
    bytes_downloaded: int = 0
    cancelled: bool = False
    fatal_error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return not self.failed and not self.cancelled and self.not_started == 0 and self.fatal_error is None


class _PermanentError(Exception):
    """Retrying will not help (e.g. the server says the file does not exist)."""


class _FatalError(Exception):
    """Stop the whole download (expired tokens, disk full)."""


class Downloader:
    def __init__(
        self,
        client: WaBackup,
        output_dir: pathlib.Path,
        threads: int = 8,
        exclude: Sequence[str] = (),
        decryption_key=None,
        retries: int = 3,
        events: Optional[DownloadEvents] = None,
        cancel_event: Optional[threading.Event] = None,
        retry_delay: float = 2.0,
    ):
        self.client = client
        self.output_dir = pathlib.Path(output_dir)
        self.threads = max(1, threads)
        self.exclude = tuple(exclude)
        self.decryption_key = decryption_key
        self.retries = max(0, retries)
        self.events = events or DownloadEvents()
        self.cancel_event = cancel_event or threading.Event()
        self.retry_delay = retry_delay

        self._lock = threading.Lock()
        self._result = DownloadResult()

    # -- helpers ---------------------------------------------------------------------------------

    def display_path(self, file: RemoteFile) -> str:
        """The file's real name: encrypted backups hide it in the metadata, readable with the key."""
        if self.decryption_key is not None and file.metadata:
            try:
                from wa_crypt_tools.lib.utils import mcrypt1_metadata_decrypt

                decrypted = mcrypt1_metadata_decrypt(key=self.decryption_key, encoded=file.metadata)
                return str(decrypted.get("name", file.relative_path))
            except Exception:
                pass
        return file.relative_path

    def is_excluded(self, file: RemoteFile) -> bool:
        if not self.exclude:
            return False
        name = self.display_path(file)
        return any(fnmatch.fnmatch(name, pattern) for pattern in self.exclude)

    def _write_metadata(self, file: RemoteFile, target: pathlib.Path) -> None:
        if file.metadata:
            with open(str(target) + "-metadata", "w") as f:
                f.write(file.metadata)

    # -- one file --------------------------------------------------------------------------------

    def _download_once(self, file: RemoteFile, target: pathlib.Path) -> int:
        part = target.with_name(target.name + PART_SUFFIX)
        received = 0
        md5 = hashlib.md5()
        try:
            with self.client.download(file.remote_path) as r:
                if r.status_code in (400, 403, 404):
                    raise _PermanentError(f"HTTP {r.status_code} from server")
                r.raise_for_status()

                with open(part, "wb") as f:
                    for chunk in r.iter_content(chunk_size=64 * 1024):
                        if self.cancel_event.is_set():
                            raise _FatalError("cancelled")
                        f.write(chunk)
                        md5.update(chunk)
                        received += len(chunk)
                        self.events.on_file_progress(file, len(chunk))

            if file.md5 and md5.digest() != file.md5:
                raise IOError(f"checksum mismatch ({received} of {file.size} bytes received)")

            os.replace(part, target)
            return received
        except OSError as e:
            if e.errno == errno.ENOSPC:
                raise _FatalError("the disk is full") from e
            raise
        finally:
            if part.exists():
                try:
                    part.unlink()
                except OSError:
                    pass

    def _process(self, file: RemoteFile) -> Tuple[str, Optional[str], int]:
        if self.cancel_event.is_set():
            return CANCELLED, None, 0

        if self.is_excluded(file):
            return EXCLUDED, None, 0

        try:
            target = safe_join(self.output_dir, file.relative_path)
        except UnsafePathError as e:
            return FAILED, str(e), 0

        if target.exists() and file.md5 and get_md5_hash_from_file(target) == file.md5:
            if file.metadata and not pathlib.Path(str(target) + "-metadata").exists():
                self._write_metadata(file, target)
            return SKIPPED_EXISTING, None, 0

        target.parent.mkdir(parents=True, exist_ok=True)
        self.events.on_file_start(file)

        attempt = 0
        while True:
            try:
                received = self._download_once(file, target)
                self._write_metadata(file, target)
                return DOWNLOADED, None, received
            except _PermanentError as e:
                return FAILED, str(e), 0
            except AuthError as e:
                raise _FatalError(str(e)) from e
            except _FatalError:
                raise
            except (requests.RequestException, OSError) as e:
                attempt += 1
                if attempt > self.retries:
                    return FAILED, f"{type(e).__name__}: {e}", 0
                self.events.on_file_retry(file, attempt, str(e))
                if self.cancel_event.wait(min(self.retry_delay * (2 ** (attempt - 1)), 60)):
                    return CANCELLED, None, 0

    def _run_one(self, file: RemoteFile) -> None:
        try:
            status, error, received = self._process(file)
        except _FatalError as e:
            with self._lock:
                if self._result.fatal_error is None and str(e) != "cancelled":
                    self._result.fatal_error = str(e)
            self.cancel_event.set()
            status, error, received = CANCELLED, None, 0
        except Exception as e:  # Never let one file kill a worker silently
            status, error, received = FAILED, f"{type(e).__name__}: {e}", 0

        with self._lock:
            r = self._result
            if status == DOWNLOADED:
                r.downloaded += 1
                r.bytes_downloaded += received
            elif status == SKIPPED_EXISTING:
                r.already_downloaded += 1
            elif status == EXCLUDED:
                r.excluded += 1
            elif status == FAILED:
                r.failed.append((file.relative_path, error or "unknown error"))
            else:
                r.not_started += 1

        self.events.on_file_done(file, status, error)

    # -- all files -------------------------------------------------------------------------------

    def run(self, files: Sequence[RemoteFile]) -> DownloadResult:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._result = DownloadResult(total=len(files))
        self.events.on_start(len(files), sum(f.size for f in files))

        executor = ThreadPoolExecutor(max_workers=self.threads)
        futures = [executor.submit(self._run_one, f) for f in files]
        try:
            for future in as_completed(futures):
                future.result()
        except KeyboardInterrupt:
            # Stop cleanly: running files abort, queued ones never start, and the caller gets a result
            self.cancel_event.set()
        finally:
            executor.shutdown(wait=True, cancel_futures=True)

        self._result.not_started += sum(1 for f in futures if f.cancelled())
        if self.cancel_event.is_set() and self._result.fatal_error is None:
            self._result.cancelled = True
        return self._result
