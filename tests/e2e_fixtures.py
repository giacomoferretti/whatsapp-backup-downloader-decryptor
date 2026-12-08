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

"""Build realistic end-to-end encrypted backup files (.crypt15 databases, .mcrypt1 media) with a known key.

The formats mirror what wabdd's decryption reads: wa-crypt-tools' Database15 for databases, and for media
the AES-GCM key/IV derived from the file name with encryptionloop() plus the HMAC-authenticated, AES-CBC
encrypted metadata that Google Drive lists next to each file.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import zlib

from Cryptodome.Cipher import AES
from wa_crypt_tools.lib.db.db15 import Database15
from wa_crypt_tools.lib.key.key15 import Key15
from wa_crypt_tools.lib.props import Props
from wa_crypt_tools.lib.utils import encryptionloop, get_mcrypt1_name

SQLITE_HEADER = b"SQLite format 3\x00"


def make_key(seed: int = 1):
    raw = hashlib.sha256(f"wabdd-test-key-{seed}".encode()).digest()
    return raw.hex(), Key15(keyarray=raw)


def sqlite_bytes(label: str) -> bytes:
    return SQLITE_HEADER + f"fake database {label} ".encode() * 200


def crypt15(key: Key15, plaintext: bytes, compress: bool = True, multifile: bool = False) -> bytes:
    data = zlib.compress(plaintext) if compress else plaintext
    encrypted = Database15(iv=os.urandom(16)).encrypt(key, Props(), data)
    if multifile:
        # Multi-file backups have no trailing MD5: header + ciphertext + GCM tag
        encrypted = encrypted[:-16]
    return encrypted


def mcrypt1(key: Key15, real_name: str, plaintext: bytes, update_time: str = "2026-01-02T03:04:05+00:00"):
    """Returns (file name on Drive, encrypted bytes, metadata as listed by Google: base64)."""
    name_hash = get_mcrypt1_name(key=key, name=real_name, md5=hashlib.md5(plaintext).digest())
    derived = encryptionloop(first_iteration_data=key.get_root(), message=name_hash, output_bytes=48)
    cipher = AES.new(derived[:32], AES.MODE_GCM, derived[32:48])
    encrypted = cipher.encrypt(plaintext)

    meta = json.dumps({"name": real_name, "updateTime": update_time}).encode()
    pad = 16 - len(meta) % 16
    meta += bytes([pad]) * pad
    iv = os.urandom(16)
    enc_meta = AES.new(key.get_metadata_encryption(), AES.MODE_CBC, iv).encrypt(meta)
    mac = hmac.new(key.get_metadata_authentication(), iv + enc_meta, "sha256").digest()
    blob = bytes([16]) + iv + bytes([32]) + mac + enc_meta
    return name_hash.hex() + ".mcrypt1", encrypted, base64.b64encode(blob).decode()


def e2e_backup(key: Key15, multifile: bool = False):
    """Files of an end-to-end encrypted backup as Google lists them: {relative path: (bytes, metadata)}."""
    files = {
        "Databases/msgstore.db.crypt15": (crypt15(key, sqlite_bytes("msgstore"), multifile=multifile), None),
        "Backups/wa.db.crypt15": (crypt15(key, sqlite_bytes("wa")), None),
    }
    media = {
        "Media/WhatsApp Images/IMG-20260101-WA0001.jpg": b"\xff\xd8\xff" + b"jpeg" * 3000,
        "Media/WhatsApp Video/VID-20260101-WA0002.mp4": b"\x00\x00\x00\x18ftyp" + b"mp4" * 3000,
        "Media/WhatsApp Voice Notes/202601/PTT-20260101-WA0003.opus": b"OggS" + b"opus" * 500,
    }
    for real_name, body in media.items():
        drive_name, encrypted, metadata = mcrypt1(key, real_name, body)
        folder = real_name.rsplit("/", 1)[0]
        files[f"{folder}/{drive_name}"] = (encrypted, metadata)
    return files, media
