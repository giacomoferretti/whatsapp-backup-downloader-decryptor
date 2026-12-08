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

"""Check a downloaded backup folder against the checksums Google publishes for each file."""

from __future__ import annotations

import json
import pathlib
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .downloader import MANIFEST_FILE, RemoteFile
from .paths import UnsafePathError, safe_join
from .utils import get_md5_hash_from_file


@dataclass
class VerifyResult:
    checked: int = 0
    ok: int = 0
    missing: List[str] = field(default_factory=list)
    mismatched: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.missing and not self.mismatched


def load_manifest(folder: pathlib.Path) -> Optional[Tuple[Dict[str, Any], List[RemoteFile]]]:
    path = pathlib.Path(folder) / MANIFEST_FILE
    if not path.is_file():
        return None
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return data.get("backup", {}), [RemoteFile.from_manifest(e) for e in data.get("files", [])]


def guess_backup_id(folder: pathlib.Path) -> Optional[str]:
    """Folders are named <phone number>_<YYYYMMDD> by default."""
    first = pathlib.Path(folder).name.split("_", 1)[0]
    return first if first.isdigit() else None


def verify_folder(
    folder: pathlib.Path,
    files: Sequence[RemoteFile],
    progress: Optional[Callable[[int, int], None]] = None,
) -> VerifyResult:
    """Compare every listed file with its MD5 checksum. ``progress(done, total)`` is called after each file."""
    result = VerifyResult()
    total = len(files)
    for i, f in enumerate(files, 1):
        result.checked += 1
        try:
            target = safe_join(folder, f.relative_path)
        except UnsafePathError:
            result.skipped.append(f.relative_path)
        else:
            if not target.is_file():
                result.missing.append(f.relative_path)
            elif not f.md5 or get_md5_hash_from_file(target) == f.md5:
                result.ok += 1
            else:
                result.mismatched.append(f.relative_path)
        if progress:
            progress(i, total)
    return result
