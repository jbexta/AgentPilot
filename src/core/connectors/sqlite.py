##
import json
import os
import sqlite3
import threading
from decimal import Decimal

# Register adapter to allow Decimal values in query parameters
sqlite3.register_adapter(Decimal, str)

sql_thread_lock = threading.RLock()
_connections = {}  # db path: (inode, connection)


def get_connection(db_path):
    """A shared connection per db file, reopened if the file was replaced."""
    db_path = os.path.realpath(db_path)
    inode = os.stat(db_path).st_ino if os.path.exists(db_path) else None
    cached = _connections.get(db_path)
    if cached and cached[0] == inode:
        return cached[1]
    if cached:
        cached[1].close()
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.execute('PRAGMA cache_size = -100000')  # KiB
    _connections[db_path] = (os.stat(db_path).st_ino, conn)
    return conn


def close_connection(db_path):
    """Release the cached handle before replacing or removing a database."""
    with sql_thread_lock:
        cached = _connections.pop(os.path.realpath(db_path), None)
        if cached:
            cached[1].close()


class SqliteConnector:
    def __init__(self, db_path=None):
        self._db_path = db_path

    @property
    def db_path(self):
        if self._db_path:
            return self._db_path
        from utils.sql import get_db_path
        return get_db_path()

    def execute(self, query, params=None):
        with sql_thread_lock:
            with get_connection(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute(query, params or ())
                cursor.close()
                return cursor.lastrowid

    def execute_many(self, statements):
        """Execute a list of (query, params) statements in a single transaction/connection.

        Collapses many writes into one commit, avoiding thousands of separate
        connections/fsyncs (which freezes the app during bulk operations).
        """
        with sql_thread_lock:
            with get_connection(self.db_path) as conn:
                cursor = conn.cursor()
                for statement in statements:
                    query, params = statement if isinstance(statement, tuple) else (statement, None)
                    cursor.execute(query, params or ())
                cursor.close()

    def get_results(self, query, params=None, return_type='rows', incl_column_names=False):
        with sql_thread_lock, get_connection(self.db_path) as conn:
            cursor = conn.cursor()

            if isinstance(params, (list, tuple)):
                param_list = [
                    p() if callable(p) else p
                    for p in params
                ]
                cursor.execute(query, param_list)
            elif isinstance(params, dict):
                param_dict = {
                    k: v() if callable(v) else v
                    for k, v in params.items()
                }
                cursor.execute(query, param_dict)
            else:
                cursor.execute(query)

            rows = cursor.fetchall()
            cursor.close()

        col_names = [description[0] for description in cursor.description]

        if return_type == 'list':
            ret_val = [row[0] for row in rows]
        elif return_type == 'dict':
            ret_val = {row[0]: row[1] for row in rows}
        elif return_type == 'hdict':
            # use col names as keys and first row as values
            if len(rows) == 0:
                return None
            ret_val = {col_names[i]: rows[0][i] for i in range(len(col_names))}
        elif return_type == 'tuple':
            if len(rows) == 0:
                return None
            ret_val = rows[0]
        else:
            ret_val = rows

        if incl_column_names:
            return ret_val, col_names
        else:
            return ret_val

    def get_scalar(self, query, params=None, return_type='single', load_json=False):
        with sql_thread_lock, get_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(query, params or ())
            row = cursor.fetchone()
            cursor.close()

            if row is None:
                return None

            if return_type == 'single':
                return row[0] if not load_json else json.loads(row[0])
            elif return_type == 'tuple':
                return row
            else:
                raise Exception(f"Unknown return type: {return_type}")

    def define_table(self, table_name, relations=None):
        from utils.helpers import convert_to_safe_case
        from utils.sql import UUID_DEFAULT
        if not table_name:
            return
        exists = self.get_scalar(f"SELECT name FROM sqlite_master WHERE type='table' AND name='{table_name}'")
        if exists:
            return
        create_schema = f"""
            CREATE TABLE IF NOT EXISTS "{convert_to_safe_case(table_name)}" (
                "id"	INTEGER,
                "uuid"	TEXT DEFAULT {UUID_DEFAULT} UNIQUE,
                {' '.join([f'"{rel}" INTEGER,' for rel in relations]) if relations else ''}
                "name"	TEXT NOT NULL DEFAULT '',
                "kind"	TEXT NOT NULL DEFAULT '',
                "config"	TEXT NOT NULL DEFAULT '{{}}',
                "metadata"	TEXT NOT NULL DEFAULT '{{}}',
                "parent_id"	INTEGER DEFAULT NULL,
                "folder_id"	INTEGER DEFAULT NULL,
                "pinned"	INTEGER DEFAULT 0,
                "baked"	INTEGER DEFAULT 0,
                "ordr"	INTEGER DEFAULT 0,
                PRIMARY KEY("id" AUTOINCREMENT)
            )
        """
        # print(create_schema)
        self.execute(create_schema)