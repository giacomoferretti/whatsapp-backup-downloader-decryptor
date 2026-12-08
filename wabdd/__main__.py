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

import sys

import click

from . import __version__
from .commands import decrypt, download, logout, token, verify
from .commands import list as list_command


def _safe_console_output():
    # Windows consoles and redirected output often use a legacy code page: never crash on a character
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass


@click.group()
@click.version_option(__version__, prog_name="wabdd")
def cli():
    """Download (and decrypt) your WhatsApp backups from Google Drive."""
    _safe_console_output()


cli.add_command(token.token)
cli.add_command(list_command.list_backups)
cli.add_command(download.download)
cli.add_command(verify.verify)
cli.add_command(decrypt.decrypt)
cli.add_command(logout.logout)

if __name__ == "__main__":
    cli()
