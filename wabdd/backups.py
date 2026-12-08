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

"""Understand the backups the API returns: what they contain, how they are encrypted, and which to use."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence

# How a backup is encrypted, as far as its metadata tells us.
ENCRYPTION_NONE = "none"  # Standard backup (.crypt14): the key is held by WhatsApp, not the user
ENCRYPTION_E2E_KEY = "e2e-key"  # End-to-end encrypted with a 64-digit key (.crypt15): decryptable here
ENCRYPTION_E2E_PASSWORD = "e2e-password"  # End-to-end encrypted with a password: not decryptable here
ENCRYPTION_E2E_UNKNOWN = "e2e"  # End-to-end encrypted, method unknown

ENCRYPTION_LABELS = {
    ENCRYPTION_NONE: "Standard (not end-to-end)",
    ENCRYPTION_E2E_KEY: "End-to-end, 64-digit key",
    ENCRYPTION_E2E_PASSWORD: "End-to-end, password",
    ENCRYPTION_E2E_UNKNOWN: "End-to-end",
}


def parse_api_time(value: str) -> datetime:
    """Parse the API's RFC 3339 timestamps, with or without fractional seconds."""
    value = value.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"

    # Python < 3.11 only accepts 0, 3 or 6 fractional digits
    if "." in value:
        main, rest = value.split(".", 1)
        digits = ""
        while rest and rest[0].isdigit():
            digits, rest = digits + rest[0], rest[1:]
        value = f"{main}.{(digits + '000000')[:6]}{rest}"

    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _as_dict(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        try:
            loaded = json.loads(value)
        except ValueError:
            return {}
        return loaded if isinstance(loaded, dict) else {}
    return {}


def _as_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def detect_encryption(metadata: Dict[str, Any]) -> str:
    encrypted = _as_dict(metadata.get("encryptedBackupMetadata"))
    if encrypted.get("isPasswordEncrypted"):
        return ENCRYPTION_E2E_PASSWORD
    if encrypted.get("isEncryptionKeyEncrypted"):
        return ENCRYPTION_E2E_KEY
    if encrypted.get("isPasswordOrEncryptionKeyEncrypted") or metadata.get("encryptedBackupEnabled"):
        return ENCRYPTION_E2E_UNKNOWN
    return ENCRYPTION_NONE


@dataclass
class BackupInfo:
    """One WhatsApp backup (one phone number) in the Google account."""

    raw: Dict[str, Any] = field(repr=False)
    id: str
    update_time: datetime
    size_bytes: int
    uploading: bool
    metadata: Dict[str, Any] = field(repr=False)

    @classmethod
    def from_api(cls, raw: Dict[str, Any]) -> "BackupInfo":
        name = raw["name"]
        return cls(
            raw=raw,
            id=name.split("/")[-1],
            update_time=parse_api_time(raw["updateTime"]),
            size_bytes=_as_int(raw.get("sizeBytes")) or 0,
            uploading="activeTransactionId" in raw,
            metadata=_as_dict(raw.get("metadata")),
        )

    @property
    def name(self) -> str:
        return self.raw["name"]

    @property
    def phone_number(self) -> str:
        """The backup id is the phone number in international format, without the +."""
        return f"+{self.id}" if self.id.isdigit() else self.id

    @property
    def folder_name(self) -> str:
        """Default local folder name, kept compatible with earlier wabdd versions."""
        return f"{self.id}_{self.update_time.strftime('%Y%m%d')}"

    @property
    def encryption(self) -> str:
        return detect_encryption(self.metadata)

    @property
    def encryption_label(self) -> str:
        return ENCRYPTION_LABELS[self.encryption]

    @property
    def total_size(self) -> int:
        return _as_int(self.metadata.get("backupSize")) or self.size_bytes

    @property
    def chat_db_size(self) -> Optional[int]:
        return _as_int(self.metadata.get("chatdbSize"))

    @property
    def media_size(self) -> Optional[int]:
        return _as_int(self.metadata.get("mediaSize"))

    @property
    def video_size(self) -> Optional[int]:
        return _as_int(self.metadata.get("videoSize"))

    @property
    def messages(self) -> Optional[int]:
        return _as_int(self.metadata.get("numOfMessages"))

    @property
    def media_files(self) -> Optional[int]:
        return _as_int(self.metadata.get("numOfMediaFiles"))

    @property
    def photos(self) -> Optional[int]:
        return _as_int(self.metadata.get("numOfPhotos"))

    @property
    def includes_videos(self) -> Optional[bool]:
        value = self.metadata.get("includeVideosInBackup")
        return None if value is None else bool(value)

    @property
    def app_version(self) -> Optional[str]:
        return self.metadata.get("versionOfAppWhenBackup")

    def summary(self) -> Dict[str, Any]:
        """A JSON-friendly description, used by `wabdd list --json` and the UI."""
        return {
            "id": self.id,
            "phone_number": self.phone_number,
            "updated": self.update_time.isoformat(),
            "uploading": self.uploading,
            "size_bytes": self.total_size,
            "chat_db_bytes": self.chat_db_size,
            "media_bytes": self.media_size,
            "video_bytes": self.video_size,
            "messages": self.messages,
            "media_files": self.media_files,
            "photos": self.photos,
            "includes_videos": self.includes_videos,
            "encryption": self.encryption,
            "encryption_label": self.encryption_label,
            "app_version": self.app_version,
            "folder_name": self.folder_name,
        }


def load_backups(raw_backups: Iterable[Dict[str, Any]]) -> List[BackupInfo]:
    return sorted((BackupInfo.from_api(b) for b in raw_backups), key=lambda b: b.update_time, reverse=True)


class BackupSelectionError(ValueError):
    pass


def _matches(backup: BackupInfo, wanted: str) -> bool:
    wanted = wanted.strip().lstrip("+").replace(" ", "").replace("-", "")
    return wanted in (backup.id, backup.name)


def select_backups(
    backups: Sequence[BackupInfo],
    wanted: Sequence[str] = (),
    select_all: bool = False,
    include_uploading: bool = False,
) -> List[BackupInfo]:
    """Pick the backups to work on.

    Returns every match for ``wanted`` ids (phone numbers), every backup with ``select_all``, or the
    only available backup. Raises :class:`BackupSelectionError` when the choice is ambiguous or wrong,
    so callers can ask the user instead.

    Backups still uploading are skipped unless ``include_uploading`` is set or they were asked for by id.
    """
    if wanted:
        chosen = []
        for w in wanted:
            matches = [b for b in backups if _matches(b, w)]
            if not matches:
                available = ", ".join(b.phone_number for b in backups) or "none"
                raise BackupSelectionError(f"No backup found for {w!r}. Available: {available}")
            chosen.extend(m for m in matches if m not in chosen)
        return chosen

    candidates = [b for b in backups if include_uploading or not b.uploading]
    if not candidates:
        if backups:
            raise BackupSelectionError(
                "Every backup is marked as still uploading (often because Google storage is full). "
                "Use --include-uploading to download what is already stored."
            )
        raise BackupSelectionError("No WhatsApp backups found in this Google account.")

    if select_all or len(candidates) == 1:
        return list(candidates)

    raise BackupSelectionError(
        "Several backups found; choose one with --backup PHONE_NUMBER or use --all: "
        + ", ".join(b.phone_number for b in candidates)
    )
