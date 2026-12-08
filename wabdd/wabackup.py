# Copyright 2024 Giacomo Ferretti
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

from __future__ import annotations

import threading
from typing import Any, Dict, Iterator, Optional
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from . import gpsoauth_helper, utils
from .constants import USER_AGENT

BASE_URL = "https://backup.googleapis.com/v1/"

# (connect, read) timeout in seconds. Without one, a stalled connection would hang forever.
DEFAULT_TIMEOUT = (15, 60)


class AuthError(ValueError):
    """The tokens were rejected and could not be refreshed. Run `wabdd token` again."""


class ApiError(RuntimeError):
    """The backup API returned an unexpected error."""

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


def _make_session(retries: int) -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=retries,
        connect=retries,
        read=retries,
        status=retries,
        backoff_factor=1,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_maxsize=32)
    session.mount("https://", adapter)
    session.headers["User-Agent"] = USER_AGENT
    return session


class WaBackup:
    """Read-only client for the WhatsApp backups stored in a Google account.

    It only ever sends GET requests to backup.googleapis.com, so it cannot change or delete a backup.
    Safe to share between threads: each thread gets its own HTTP session, and token refreshes are serialized.
    """

    def __init__(
        self,
        auth_token: Optional[str],
        master_token: Optional[str],
        android_id: Optional[str] = None,
        retries: int = 5,
        timeout=DEFAULT_TIMEOUT,
    ):
        # Check if at least one token is provided
        if not (auth_token or master_token):
            raise ValueError("At least one token must be provided")

        self.auth_token = auth_token
        self.master_token = master_token
        self.android_id = android_id or utils.generate_android_uid()
        self.retries = retries
        self.timeout = timeout

        self._refresh_lock = threading.Lock()
        self._local = threading.local()

    # -- HTTP plumbing ---------------------------------------------------------------------------

    @property
    def _session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = self._local.session = _make_session(self.retries)
        return session

    def _refresh_auth_token(self, rejected_token: Optional[str]) -> None:
        with self._refresh_lock:
            # Another thread may already have refreshed it while we waited for the lock
            if self.auth_token is not None and self.auth_token != rejected_token:
                return

            if not self.master_token:
                raise AuthError(
                    "The access token has expired and no master token is available to renew it. "
                    "Run `wabdd token` again."
                )

            try:
                self.auth_token = gpsoauth_helper.get_auth_token(self.master_token, self.android_id)
            except gpsoauth_helper.AuthException as e:
                raise AuthError(
                    "Google refused to renew the access token. The master token may have been revoked; "
                    "run `wabdd token` again."
                ) from e

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None, **kwargs) -> requests.Response:
        url = BASE_URL + quote(path)
        kwargs.setdefault("timeout", self.timeout)

        if self.auth_token is None:
            self._refresh_auth_token(None)

        for attempt in range(2):
            token = self.auth_token
            r = self._session.get(url, headers={"Authorization": f"Bearer {token}"}, params=params, **kwargs)

            # If the request is unauthorized, refresh the auth token once and try again
            if r.status_code == 401 and attempt == 0:
                r.close()
                self._refresh_auth_token(token)
                continue

            if r.status_code == 401:
                r.close()
                raise AuthError("Google rejected the access token. Run `wabdd token` again.")

            return r

        raise AssertionError("unreachable")

    def _get_page(self, path: str, page_token: Optional[str] = None) -> Dict[str, Any]:
        r = self._get(path, None if page_token is None else {"pageToken": page_token})
        if not r.ok:
            raise ApiError(f"Listing {path} failed: HTTP {r.status_code} {r.text[:200]}", r.status_code)
        return r.json()

    def _list_path(self, path: str) -> Iterator[Dict[str, Any]]:
        last_component = path.split("/")[-1]
        page_token = None
        while True:
            page = self._get_page(path, page_token)

            # Early exit if no key is found (e.g. no backups)
            if last_component not in page:
                break

            # Yield each item in the page
            yield from page[last_component]

            # If there is no nextPageToken, we are done
            if "nextPageToken" not in page:
                break

            page_token = page["nextPageToken"]

    # -- Public API ------------------------------------------------------------------------------

    def download(self, path: str) -> requests.Response:
        """Start a streamed download of one backup file. The caller must close the response."""
        return self._get(path, params={"alt": "media"}, stream=True)

    def get_backups(self) -> Iterator[Dict[str, Any]]:
        return self._list_path("clients/wa/backups")

    def backup_files(self, backup: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
        return self._list_path("{}/files".format(backup["name"]))
