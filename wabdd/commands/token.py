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

import pathlib

import click

from .. import credentials
from ..auth import EMBEDDED_SETUP_URL, SignInError, sign_in
from .common import fail


@click.command(name="token")
@click.argument("email")
@click.option(
    "--store",
    type=click.Choice(["auto", credentials.STORE_KEYRING, credentials.STORE_FILE]),
    default="auto",
    show_default=True,
    help="Where to keep the tokens: the system credential store (keyring) or files in tokens/.",
)
@click.option("--token-file", help="Save the access token to this file (implies --store file).", default=None)
@click.option("--master-token", help="Save the master token to this file (implies --store file).", default=None)
@click.option("--android-id", help="Android ID", default=None)
def token(email: str, store: str, token_file: str, master_token: str, android_id: str):
    """Sign in to Google so wabdd can read your WhatsApp backups."""
    if store == "auto":
        store = credentials.STORE_KEYRING if credentials.keyring_available() else credentials.STORE_FILE
    if token_file or master_token:
        store = credentials.STORE_FILE
    if store == credentials.STORE_KEYRING and not credentials.keyring_available():
        fail("No system credential store is available on this computer; use --store file")

    click.echo(f"1. Open {EMBEDDED_SETUP_URL} in a private browser window and sign in as {email}.")
    click.echo("2. Click 'I agree' (the page then keeps loading; that is expected).")
    click.echo("3. Developer tools (F12) > Application > Cookies > accounts.google.com > copy the 'oauth_token' value.")
    click.echo("The value is hidden while you paste it. It expires within minutes and works once.")
    oauth_token = click.prompt('Paste "oauth_token"', hide_input=True)

    try:
        creds = sign_in(email, oauth_token, android_id)
    except SignInError as e:
        fail(str(e))

    if store == credentials.STORE_KEYRING:
        where = credentials.save(creds, credentials.STORE_KEYRING)
        click.secho(f"Signed in. Your tokens are saved in {where}.", fg="green")
        click.echo(f"Next: wabdd list --account {email}")
    elif token_file or master_token:
        # Explicit paths, as in earlier versions
        if master_token:
            path = pathlib.Path(master_token)
            credentials._write_private(path, creds.master_token)
            credentials._write_private(credentials.android_id_path_for(path), creds.android_id)
            click.echo(f"Master token saved to {path}")
        if token_file:
            credentials._write_private(pathlib.Path(token_file), creds.auth_token)
            click.echo(f"Access token saved to {token_file}")
        click.secho("Signed in.", fg="green")
    else:
        where = credentials.save(creds, credentials.STORE_FILE)
        click.secho(f"Signed in. Your tokens are saved in {where}", fg="green")
        click.secho("Keep that folder private: it gives access to your Google account.", fg="yellow")
        click.echo(f"Next: wabdd list --account {email}")

    click.echo(f"When you are done, run `wabdd logout {email}`.")
