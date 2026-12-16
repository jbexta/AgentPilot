import json
import logging
from keyring.errors import KeyringError

from typing_extensions import override

from utils.helpers import BaseManager
from utils import sql


class APIManager(BaseManager):
    llm_crud = False  # holds api keys

    def __init__(self, system):
        super().__init__(
            system,
            table_name='apis',
        )

    @override
    def add(self, name, **kwargs):
        references = []
        try:
            for field in ('api_key', 'client_key'):
                if kwargs.get(field):
                    reference = self.system.secrets.protect_provider(kwargs[field])
                    kwargs[field] = reference
                    references.append(reference)
            return super().add(name, **kwargs)
        finally:
            for reference in references:
                self._release(reference)

    def save_credential(self, api_id, field, value):
        if field not in ('client_key', 'api_key'):
            raise ValueError('Unknown credential field')
        row = sql.get_scalar(f"SELECT {field} FROM apis WHERE id = ?", (api_id,), return_type='tuple')
        if row is None:
            raise ValueError('Unknown API')
        reference = self.system.secrets.protect_provider(value)
        try:
            sql.execute(f"UPDATE apis SET {field} = ? WHERE id = ?", (reference, api_id))
        except Exception:
            self._release(reference)
            raise
        self._release(row[0])
        return reference

    def _release(self, reference):
        if not reference or not reference.startswith('keyring:provider_'):
            return
        if sql.get_scalar("SELECT 1 FROM apis WHERE client_key = ? OR api_key = ? LIMIT 1",
                          (reference, reference)):
            return
        try:
            self.system.secrets.set(reference[8:], '')
        except KeyringError:
            logging.warning('Could not remove unused provider keyring entry')

    @override
    def load(self):
        rows = sql.get_results("SELECT id, name, client_key, api_key, config FROM apis")
        self.clear()
        for api_id, name, client, key, config in rows:
            entry = {'config': json.loads(config)}
            for field, value in (('client_key', client), ('api_key', key)):
                if value and not value.startswith(('$', 'keyring:')):
                    try:
                        value = self.save_credential(api_id, field, value)
                    except (ValueError, KeyringError):
                        logging.warning("Legacy credential retained for API %s. "
                                        "Configure a keyring or use $VARIABLE.", api_id)
                entry[field] = self.system.secrets.resolve_provider(value)
            self[name] = entry

    @override
    def delete(self, key, where_field='id'):
        if where_field not in ('id', 'name'):
            raise ValueError('Unsupported API identifier')
        credentials = sql.get_results(f"SELECT client_key, api_key FROM apis WHERE {where_field} = ?", (key,))
        sql.execute_many([
            (f"DELETE FROM models WHERE api_id IN (SELECT id FROM apis WHERE {where_field} = ?)", (key,)),
            (f"DELETE FROM apis WHERE {where_field} = ?", (key,)),
        ])
        for client, token in credentials:
            self._release(client)
            self._release(token)
        self.load()
        self.system.models.load()
        self.system.models.signals.changed.emit()
        self.signals.changed.emit()
