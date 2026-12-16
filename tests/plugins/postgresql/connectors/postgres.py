import os
from types import SimpleNamespace

from psycopg2 import OperationalError, ProgrammingError

import plugins.postgresql.connectors.postgres as pg_mod
from gui import system
from plugins.postgresql.connectors.postgres import PostgresConnector

F = 'Plugins/postgresql/PostgresConnector'
ENV_KEYS = ('DB_HOST', 'DB_NAME', 'DB_USER', 'DB_PASSWORD', 'DB_PORT')


class _Cursor:
    def __init__(self, conn):
        self.conn = conn
        self.rowcount = 0
        self.description = [(name,) for name in conn.columns]

    def execute(self, query, params):
        self.conn.queries.append((query, params))
        if self.conn.fail_query:
            raise ProgrammingError('bad sql')
        self.rowcount = len(self.conn.rows)

    def fetchall(self):
        return list(self.conn.rows)

    def fetchone(self):
        return self.conn.rows[0] if self.conn.rows else None

    def close(self):
        self.conn.closed_cursors += 1


class _Conn:
    def __init__(self, rows=(), columns=('name', 'id')):
        self.rows = list(rows)
        self.columns = columns
        self.fail_query = False
        self.autocommit = False
        self.queries = []
        self.closed_cursors = 0

    def cursor(self):
        return _Cursor(self)


class _Pool:
    def __init__(self, driver, **kwargs):
        self.driver = driver
        self.kwargs = kwargs
        self.returned = []
        self.closed_all = False

    def getconn(self):
        self.driver.gets += 1
        if self.driver.gets <= self.driver.fail_times:
            raise OperationalError('connection refused')
        return self.driver.conn

    def putconn(self, conn, close=False):
        self.returned.append(close)

    def closeall(self):
        self.closed_all = True


class _Driver:
    """Stands in for ``psycopg2``'s pool module."""

    def __init__(self, conn=None, fail_times=0, pool_error=None):
        self.conn = conn or _Conn()
        self.fail_times = fail_times
        self.pool_error = pool_error
        self.pools = []
        self.gets = 0
        self.pool = SimpleNamespace(SimpleConnectionPool=self._make_pool)

    def _make_pool(self, **kwargs):
        if self.pool_error:
            raise self.pool_error
        self.pools.append(_Pool(self, **kwargs))
        return self.pools[-1]


def _patched(driver, sleeps=None):
    """Swap the driver and ``time.sleep`` in for a test; returns undo."""
    old = pg_mod.psycopg2, pg_mod.time
    pg_mod.psycopg2 = driver
    pg_mod.time = SimpleNamespace(
        sleep=(sleeps.append if sleeps is not None else lambda s: None))

    def undo():
        pg_mod.psycopg2, pg_mod.time = old
    return undo


def test_connection_config(main, ui):
    saved = {key: os.environ.get(key) for key in ENV_KEYS}
    try:
        with ui.feature(F):
            names = [
                name for name, _ in system.manager.modules.type_controllers[
                    'connectors'].get_modules(fetch_keys=('name', 'class'))
            ]
            assert 'postgres' in names, f"No postgres connector in {names}"
            for method in ('execute', 'get_results', 'get_scalar',
                           'define_table'):
                assert callable(getattr(PostgresConnector, method, None)), (
                    f"PostgresConnector has no {method}()")
            assert PostgresConnector().define_table('items') is None

        with ui.feature(f'{F}/connection config'):
            for key in ENV_KEYS:
                os.environ.pop(key, None)
            config = PostgresConnector().db_config
            assert config == {
                'host': 'localhost', 'port': 5432, 'connect_timeout': 10,
            }, f"Defaults are {config}"

            os.environ.update(DB_HOST='envhost', DB_NAME='envdb',
                              DB_USER='envuser', DB_PASSWORD='envpw',
                              DB_PORT='6543')
            config = PostgresConnector().db_config
            assert config == {
                'host': 'envhost', 'database': 'envdb', 'user': 'envuser',
                'password': 'envpw', 'port': 6543, 'connect_timeout': 10,
            }, f"Env vars weren't used: {config}"

            config = PostgresConnector(
                host='h', database='d', user='u', password='p', port=1,
                connection_timeout=3).db_config
            assert config == {
                'host': 'h', 'database': 'd', 'user': 'u', 'password': 'p',
                'port': 1, 'connect_timeout': 3,
            }, f"Arguments weren't used: {config}"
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
        db = PostgresConnector(host='h', database='d')

        with ui.feature(f'{F}/connection pool'):
            db.get_results("SELECT 1")
            db.get_results("SELECT 2")
            assert len(driver.pools) == 1, (
                f"The pool was made {len(driver.pools)} times")
            pool = driver.pools[0]
            assert (pool.kwargs['minconn'], pool.kwargs['maxconn'],
                    pool.kwargs['host']) == (1, 30, 'h'), pool.kwargs
            assert conn.autocommit is True, "The connection doesn't autocommit"
            assert pool.returned == [False, False], (
                f"Connections weren't given back: {pool.returned}")
            assert conn.closed_cursors == 2, "Cursors weren't closed"
            small = _Driver()
            undo_small = _patched(small)
            try:
                PostgresConnector(pool_size=4).get_results("SELECT 1")
            finally:
                undo_small()
            assert small.pools[0].kwargs['maxconn'] == 4

        with ui.feature(f'{F}/execute()'):
            conn.rows = [(42,)]
            new_id = db.execute(
                "INSERT INTO items (name) VALUES (%s);  ", ('a',))
            assert new_id == 42, f"INSERT returned {new_id!r}"
            assert conn.queries[-1] == (
                "INSERT INTO items (name) VALUES (%s) RETURNING id", ('a',)
            ), f"Ran {conn.queries[-1]}"
            db.execute("insert into items (name) values ('b') "
                       "returning uuid")
            assert conn.queries[-1][0].endswith('returning uuid'), (
                "RETURNING was added twice")
            conn.rows = []
            assert db.execute("INSERT INTO items DEFAULT VALUES") is None
            conn.rows = [(1,), (2,), (3,)]
            assert db.execute("UPDATE items SET n = 1") == 3
            assert conn.queries[-1] == ("UPDATE items SET n = 1", ())

        with ui.feature(f'{F}/get_results()'):
            conn.rows = [('a', 1), ('b', 2)]
            query = "SELECT name, id FROM items"
            assert db.get_results(query) == [('a', 1), ('b', 2)]
            assert db.get_results(query, return_type='list') == ['a', 'b']
            assert db.get_results(query, return_type='dict') == {
                'a': 1, 'b': 2}
            assert db.get_results(query, return_type='hdict') == {
                'name': 'a', 'id': 1}
            assert db.get_results(query, return_type='tuple') == ('a', 1)
            assert db.get_results(query, incl_column_names=True) == (
                [('a', 1), ('b', 2)], ['name', 'id'])
            conn.rows = []
            assert db.get_results(query, return_type='list') == []
            assert db.get_results(query, return_type='dict') == {}
            assert db.get_results(query, return_type='hdict') is None
            assert db.get_results(query, return_type='tuple') is None

        with ui.feature(f'{F}/get_scalar()'):
            conn.rows = [('{"n": 1}', 'x')]
            assert db.get_scalar("SELECT config") == '{"n": 1}'
            assert db.get_scalar("SELECT config", load_json=True) == {'n': 1}
            assert db.get_scalar("SELECT config", return_type='tuple') == (
                '{"n": 1}', 'x')
            try:
                db.get_scalar("SELECT config", return_type='list')
                raise AssertionError("An unknown return type was accepted")
            except ValueError:
                pass
            conn.rows = []
            assert db.get_scalar("SELECT config") is None
            assert db.get_scalar("SELECT config", load_json=True) is None

        with ui.feature(f'{F}/query errors'):
            db._max_retries = 1
            conn.fail_query = True
            for call in (lambda: db.execute("UPDATE nope"),
                         lambda: db.get_results("SELECT nope"),
                         lambda: db.get_scalar("SELECT nope")):
                try:
                    call()
                    raise AssertionError("A bad query didn't raise")
                except ProgrammingError:
                    pass
            conn.fail_query = False

        with ui.feature(f'{F}/disconnect()'):
            db.disconnect()
            assert driver.pools[0].closed_all, "The pool wasn't closed"
            assert db._pool is None, "disconnect() kept the pool"
            db.disconnect()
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
            db = PostgresConnector()
            assert db.get_scalar("SELECT 7") == 7
            assert driver.gets == 3, f"Connected {driver.gets} times"
            assert sleeps == [1.0, 2.0], f"Waited {sleeps}"

            sleeps.clear()
            driver.gets, driver.fail_times = 0, 10
            try:
                db.get_scalar("SELECT 7")
                raise AssertionError("A dead server didn't raise")
            except OperationalError:
                pass
            assert driver.gets == 3, f"Tried {driver.gets} times, not 3"
            assert sleeps == [1.0, 2.0], f"Waited {sleeps}"

            driver.gets, driver.fail_times = 0, 0
            db._max_retries = 1
            driver.conn.fail_query = True
            pool = driver.pools[0]
            pool.returned.clear()
            try:
                db.get_scalar("SELECT 7")
            except ProgrammingError:
                pass
            assert pool.returned[0] is True, (
                f"A broken connection was given back: {pool.returned}")
        finally:
            undo()

        undo = _patched(_Driver(pool_error=OperationalError('no server')))
        try:
            try:
                PostgresConnector(retry_delay=0).get_results("SELECT 1")
                raise AssertionError("A pool that failed didn't raise")
            except Exception as exc:
                assert 'pool' in str(exc), f"Raised {exc!r}"
        finally:
            undo()
