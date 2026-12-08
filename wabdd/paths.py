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

"""Helpers to keep every file we write inside the folder the user chose."""

from __future__ import annotations

import pathlib
from typing import Union

PathLike = Union[str, pathlib.PurePath]


class UnsafePathError(ValueError):
    """A path from a backup (server listing or decrypted metadata) points outside the output folder."""


def safe_join(base: PathLike, *parts: PathLike) -> pathlib.Path:
    """Join ``parts`` onto ``base`` and refuse anything that would escape ``base``.

    Paths in a backup come from the server or from decrypted metadata, so they are untrusted:
    absolute paths, drive letters and ``..`` components are rejected, and the resolved result
    must still be inside ``base`` (this also catches symlinks that lead elsewhere).
    """
    base_path = pathlib.Path(base)
    normalized = [str(p).replace("\\", "/") for p in parts]
    relative = pathlib.PurePosixPath(*normalized) if normalized else pathlib.PurePosixPath()

    for part in normalized:
        if pathlib.PureWindowsPath(part).drive or part.startswith("/"):
            raise UnsafePathError(f"Absolute path not allowed: {part!r}")

    if ".." in relative.parts:
        raise UnsafePathError(f"Path escapes the output folder: {relative}")

    target = base_path.joinpath(*relative.parts)
    try:
        target.resolve().relative_to(base_path.resolve())
    except ValueError:
        raise UnsafePathError(f"Path escapes the output folder: {relative}") from None

    return target
