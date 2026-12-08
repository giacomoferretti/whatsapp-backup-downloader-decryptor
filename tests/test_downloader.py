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
import base64
import hashlib
import json

import requests

from wabdd.backups import BackupInfo
from wabdd.downloader import (
    CANCELLED,
    MANIFEST_FILE,
    Downloader,
    RemoteFile,
    database_formats,
    list_remote_files,
    write_manifest,
)
from wabdd.verify import load_manifest, verify_folder
from wabdd.wabackup import AuthError

PREFIX = "clients/wa/backups/123/files/"


class FakeResponse:
    def __init__(self, status_code, body=b"", fail_after=None):
        self.status_code = status_code
        self.body = body
        self.fail_after = fail_after

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size):
        if self.fail_after is not None:
            # Send part of the file, then drop the connection
            yield self.body[: self.fail_after]
            raise requests.ConnectionError("connection dropped")
        for i in range(0, len(self.body), chunk_size):
            yield self.body[i : i + chunk_size]


class FakeClient:
    """Serves files from memory. ``flaky`` maps a path to how many attempts should fail first."""

    def __init__(self, files, flaky=None, status=None, auth_fail=False):
        self.files = files
        self.flaky = dict(flaky or {})
        self.status = status or {}
        self.auth_fail = auth_fail
        self.calls = []

    def entries(self):
        return [
            {
                "name": PREFIX + rel,
                "md5Hash": base64.b64encode(hashlib.md5(body).digest()).decode(),
                "sizeBytes": str(len(body)),
            }
            for rel, body in self.files.items()
        ]

    def backup_files(self, backup):
        return iter(self.entries())

    def download(self, path):
        self.calls.append(path)
        if self.auth_fail:
            raise AuthError("expired")
        rel = path[len(PREFIX) :]
        if rel in self.status:
            return FakeResponse(self.status[rel])
        if self.flaky.get(rel, 0) > 0:
            self.flaky[rel] -= 1
            return FakeResponse(200, self.files[rel], fail_after=100)
        return FakeResponse(200, self.files[rel])


def remote_files(client):
    return [RemoteFile.from_api(e) for e in client.entries()]


def backup():
    return BackupInfo.from_api({"name": "clients/wa/backups/123", "updateTime": "2026-01-01T00:00:00Z"})


FILES = {
    "Databases/msgstore.db.crypt14": b"database" * 1000,
    "Media/WhatsApp Images/IMG-1.jpg": b"jpeg" * 5000,
    "Backups/wa.db.crypt14": b"settings",
}


def test_downloads_everything_and_verifies(tmp_path):
    client = FakeClient(FILES)
    result = Downloader(client, tmp_path, threads=3).run(remote_files(client))

    assert result.ok and result.downloaded == 3 and result.bytes_downloaded == sum(map(len, FILES.values()))
    for rel, body in FILES.items():
        assert (tmp_path / rel).read_bytes() == body
    assert not list(tmp_path.rglob("*.part"))


def test_second_run_skips_intact_files_and_replaces_damaged_ones(tmp_path):
    client = FakeClient(FILES)
    Downloader(client, tmp_path).run(remote_files(client))
    (tmp_path / "Backups/wa.db.crypt14").write_bytes(b"damaged")

    client.calls.clear()
    result = Downloader(client, tmp_path).run(remote_files(client))
    assert result.already_downloaded == 2 and result.downloaded == 1
    assert client.calls == [PREFIX + "Backups/wa.db.crypt14"]


def test_retries_after_dropped_connection(tmp_path):
    client = FakeClient(FILES, flaky={"Media/WhatsApp Images/IMG-1.jpg": 2})
    result = Downloader(client, tmp_path, retries=3, retry_delay=0).run(remote_files(client))
    assert result.ok
    assert (tmp_path / "Media/WhatsApp Images/IMG-1.jpg").read_bytes() == FILES["Media/WhatsApp Images/IMG-1.jpg"]


def test_failures_are_reported_not_hidden(tmp_path):
    client = FakeClient(FILES, flaky={"Databases/msgstore.db.crypt14": 99}, status={"Backups/wa.db.crypt14": 404})
    result = Downloader(client, tmp_path, retries=1, retry_delay=0).run(remote_files(client))

    assert not result.ok
    assert result.downloaded == 1
    assert sorted(p for p, _ in result.failed) == ["Backups/wa.db.crypt14", "Databases/msgstore.db.crypt14"]
    assert not (tmp_path / "Databases/msgstore.db.crypt14").exists()


def test_expired_tokens_stop_the_download(tmp_path):
    client = FakeClient(FILES, auth_fail=True)
    result = Downloader(client, tmp_path, threads=1).run(remote_files(client))
    assert not result.ok and result.fatal_error == "expired"
    assert result.downloaded == 0


def test_unsafe_server_paths_are_refused(tmp_path):
    client = FakeClient({"../../evil.txt": b"x"})
    out = tmp_path / "out"
    result = Downloader(client, out).run(remote_files(client))
    assert result.failed and not (tmp_path.parent / "evil.txt").exists()


def test_exclude_patterns(tmp_path):
    client = FakeClient(FILES)
    result = Downloader(client, tmp_path, exclude=["Media/*"]).run(remote_files(client))
    assert result.excluded == 1 and result.downloaded == 2
    assert not (tmp_path / "Media").exists()


def test_cancel_before_start(tmp_path):
    client = FakeClient(FILES)
    d = Downloader(client, tmp_path)
    d.cancel_event.set()
    seen = []

    class Events(type(d.events)):
        def on_file_done(self, file, status, error=None):
            seen.append(status)

    d.events = Events()
    result = d.run(remote_files(client))
    assert result.cancelled and result.not_started == 3 and set(seen) == {CANCELLED}


def test_manifest_and_offline_verify(tmp_path):
    client = FakeClient(FILES)
    files = list_remote_files(client, backup())
    assert database_formats(files) == [".crypt14"]

    Downloader(client, tmp_path).run(files)
    write_manifest(tmp_path, backup(), files)
    assert json.loads((tmp_path / MANIFEST_FILE).read_text())["backup"]["id"] == "123"

    summary, manifest_files = load_manifest(tmp_path)
    assert verify_folder(tmp_path, manifest_files).passed

    (tmp_path / "Media/WhatsApp Images/IMG-1.jpg").write_bytes(b"changed")
    (tmp_path / "Backups/wa.db.crypt14").unlink()
    result = verify_folder(tmp_path, manifest_files)
    assert result.mismatched == ["Media/WhatsApp Images/IMG-1.jpg"]
    assert result.missing == ["Backups/wa.db.crypt14"]
