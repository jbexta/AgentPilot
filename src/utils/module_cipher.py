"""Encrypts database configs with a key in the OS keyring.

Modules have their source encrypted, and tables in `ENCRYPTED_TABLES`
their whole config. Text is XORed with a SHAKE-256 keystream and tagged
with HMAC-SHA256 over the row's uuid, so it can't be written, or moved
between rows, without the key. An encrypted config is stored as a JSON
string, so SQLite's json functions read it as a scalar instead of failing.
"""
import base64
import functools
import hashlib
import hmac
import json
import secrets

import keyring
from keyring.errors import KeyringError

from utils import sql

PREFIX = 'enc:v1:'
ENCRYPTED_TABLES = {'environments'}


@functools.cache
def get_key():
    """The key, created on first use, or None without a keyring."""
    try:
        stored = keyring.get_password('agentpilot', 'modules_key')
        if not stored:
            stored = base64.b64encode(secrets.token_bytes(32)).decode()
            keyring.set_password('agentpilot', 'modules_key', stored)
    except KeyringError:
        return None
    return base64.b64decode(stored)


def _required_key():
    key = get_key()
    if key is None:
        raise RuntimeError('No keyring available to encrypt database configs')
    return key


def _xor(key, nonce, data):
    stream = hashlib.shake_256(key + nonce).digest(len(data))
    return bytes(a ^ b for a, b in zip(data, stream))


def _tag(key, uuid, nonce, ciphertext):
    return hmac.digest(key, uuid.encode() + nonce + ciphertext, 'sha256')


def _seal(text, uuid):
    key = _required_key()
    nonce = secrets.token_bytes(16)
    ciphertext = _xor(key, nonce, text.encode())
    raw = nonce + ciphertext + _tag(key, uuid, nonce, ciphertext)
    return PREFIX + base64.b64encode(raw).decode()


def _unseal(text, uuid):
    if not isinstance(text, str) or not text.startswith(PREFIX):
        raise ValueError('Not encrypted')
    key = _required_key()
    raw = base64.b64decode(text[len(PREFIX):])
    nonce, ciphertext, tag = raw[:16], raw[16:-32], raw[-32:]
    if not hmac.compare_digest(tag, _tag(key, uuid, nonce, ciphertext)):
        raise ValueError('Failed its integrity check')
    return _xor(key, nonce, ciphertext).decode()


def encrypt_config(config, uuid):
    """A copy of a module config with its source encrypted."""
    data = config.get('data', '')
    if data.startswith(PREFIX):
        return config
    return {**config, 'data': _seal(data, uuid)}


def decrypt_config(config, uuid):
    """A copy of a module config with its source decrypted. Raises
    ValueError if it isn't encrypted or was tampered with."""
    return {**config, 'data': _unseal(config.get('data', ''), uuid)}


def encrypt_unbaked_modules():
    if get_key() is None:
        return
    for row_id, uuid, config in sql.get_results(
            "SELECT id, uuid, config FROM modules WHERE baked = 0"):
        config = encrypt_config(json.loads(config), uuid)
        sql.execute("UPDATE modules SET config = ? WHERE id = ?",
                    (json.dumps(config), row_id))


def seal_config(table, uuid, config):
    """The text to store as the config of `table`'s row `uuid`."""
    text = json.dumps(config)
    if table not in ENCRYPTED_TABLES:
        return text
    return json.dumps(_seal(text, f'{table}:{uuid}'))


def _row_uuid(table, item_id):
    return sql.get_scalar(f"SELECT uuid FROM `{table}` WHERE id = ?", (item_id,))


def load_row_config(table, item_id, stored):
    """The config stored as `stored` in `table`'s row `item_id`. Raises
    ValueError if it should be encrypted but isn't, or was tampered with."""
    if table not in ENCRYPTED_TABLES:
        return json.loads(stored)
    uuid = _row_uuid(table, item_id)
    return json.loads(_unseal(json.loads(stored), f'{table}:{uuid}'))


def dump_row_config(table, item_id, config):
    """Like `seal_config`, for row `item_id`."""
    if table not in ENCRYPTED_TABLES:
        return json.dumps(config)
    return seal_config(table, _row_uuid(table, item_id), config)


def encrypt_plaintext_rows(table):
    """Encrypts the rows of `table` that aren't, trusting their content."""
    for row_id, uuid, stored in sql.get_results(
            f"SELECT id, uuid, config FROM `{table}`"):
        config = json.loads(stored)
        if isinstance(config, str) and config.startswith(PREFIX):
            continue
        sql.execute(f"UPDATE `{table}` SET config = ? WHERE id = ?",
                    (seal_config(table, uuid, config), row_id))


def encrypt_new_tables():
    """Encrypts the plaintext rows of unbaked modules and of each table in
    `ENCRYPTED_TABLES`, once per table. The tables done are kept in the
    keyring, not the database, so plaintext written later is refused."""
    if get_key() is None:
        return
    done = set(json.loads(
        keyring.get_password('agentpilot', 'encrypted_tables') or '[]'))
    tables = ENCRYPTED_TABLES | {'modules'}
    for table in tables - done:
        if table == 'modules':
            encrypt_unbaked_modules()
        else:
            encrypt_plaintext_rows(table)
    keyring.set_password('agentpilot', 'encrypted_tables',
                         json.dumps(sorted(tables | done)))
