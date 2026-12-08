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

import pytest

from wabdd.backups import (
    ENCRYPTION_E2E_KEY,
    ENCRYPTION_E2E_PASSWORD,
    ENCRYPTION_NONE,
    BackupInfo,
    BackupSelectionError,
    load_backups,
    parse_api_time,
    select_backups,
)


def raw_backup(number, updated="2026-11-12T06:24:02.062863Z", uploading=False, **metadata):
    raw = {
        "name": f"clients/wa/backups/{number}",
        "updateTime": updated,
        "sizeBytes": "1000",
        "metadata": json.dumps({"backupSize": 1000, "chatdbSize": 10, "numOfMessages": 42, **metadata}),
    }
    if uploading:
        raw["activeTransactionId"] = "W1"
    return raw


@pytest.mark.parametrize(
    "value",
    ["2026-11-12T06:24:02.062863Z", "2026-11-12T06:24:02Z", "2026-11-12T06:24:02.0628634Z", "2026-11-12T06:24:02.06Z"],
)
def test_parse_api_time_variants(value):
    parsed = parse_api_time(value)
    assert (parsed.year, parsed.month, parsed.day, parsed.hour, parsed.minute) == (2026, 11, 12, 6, 24)
    assert parsed.utcoffset().total_seconds() == 0


def test_backup_info_fields():
    b = BackupInfo.from_api(raw_backup("919876543210", uploading=True, numOfPhotos=3))
    assert b.id == "919876543210"
    assert b.phone_number == "+919876543210"
    assert b.folder_name == "919876543210_20261112"
    assert b.uploading
    assert b.messages == 42 and b.photos == 3
    assert b.summary()["encryption"] == ENCRYPTION_NONE


def test_encryption_detection():
    plain = {"isPasswordOrEncryptionKeyEncrypted": False, "isEncryptionKeyEncrypted": False}
    key = {"isPasswordOrEncryptionKeyEncrypted": True, "isEncryptionKeyEncrypted": True}
    password = {"isPasswordOrEncryptionKeyEncrypted": True, "isPasswordEncrypted": True}
    assert BackupInfo.from_api(raw_backup("1", encryptedBackupMetadata=plain)).encryption == ENCRYPTION_NONE
    assert BackupInfo.from_api(raw_backup("1", encryptedBackupMetadata=key)).encryption == ENCRYPTION_E2E_KEY
    assert BackupInfo.from_api(raw_backup("1", encryptedBackupMetadata=password)).encryption == ENCRYPTION_E2E_PASSWORD


def test_load_backups_newest_first():
    backups = load_backups([raw_backup("1", "2026-01-01T00:00:00Z"), raw_backup("2", "2026-06-01T00:00:00Z")])
    assert [b.id for b in backups] == ["2", "1"]


def test_select_single_backup_automatically():
    backups = load_backups([raw_backup("1")])
    assert select_backups(backups) == backups


def test_select_requires_choice_when_several():
    backups = load_backups([raw_backup("1"), raw_backup("2")])
    with pytest.raises(BackupSelectionError, match="--backup"):
        select_backups(backups)
    assert len(select_backups(backups, select_all=True)) == 2


def test_select_by_phone_number_formats():
    backups = load_backups([raw_backup("919876543210"), raw_backup("15551234567")])
    assert [b.id for b in select_backups(backups, ["+91 98765-43210"])] == ["919876543210"]
    with pytest.raises(BackupSelectionError, match="Available"):
        select_backups(backups, ["123"])


def test_uploading_backups_need_flag_unless_named():
    backups = load_backups([raw_backup("1", uploading=True)])
    with pytest.raises(BackupSelectionError, match="--include-uploading"):
        select_backups(backups)
    assert select_backups(backups, include_uploading=True) == backups
    assert select_backups(backups, ["1"]) == backups
