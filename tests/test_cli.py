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
import json

from click.testing import CliRunner

from wabdd.__main__ import cli
from wabdd.commands import common

from .test_backups import raw_backup


class ListClient:
    def get_backups(self):
        return iter([raw_backup("919876543210", uploading=True), raw_backup("15551234567")])


def test_list_json(monkeypatch):
    monkeypatch.setattr(common, "build_client", lambda *a: ListClient())
    result = CliRunner().invoke(cli, ["list", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert {b["phone_number"] for b in data} == {"+919876543210", "+15551234567"}


def test_list_table_explains_crypt14(monkeypatch):
    monkeypatch.setattr(common, "build_client", lambda *a: ListClient())
    result = CliRunner().invoke(cli, ["list"], env={"COLUMNS": "200"})
    assert result.exit_code == 0, result.output
    assert "Upload unfinished" in result.output
    assert "restore it on a phone" in result.output


def test_download_needs_a_choice_when_not_interactive(monkeypatch):
    monkeypatch.setattr(common, "build_client", lambda *a: ListClient())
    result = CliRunner().invoke(cli, ["download", "--include-uploading"])
    assert result.exit_code == 1
    assert "--backup" in result.output


def test_decrypt_explains_crypt14_folders(tmp_path):
    (tmp_path / "Databases").mkdir()
    (tmp_path / "Databases" / "msgstore.db.crypt14").write_bytes(b"x")
    key = tmp_path / "key.txt"
    key.write_text("00" * 32)
    result = CliRunner().invoke(cli, ["decrypt", "--key-file", str(key), "dump", str(tmp_path)])
    assert result.exit_code == 1
    assert "standard backup (.crypt14)" in result.output


def test_verify_offline_with_manifest(tmp_path):
    (tmp_path / "manifest.json").write_text(
        json.dumps({"backup": {"phone_number": "+1"}, "files": [{"path": "a.txt", "md5": "", "size": 1}]})
    )
    result = CliRunner().invoke(cli, ["verify", str(tmp_path)])
    assert result.exit_code == 1 and "1 missing" in result.output

    (tmp_path / "a.txt").write_text("x")
    result = CliRunner().invoke(cli, ["verify", str(tmp_path)])
    assert result.exit_code == 0 and "All 1 files" in result.output


def test_logout_without_saved_sign_in(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("wabdd.credentials._keyring", lambda: None)
    result = CliRunner().invoke(cli, ["logout", "nobody@example.com"])
    assert result.exit_code == 0
    assert "myaccount.google.com/device-activity" in result.output


def test_download_end_to_end(tmp_path, monkeypatch):
    from .test_downloader import FILES, FakeClient

    class Client(FakeClient):
        def get_backups(self):
            return iter([raw_backup("123", "2026-01-01T00:00:00Z")])

    monkeypatch.setattr(common, "build_client", lambda *a: Client(FILES))
    args = ["download", "--backup", "123", "--output-dir", str(tmp_path)]
    result = CliRunner().invoke(cli, args)
    assert result.exit_code == 0, result.output
    folder = tmp_path / "123_20260101"
    assert (folder / "Media/WhatsApp Images/IMG-1.jpg").read_bytes() == FILES["Media/WhatsApp Images/IMG-1.jpg"]
    assert (folder / "manifest.json").is_file() and (folder / "metadata.json").is_file()

    result = CliRunner().invoke(cli, ["verify", str(folder)])
    assert result.exit_code == 0, result.output

    # A failing file makes the command fail
    monkeypatch.setattr(common, "build_client", lambda *a: Client(FILES, status={"Backups/wa.db.crypt14": 404}))
    (folder / "Backups/wa.db.crypt14").unlink()
    result = CliRunner().invoke(cli, args + ["--no-save-backup-metadata"])
    assert result.exit_code == 1
    assert "1 failed" in result.output
