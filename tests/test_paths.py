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
