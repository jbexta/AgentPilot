import os
from types import SimpleNamespace

from mysql.connector.errors import InterfaceError, ProgrammingError

import plugins.mysql.connectors.mysql as mysql_mod
from gui import system
from plugins.mysql.connectors.mysql import MysqlConnector

F = 'Plugins/mysql/MysqlConnector'
ENV_KEYS = ('DB_HOST', 'DB_NAME', 'DB_USER', 'DB_PASSWORD')


class _Cursor:
    def __init__(self, conn):
        self.conn = conn
        self.rowcount = 0

    def execute(self, query, params):
        self.conn.queries.append((query, params))
        if self.conn.fail_query:
            raise ProgrammingError('bad sql')
        self.rowcount = len(self.conn.rows)

    def fetchall(self):
        return list(self.conn.rows)

    def close(self):
        self.conn.closed_cursors += 1


class _Conn:
    def __init__(self, rows=(), autocommit=True, fail_query=False):
        self.rows = list(rows)
        self.autocommit = autocommit
        self.fail_query = fail_query
        self.queries = []
        self.closed = 0
        self.closed_cursors = 0
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, **kwargs):
        return _Cursor(self)

    def is_connected(self):
        return True

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed += 1


class _Driver:
    """Stands in for ``mysql.connector.pooling``: hands out ``conn``,
    failing the first ``fail_times`` times."""

    def __init__(self, conn=None, fail_times=0, pool_error=None):
        self.conn = conn or _Conn()
        self.fail_times = fail_times
        self.pool_error = pool_error
        self.pools = []
        self.gets = 0

    def MySQLConnectionPool(self, **config):
        if self.pool_error:
            raise self.pool_error
        self.pools.append(config)
        return SimpleNamespace(get_connection=self._get)

    def _get(self):
        self.gets += 1
        if self.gets <= self.fail_times:
            raise InterfaceError('connection refused')
        return self.conn


def _patched(driver, sleeps=None):
    """Swap the driver and ``time.sleep`` in for a test; returns undo."""
    old = mysql_mod.pooling, mysql_mod.time
    mysql_mod.pooling = driver
    mysql_mod.time = SimpleNamespace(
        sleep=(sleeps.append if sleeps is not None else lambda s: None))

    def undo():
        mysql_mod.pooling, mysql_mod.time = old
    return undo


def test_connection_config(main, ui):
    saved = {key: os.environ.get(key) for key in ENV_KEYS}
    try:
        with ui.feature(F):
            names = [
                name for name, _ in system.manager.modules.type_controllers[
                    'connectors'].get_modules(fetch_keys=('name', 'class'))
            ]
            assert 'mysql' in names, f"No mysql connector in {names}"
            for method in ('execute', 'get_results', 'get_scalar',
                           'define_table'):
                assert callable(getattr(MysqlConnector, method, None)), (
                    f"MysqlConnector has no {method}()")
            assert MysqlConnector().define_table('items') is None

        with ui.feature(f'{F}/connection config'):
            for key in ENV_KEYS:
                os.environ.pop(key, None)
            config = MysqlConnector().db_config
            assert config == {
                'host': 'localhost', 'connection_timeout': 10,
                'autocommit': True, 'charset': 'utf8mb4',
                'use_unicode': True, 'sql_mode': 'TRADITIONAL',
            }, f"Defaults are {config}"

            os.environ.update(DB_HOST='envhost', DB_NAME='envdb',
                              DB_USER='envuser', DB_PASSWORD='envpw')
            config = MysqlConnector().db_config
            assert (config['host'], config['database'], config['user'],
                    config['password']) == (
                'envhost', 'envdb', 'envuser', 'envpw'), (
                f"Env vars weren't used: {config}")

            config = MysqlConnector(host='h', database='d', user='u',
                                    password='p', connection_timeout=3
                                    ).db_config
            assert (config['host'], config['database'], config['user'],
                    config['password'], config['connection_timeout']) == (
                'h', 'd', 'u', 'p', 3), f"Arguments weren't used: {config}"
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_pool_and_queries(main, ui):
    conn = _Conn(rows=[('a', 1), ('b', 2)])
    driver = _Driver(conn)
    undo = _patched(driver)
    try:
        db = MysqlConnector(host='h', database='d')

        with ui.feature(f'{F}/connection pool'):
            assert db.pool_config['pool_size'] == 30
            assert db.pool_config['pool_reset_session'] is True
            assert MysqlConnector(pool_size=4).pool_config['pool_size'] == 4
            db.get_results("SELECT 1")
            db.get_results("SELECT 2")
            assert len(driver.pools) == 1, (
                f"The pool was made {len(driver.pools)} times")
            assert driver.pools[0]['host'] == 'h'
            assert conn.closed >= 2, "Connections weren't given back"
            assert conn.closed_cursors == 2, "Cursors weren't closed"

        with ui.feature(f'{F}/get_results()'):
            query = "SELECT name, id FROM items WHERE id <= %s"
            assert db.get_results(query, (2,)) == [('a', 1), ('b', 2)]
            assert conn.queries[-1] == (query, (2,))
            assert db.get_results(query, None, 'list') == ['a', 'b']
            assert conn.queries[-1][1] == (), "None params weren't ()"
            assert db.get_results(query, (2,), 'dict') == {'a': 1, 'b': 2}
            try:
                db.get_results(query, (2,), 'hdict')
                raise AssertionError("An unknown return type was accepted")
            except ValueError:
                pass
            conn.rows = []
            assert db.get_results(query, (0,), 'list') == []
            assert db.get_results(query, (0,), 'dict') == {}
            assert db.get_results(query, (0,)) == []

        with ui.feature(f'{F}/get_scalar()'):
            conn.rows = [('{"n": 1}',), ('x',)]
            assert db.get_scalar("SELECT config") == '{"n": 1}'
            assert db.get_scalar("SELECT config", load_json=True) == {'n': 1}
            conn.rows = []
            assert db.get_scalar("SELECT config") is None
            assert db.get_scalar("SELECT config", load_json=True) is None

        with ui.feature(f'{F}/execute()'):
            conn.rows = [(1,), (2,), (3,)]
            assert db.execute("UPDATE items SET n = 1") == 3
            assert conn.commits == 0, "Committed while autocommitting"
            conn.autocommit = False
            assert db.execute("UPDATE items SET n = %s", [2]) == 3
            assert conn.commits == 1, "Didn't commit without autocommit"

        with ui.feature(f'{F}/query errors'):
            db._max_retries = 1
            conn.fail_query = True
            for call in (lambda: db.execute("UPDATE nope"),
                         lambda: db.get_results("SELECT nope")):
                try:
                    call()
                    raise AssertionError("A bad query didn't raise")
                except ProgrammingError:
                    pass
            assert conn.rollbacks == 1, "A failed execute didn't roll back"

        with ui.feature(f'{F}/disconnect()'):
            db.disconnect()
            assert db._pool is None, "disconnect() kept the pool"
            db.disconnect()
            conn.fail_query = False
            db.get_results("SELECT 1")
            assert len(driver.pools) == 2, "No new pool after disconnect()"
    finally:
        undo()


def test_retries(main, ui):
    with ui.feature(f'{F}/retries'):
        sleeps = []
        driver = _Driver(_Conn(rows=[(7,)]), fail_times=2)
        undo = _patched(driver, sleeps)
        try:
            db = MysqlConnector()
            assert db.get_scalar("SELECT 7") == 7
            assert driver.gets == 3, f"Connected {driver.gets} times"
            assert sleeps == [1.0, 2.0], f"Waited {sleeps}"

            sleeps.clear()
            driver.gets, driver.fail_times = 0, 10
            try:
                db.get_scalar("SELECT 7")
                raise AssertionError("A dead server didn't raise")
            except InterfaceError:
                pass
            assert driver.gets == 3, f"Tried {driver.gets} times, not 3"
            assert sleeps == [1.0, 2.0], f"Waited {sleeps}"
        finally:
            undo()

        undo = _patched(_Driver(pool_error=InterfaceError('no server')))
        try:
            try:
                MysqlConnector(retry_delay=0).get_results("SELECT 1")
                raise AssertionError("A pool that failed didn't raise")
            except Exception as exc:
                assert 'pool' in str(exc), f"Raised {exc!r}"
        finally:
            undo()
