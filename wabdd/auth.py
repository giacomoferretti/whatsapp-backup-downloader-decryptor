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

"""Turn the oauth_token cookie from https://accounts.google.com/EmbeddedSetup into long-lived credentials."""

from __future__ import annotations

from typing import Optional

import gpsoauth

from . import gpsoauth_helper
from .credentials import Credentials
from .utils import generate_android_uid

EMBEDDED_SETUP_URL = "https://accounts.google.com/EmbeddedSetup"


class SignInError(RuntimeError):
    pass


def clean_oauth_token(value: str) -> str:
    """Forgive the usual copy-paste accidents: spaces, quotes, or the whole `oauth_token=...` pair."""
    value = value.strip().strip("'\"").strip()
    if value.startswith("oauth_token="):
        value = value[len("oauth_token=") :]
    return value.split(";", 1)[0].strip()


def sign_in(email: str, oauth_token: str, android_id: Optional[str] = None) -> Credentials:
    """Exchange the cookie for a master token, and check it can read WhatsApp backups."""
    email = email.strip()
    oauth_token = clean_oauth_token(oauth_token)
    if not oauth_token.startswith("oauth2_"):
        raise SignInError("That doesn't look like an oauth_token value; it should start with 'oauth2_4/'.")

    android_id = android_id or generate_android_uid()

    response = gpsoauth.exchange_token(email, oauth_token, android_id)
    if "Token" not in response:
        error = response.get("Error", "unknown error")
        hint = ""
        if error == "BadAuthentication":
            hint = " The cookie has probably expired or was already used: get a fresh one and paste it right away."
        raise SignInError(f"Google refused the sign-in ({error}).{hint}")

    master_token = response["Token"]
    try:
        auth_token = gpsoauth_helper.get_auth_token(master_token, android_id)
    except gpsoauth_helper.AuthException as e:
        error = e.get_extra().get("Error", "unknown error") if isinstance(e.get_extra(), dict) else "unknown error"
        raise SignInError(f"Signed in, but Google refused access to WhatsApp backups ({error}).") from e

    return Credentials(email=email, master_token=master_token, android_id=android_id, auth_token=auth_token)
