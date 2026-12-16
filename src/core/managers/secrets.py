import json
import os
from uuid import uuid4

import keyring
from keyring.backends.fail import Keyring as NoKeyring
from keyring.errors import KeyringError, PasswordDeleteError
from typing_extensions import override

from utils import sql
from utils.helpers import BaseManager

KEYRING_SERVICE = 'agentpilot'


def use_disposable_keyring():
    """Keep all keyring clients in the disposable GUI process in memory."""
    from keyring.backend import KeyringBackend

    class MemoryKeyring(KeyringBackend):
        priority = 0

        def __init__(self):
            super().__init__()
            self.values = {}

        def get_password(self, service, username):
            return self.values.get((service, username))

        def set_password(self, service, username, password):
            self.values[service, username] = password

        def delete_password(self, service, username):
            self.values.pop((service, username), None)

    keyring.set_keyring(MemoryKeyring())


class SecretManager(BaseManager):
    """Secrets live in the OS keyring, the `secrets` table only names them.

    A secret missing from the keyring is read from the environment variable
    of the same name, the only source when there is no keyring. Keyring
    values are cached as they're first read.
    """
    llm_crud = False

    def __init__(self, system):
        super().__init__(system, table_name='secrets')
        try:
            self.has_keyring = not isinstance(keyring.get_keyring(), NoKeyring)
        except KeyringError:
            self.has_keyring = False

    @override
    def load(self):
        self.clear()

    def declare(self, name, description, plugin):
        """Register a secret a plugin needs, listing it on the Secrets page."""
        config = json.dumps({'description': description})
        if sql.get_scalar(
                "SELECT COUNT(*) FROM secrets WHERE name = ?", (name,)):
            sql.execute(
                "UPDATE secrets SET kind = ?, config = ? WHERE name = ?",
                (plugin, config, name))
        else:
            sql.execute(
                "INSERT INTO secrets (name, kind, config) VALUES (?, ?, ?)",
                (name, plugin, config))

    def get(self, name, default=''):
        if sql.disposable_secrets is not None:
            return self.stored(name) or default
        return self.stored(name) or os.environ.get(name, default)

    def stored(self, name):
        """The keyring value of a secret, '' if it has none."""
        if sql.disposable_secrets is not None:
            return sql.disposable_secrets.get(name, '')
        if name not in self:
            self[name] = self._read(name)
        return self[name]

    def _read(self, name):
        if not self.has_keyring:
            return ''
        try:
            return keyring.get_password(
                KEYRING_SERVICE, f'secret:{name}') or ''
        except KeyringError:
            self.has_keyring = False
            return ''

    def set(self, name, value):
        if sql.disposable_secrets is not None:
            if value:
                sql.disposable_secrets[name] = value
            else:
                sql.disposable_secrets.pop(name, None)
            return
        if value:
            keyring.set_password(KEYRING_SERVICE, f'secret:{name}', value)
        else:
            try:
                keyring.delete_password(KEYRING_SERVICE, f'secret:{name}')
            except PasswordDeleteError:
                pass
        self[name] = value

    def resolve_provider(self, value, default=''):
        if not value:
            return ''
        if value.startswith('$'):
            if sql.disposable_secrets is not None:
                return sql.disposable_secrets.get(value, default)
            return os.environ.get(value[1:], default)
        if value.startswith('keyring:'):
            return self.stored(value[8:]) or default
        return value  # Legacy value awaiting migration.

    def protect_provider(self, value):
        """Return a reference only after the new key has been saved."""
        if not value or value.startswith('$'):
            return value
        if sql.disposable_secrets is None and not self.has_keyring:
            raise ValueError('No keyring available. Enter a $VARIABLE reference instead.')
        name = 'provider_' + uuid4().hex
        self.set(name, value)
        return 'keyring:' + name

    def migrate(self, name, value):
        """Move a value kept elsewhere into the secret, unless it has one.

        Returns False when it can't be kept, so the old copy must stay.
        """
        if value and value.startswith(('$', 'keyring:')):
            value = self.resolve_provider(value)
            if not value:
                return False
        if not value:
            return True
        existing = self.stored(name)
        if existing:
            return existing == value
        if sql.disposable_secrets is None and not self.has_keyring:
            return False
        try:
            self.set(name, value)
        except KeyringError:
            return False
        return True

    def migrate_api(self, api_name, client_key_secret=None,
                    api_key_secret=None):
        """Move the keys of an `apis` row into secrets, then delete it."""
        rows = sql.get_results(
            "SELECT id, client_key, api_key FROM apis WHERE LOWER(name) = ?",
            (api_name.lower(),))
        if not rows:
            return
        api_id, client_key, api_key = rows[0]
        moved = [self.migrate(name, value) for name, value in (
            (client_key_secret, client_key), (api_key_secret, api_key))
            if name]
        if all(moved):
            self.system.apis.delete(api_id)
