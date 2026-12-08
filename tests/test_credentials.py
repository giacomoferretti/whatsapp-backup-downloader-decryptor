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
import os

import pytest

from wabdd import credentials


@pytest.fixture
def no_keyring(monkeypatch):
    monkeypatch.setattr(credentials, "_keyring", lambda: None)


class FakeKeyring:
    def __init__(self):
        self.store = {}

    def set_password(self, service, user, value):
        self.store[(service, user)] = value

    def get_password(self, service, user):
        return self.store.get((service, user))

    def delete_password(self, service, user):
        del self.store[(service, user)]


def test_file_store_roundtrip_and_delete(tmp_path, no_keyring):
    creds = credentials.Credentials("me@example.com", "master", "abcd", "access")
    credentials.save(creds, credentials.STORE_FILE, tmp_path)

    loaded = credentials.load("me@example.com", tmp_path)
    assert (loaded.master_token, loaded.android_id, loaded.auth_token) == ("master", "abcd", "access")
    assert credentials.find_saved_accounts(tmp_path) == [tmp_path / "me_example_com_mastertoken.txt"]

    if os.name == "posix":
        assert (tmp_path / "me_example_com_mastertoken.txt").stat().st_mode & 0o077 == 0

    removed = credentials.delete("me@example.com", tmp_path)
    assert len(removed) == 3
    assert credentials.load("me@example.com", tmp_path) is None


def test_keyring_store_roundtrip(tmp_path, monkeypatch):
    fake = FakeKeyring()
    monkeypatch.setattr(credentials, "_keyring", lambda: fake)
    credentials.save(credentials.Credentials("me@example.com", "master", "abcd"), credentials.STORE_KEYRING)

    assert not list(tmp_path.iterdir())  # nothing written to disk
    loaded = credentials.load("me@example.com", tmp_path)
    assert (loaded.master_token, loaded.android_id) == ("master", "abcd")

    assert credentials.delete("me@example.com", tmp_path) == ["system credential store entry"]
    assert fake.store == {}


def test_load_files_reads_android_id_next_to_master_token(tmp_path):
    (tmp_path / "x_mastertoken.txt").write_text("master\n")
    (tmp_path / "x_android_id.txt").write_text("abcd")
    creds = credentials.load_files(str(tmp_path / "x_mastertoken.txt"))
    assert (creds.master_token, creds.android_id) == ("master", "abcd")

    with pytest.raises(FileNotFoundError):
        credentials.load_files(str(tmp_path / "missing.txt"))


def test_oauth_token_cleanup():
    from wabdd.auth import clean_oauth_token

    assert clean_oauth_token('  "oauth2_4/abc"  ') == "oauth2_4/abc"
    assert clean_oauth_token("oauth_token=oauth2_4/abc; Path=/") == "oauth2_4/abc"
