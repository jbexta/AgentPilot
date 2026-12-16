
import os.path
import shutil
from contextlib import contextmanager
from contextvars import ContextVar
from packaging import version

disposable_secrets = None
DB_FILEPATH = None  # None will use default
_copy_mode = ContextVar('copy_mode', default=False)
_route = ContextVar('database_route', default=None)
UUID_DEFAULT = (
    "(lower(hex(randomblob(4))) || '-' || lower(hex(randomblob(2))) || '-'"
    " || '4' || substr(lower(hex(randomblob(2))), 2) || '-'"
    " || substr('89ab', abs(random()) % 4 + 1, 1)"
    " || substr(lower(hex(randomblob(2))), 2) || '-'"
    " || lower(hex(randomblob(6))))"
)


@contextmanager
def write_to_copy():
    """Context manager to write to db copy."""
    token = _copy_mode.set(True)
    try:
        yield
    finally:
        _copy_mode.reset(token)


@contextmanager
def write_to_file(filepath, *, exact=False):
    token = _route.set(filepath)
    copy_token = _copy_mode.set(False) if exact else None
    try:
        yield
    finally:
        if copy_token is not None:
            _copy_mode.reset(copy_token)
        _route.reset(token)


def set_db_filepath(path: str):
    global DB_FILEPATH
    DB_FILEPATH = path


def get_db_path():
    from utils.filesystem import get_application_path
    path = _route.get() or DB_FILEPATH or os.path.join(get_application_path(), 'data.db')
    return os.fspath(path) + '.copy' if _copy_mode.get() else os.fspath(path)


# POINT TO sqlite.py
def _connector(connector):
    if connector is None:
        from core.connectors.sqlite import SqliteConnector
        connector = SqliteConnector(db_path=get_db_path())
    return connector


def execute(query, params=None, connector=None):
    return _connector(connector).execute(query, params)


def execute_many(statements, connector=None):
    return _connector(connector).execute_many(statements)


def get_results(query, params=None, return_type='rows', incl_column_names=False, connector=None):
    return _connector(connector).get_results(query, params, return_type, incl_column_names)


def get_scalar(query, params=None, return_type='single', load_json=False, connector=None):
    return _connector(connector).get_scalar(query, params, return_type, load_json)


def check_database_upgrade():
    from utils.sql_upgrade import upgrade_script
    db_path = get_db_path()
    blank_db_path = os.path.join(os.path.dirname(db_path), 'blank.db')
    if not os.path.isfile(db_path) and os.path.isfile(blank_db_path):
        shutil.copyfile(blank_db_path, db_path)
    if not os.path.isfile(db_path):
        raise Exception(f'No database found in {db_path}. Please make sure `data.db` is located in the same directory as this executable.')

    db_version_str = get_scalar("SELECT value as app_version FROM settings WHERE `field` = 'app_version'")
    db_version = version.parse(db_version_str)
    source_version = list(upgrade_script.versions.keys())[-1]
    source_version = version.parse(source_version)
    if db_version > source_version:
        raise Exception('The database originates from a newer version of Agent Pilot. Please download the latest version from github.')
    elif db_version < source_version:
        return db_version
    else:
        return None


def define_table(table_name, relations=None, connector=None):
    return _connector(connector).define_table(table_name, relations)


def drop_column_in_tables(tables, column_name):
    for table in tables:
        column_cnt = get_scalar(f"SELECT COUNT(*) FROM pragma_table_info('{table}') WHERE name = ?", (column_name,))
        if column_cnt:
            execute(f"ALTER TABLE `{table}` DROP COLUMN `{column_name}`")


def ensure_column_in_tables(tables, column_name, column_type, default_value=None, not_null=False, unique=False, force_tables=None):
    for table in tables:
        table_exists = get_scalar(f"SELECT name FROM sqlite_master WHERE type='table' AND name='{table}'")
        if not table_exists:
            continue

        column_cnt = get_scalar(f"SELECT COUNT(*) FROM pragma_table_info('{table}') WHERE name = ?", (column_name,))
        column_exists = column_cnt > 0
        if column_exists and table not in (force_tables or []):
            continue

        def_value = default_value
        if isinstance(default_value, str) and default_value != 'NULL' and not default_value.startswith('('):
            def_value = f'"{default_value}"'
        default_str = f'DEFAULT {def_value}' if def_value else ''
        not_null_str = 'NOT NULL' if not_null else ''
        unique_str = 'UNIQUE' if unique else ''

        try:
            if unique:
                raise Exception("Unique constraint can't be added like this")
            execute(f"ALTER TABLE {table} ADD COLUMN `{column_name}` {column_type} {not_null_str} {default_str}")
            continue
        except Exception as e:
            pass

        old_table_create_stmt = get_scalar(f"SELECT sql FROM sqlite_master WHERE type='table' AND name='{table}'")

        rebuilt_create_stmt_without_column = ''
        for line in old_table_create_stmt.split('\n'):
            if f'"{column_name}"' in line:
                continue
            rebuilt_create_stmt_without_column += line + '\n'

        new_create_stmt = rebuilt_create_stmt_without_column.replace('PRIMARY KEY', f'"{column_name}" {column_type} {default_str} {unique_str},\n\t\t\t\tPRIMARY KEY')
        execute(new_create_stmt.replace(f'CREATE TABLE "{table}"', f'CREATE TABLE "{table}_new"'))

        # insert all data except for the new column
        old_table_columns = get_results(f"PRAGMA table_info({table})")
        old_table_columns = [col[1] for col in old_table_columns if (col[1] != column_name or column_exists)]
        insert_stmt = f"INSERT INTO `{table}_new` (`{'`, `'.join(old_table_columns)}`) SELECT `{'`, `'.join(old_table_columns)}` FROM `{table}`"
        execute(insert_stmt)
        execute(f"DROP TABLE `{table}`")
        execute(f"ALTER TABLE `{table}_new` RENAME TO `{table}`")
        # execute(f"""
        #     CREATE TABLE IF NOT EXISTS "{convert_to_safe_case(new_table_name)}" AS SELECT * FROM "{table}"
        # """)