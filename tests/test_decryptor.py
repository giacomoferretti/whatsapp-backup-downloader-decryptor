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
import pytest

from wabdd.decryptor import KeyFormatError, parse_key, scan_folder

KEY = "0123456789abcdef" * 4


def test_parse_key_accepts_spaces_and_newlines():
    spaced = " ".join(KEY[i : i + 4] for i in range(0, 64, 4)) + "\n"
    assert parse_key(spaced).get_root() == parse_key(KEY).get_root()


@pytest.mark.parametrize("bad", ["", "abc", KEY[:-2], KEY + "00", "zz" * 32])
def test_parse_key_rejects_bad_keys(bad):
    with pytest.raises(KeyFormatError):
        parse_key(bad)


def test_scan_folder_classifies_files(tmp_path):
    for rel in [
        "Databases/msgstore.db.crypt14",
        "Databases/msgstore.db.crypt15",
        "Media/a.mcrypt1",
        "Media/a.mcrypt1-metadata",
        "Media/photo.jpg",
        "manifest.json",
        "metadata.json",
        "Media/b.jpg.part",
    ]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")

    scan = scan_folder(tmp_path)
    assert sorted(p.name for p in scan.encrypted) == ["a.mcrypt1", "msgstore.db.crypt15"]
    assert [p.name for p in scan.legacy_databases] == ["msgstore.db.crypt14"]
    assert [p.name for p in scan.other] == ["photo.jpg"]
