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

"""End-to-end scenarios: simulated Google server -> `wabdd download` -> `wabdd decrypt`, for the backup
kinds other users will have (standard, end-to-end with the 64-digit key, password-protected, mixed)."""

import base64
import hashlib
import json
import os

import pytest
from click.testing import CliRunner

from wabdd.__main__ import cli
from wabdd.commands import common

from .e2e_fixtures import SQLITE_HEADER, e2e_backup, make_key, sqlite_bytes
from .test_downloader import FakeResponse

KEY_HEX, KEY = make_key(1)
OTHER_KEY_HEX, _ = make_key(2)


def backup_entry(number, encryption):
    flags = {
        "none": {"isPasswordOrEncryptionKeyEncrypted": False, "isEncryptionKeyEncrypted": False},
        "key": {"isPasswordOrEncryptionKeyEncrypted": True, "isEncryptionKeyEncrypted": True},
        "password": {"isPasswordOrEncryptionKeyEncrypted": True, "isPasswordEncrypted": True},
    }[encryption]
    return {
        "name": f"clients/wa/backups/{number}",
        "updateTime": "2026-01-01T00:00:00.123Z",
        "sizeBytes": "1000",
        "metadata": json.dumps({"backupSize": 1000, "encryptedBackupMetadata": flags}),
    }


class Server:
    """A fake Google backup API holding several backups: {number: (encryption, {path: (bytes, metadata)})}."""

    def __init__(self, backups):
        self.backups = backups

    def get_backups(self):
        return iter([backup_entry(n, enc) for n, (enc, _) in self.backups.items()])

    def backup_files(self, backup):
        number = backup["name"].split("/")[-1]
        for path, (body, metadata) in self.backups[number][1].items():
            entry = {
                "name": f"clients/wa/backups/{number}/files/{path}",
                "md5Hash": base64.b64encode(hashlib.md5(body).digest()).decode(),
                "sizeBytes": str(len(body)),
            }
            if metadata:
                entry["metadata"] = metadata
            yield entry

    def download(self, path):
        parts = path.split("/")
        number, rel = parts[3], "/".join(parts[5:])
        return FakeResponse(200, self.backups[number][1][rel][0])


def run(*args):
    return CliRunner().invoke(cli, list(args), env={"COLUMNS": "200"})


@pytest.fixture
def key_file(tmp_path):
    p = tmp_path / "key.txt"
    p.write_text(KEY_HEX.upper()[:32] + "\n" + KEY_HEX.upper()[32:] + "\n")  # upper case and a line break
    return p


def download(monkeypatch, tmp_path, server, *extra):
    monkeypatch.setattr(common, "build_client", lambda *a: server)
    out = tmp_path / "backups"
    result = run("download", "--output-dir", str(out), *extra)
    return result, out


# -- Scenario: end-to-end encrypted with the 64-digit key -------------------------------------


@pytest.mark.parametrize("multifile", [False, True], ids=["single-file-db", "multi-file-db"])
def test_e2e_key_backup_downloads_and_decrypts(monkeypatch, tmp_path, key_file, multifile):
    files, media = e2e_backup(KEY, multifile=multifile)
    result, out = download(monkeypatch, tmp_path, Server({"111": ("key", files)}))
    assert result.exit_code == 0, result.output
    assert "End-to-end, 64-digit key" in result.output
    folder = out / "111_20260101"
    assert len(list(folder.rglob("*.mcrypt1-metadata"))) == 3

    result = run("verify", str(folder))
    assert result.exit_code == 0, result.output

    result = run("decrypt", "--key-file", str(key_file), "dump", str(folder))
    assert result.exit_code == 0, result.output
    decrypted = tmp_path / "backups" / "111_20260101-decrypted"
    assert (decrypted / "Databases/msgstore.db").read_bytes() == sqlite_bytes("msgstore")
    assert (decrypted / "Backups/wa.db").read_bytes().startswith(SQLITE_HEADER)
    for real_name, body in media.items():
        assert (decrypted / real_name).read_bytes() == body, real_name
    # The original timestamp from the metadata is restored
    img = decrypted / "Media/WhatsApp Images/IMG-20260101-WA0001.jpg"
    assert int(os.path.getmtime(img)) == 1767323045


def test_e2e_exclude_uses_real_names_with_key(monkeypatch, tmp_path, key_file):
    files, _ = e2e_backup(KEY)
    result, out = download(
        monkeypatch,
        tmp_path,
        Server({"111": ("key", files)}),
        "--exclude",
        "Media/WhatsApp Video/*",
        "--decryption-key-file",
        str(key_file),
    )
    assert result.exit_code == 0, result.output
    folder = out / "111_20260101"
    assert len(list(folder.rglob("*.mcrypt1"))) == 2  # the video was skipped


# -- Scenario: wrong key --------------------------------------------------------------------


def test_wrong_key_fails_clearly_and_writes_nothing(monkeypatch, tmp_path):
    files, _ = e2e_backup(KEY)
    result, out = download(monkeypatch, tmp_path, Server({"111": ("key", files)}))
    assert result.exit_code == 0
    folder = out / "111_20260101"
    wrong = tmp_path / "wrong.txt"
    wrong.write_text(OTHER_KEY_HEX)

    result = run("decrypt", "--key-file", str(wrong), "dump", str(folder))
    assert result.exit_code == 1, result.output
    assert "doesn't open" in result.output
    decrypted = tmp_path / "backups" / "111_20260101-decrypted"
    assert not decrypted.exists() or not any(p.is_file() for p in decrypted.rglob("*"))


# -- Scenario: damaged or tampered files ------------------------------------------------------


def test_corrupted_database_is_reported(monkeypatch, tmp_path, key_file):
    files, _ = e2e_backup(KEY)
    body, meta = files["Backups/wa.db.crypt15"]
    files["Backups/wa.db.crypt15"] = (body[:-40] + bytes(8) + body[-32:], meta)  # flip bytes in the ciphertext
    result, out = download(monkeypatch, tmp_path, Server({"111": ("key", files)}))
    folder = out / "111_20260101"

    result = run("decrypt", "--key-file", str(key_file), "dump", str(folder))
    assert result.exit_code == 1
    assert "wa.db.crypt15" in result.output
    decrypted = tmp_path / "backups" / "111_20260101-decrypted"
    assert (decrypted / "Databases/msgstore.db").is_file()  # the good files are still decrypted
    assert "integrity check" in result.output
    assert not (decrypted / "Backups/wa.db").exists()


def test_missing_media_metadata(monkeypatch, tmp_path, key_file):
    files, _ = e2e_backup(KEY)
    result, out = download(monkeypatch, tmp_path, Server({"111": ("key", files)}))
    folder = out / "111_20260101"
    next(folder.rglob("*.mcrypt1-metadata")).unlink()

    result = run("decrypt", "--key-file", str(key_file), "dump", str(folder))
    assert result.exit_code == 1 and "Metadata file not found" in result.output

    result = run("decrypt", "--key-file", str(key_file), "dump", str(folder), "--ignore-metadata-errors")
    assert result.exit_code == 0, result.output


def test_metadata_pointing_outside_is_refused(monkeypatch, tmp_path, key_file):
    from .e2e_fixtures import mcrypt1

    files, _ = e2e_backup(KEY)
    drive_name, encrypted, metadata = mcrypt1(KEY, "../../evil.txt", b"payload")
    files[f"Media/{drive_name}"] = (encrypted, metadata)
    result, out = download(monkeypatch, tmp_path, Server({"111": ("key", files)}))
    assert result.exit_code == 0, result.output
    folder = out / "111_20260101"
    assert (folder / "Media" / drive_name).is_file()

    result = run("decrypt", "--key-file", str(key_file), "dump", str(folder))
    assert result.exit_code == 1, result.output
    assert "escapes the output folder" in result.output
    assert not list(tmp_path.rglob("evil.txt"))


# -- Scenario: password-protected and standard backups ------------------------------------------


def test_password_backup_is_explained(monkeypatch, tmp_path):
    files, _ = e2e_backup(KEY)
    monkeypatch.setattr(common, "build_client", lambda *a: Server({"222": ("password", files)}))
    result = run("list")
    assert result.exit_code == 0
    assert "End-to-end, password" in result.output
    assert "Only backups protected by the 64-digit key" in result.output


def test_mixed_standard_and_e2e_with_all(monkeypatch, tmp_path, key_file):
    e2e_files, _ = e2e_backup(KEY)
    standard = {
        "Databases/msgstore.db.crypt14": (b"crypt14-bytes" * 100, None),
        "Media/WhatsApp Images/IMG-1.jpg": (b"jpeg" * 100, None),
    }
    server = Server({"111": ("key", e2e_files), "333": ("none", standard)})
    result, out = download(monkeypatch, tmp_path, server, "--all")
    assert result.exit_code == 0, result.output
    assert (out / "333_20260101/Media/WhatsApp Images/IMG-1.jpg").read_bytes() == b"jpeg" * 100

    result = run("decrypt", "--key-file", str(key_file), "dump", str(out / "333_20260101"))
    assert result.exit_code == 1 and "standard backup (.crypt14)" in result.output
    result = run("decrypt", "--key-file", str(key_file), "dump", str(out / "111_20260101"))
    assert result.exit_code == 0, result.output
