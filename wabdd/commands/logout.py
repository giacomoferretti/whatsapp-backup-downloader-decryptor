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
from __future__ import annotations

import click

from .. import credentials


@click.command(name="logout")
@click.argument("email")
def logout(email: str):
    """Forget the saved Google sign-in for EMAIL, and explain how to revoke it at Google."""
    removed = credentials.delete(email)
    if removed:
        click.secho("Removed:", fg="green")
        for item in removed:
            click.echo(f"  {item}")
    else:
        click.echo(f"No saved sign-in found for {email} on this computer.")

    click.echo()
    click.echo("The token also stays valid at Google until you sign it out there:")
    click.echo(f"  1. Open {credentials.GOOGLE_DEVICES_URL}")
    click.echo('  2. Pick the "Android" device that appeared when you ran `wabdd token` (not your real phone)')
    click.echo("  3. Choose Sign out")
