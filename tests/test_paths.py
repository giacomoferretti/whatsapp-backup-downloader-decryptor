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
import pathlib

import pytest

from wabdd.paths import UnsafePathError, safe_join


def test_normal_paths(tmp_path):
    assert (
        safe_join(tmp_path, "Media/WhatsApp Images/IMG-1.jpg") == tmp_path / "Media" / "WhatsApp Images" / "IMG-1.jpg"
    )
    assert safe_join(tmp_path, pathlib.Path("Databases") / "msgstore.db") == tmp_path / "Databases" / "msgstore.db"


@pytest.mark.parametrize(
    "bad",
    ["../outside.txt", "Media/../../outside.txt", "/etc/passwd", "C:/Windows/evil.dll", "C:evil", "..\\evil.txt"],
)
def test_escaping_paths_are_refused(tmp_path, bad):
    with pytest.raises(UnsafePathError):
        safe_join(tmp_path, bad)


def test_safe_join_with_folders_created_concurrently(tmp_path):
    # Windows can resolve a path to its extended long-path form while another thread creates a folder
    from concurrent.futures import ThreadPoolExecutor

    for round_ in range(30):
        base = tmp_path / f"round{round_}" / "backup"

        def join_and_create(n):
            target = safe_join(base, "Media", f"sub{n % 3}", f"file{n}")
            target.parent.mkdir(parents=True, exist_ok=True)

        with ThreadPoolExecutor(8) as ex:
            list(ex.map(join_and_create, range(24)))


def test_extended_paths_are_normalized():
    import pathlib
    from unittest import mock

    from wabdd import paths

    for extended, normal in ((r"\\?\C:\data\x", r"C:\data\x"), (r"\\?\UNC\server\share\x", r"\\server\share\x")):
        with mock.patch.object(pathlib.Path, "resolve", lambda self, e=extended: pathlib.Path(e)):
            assert str(paths._resolved(pathlib.Path("x"))).replace("/", "\\") == normal
