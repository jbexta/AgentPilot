import os
import tempfile

from core.connectors.sqlite import SqliteConnector


def test_queries(main, ui):
    db = SqliteConnector(os.path.join(tempfile.mkdtemp(), 'test.db'))

    with ui.feature('Connectors/define_table()'):
        db.define_table('items', relations=['owner_id'])
        db.define_table('items')  # already exists
        columns = db.get_results("PRAGMA table_info(items)")
        names = [column[1] for column in columns]
        assert {'id', 'uuid', 'owner_id', 'name', 'config'} <= set(names)

    with ui.feature('Connectors/execute()'):
        first = db.execute("INSERT INTO items (name) VALUES (?)", ('a',))
        second = db.execute("INSERT INTO items (name) VALUES ('b')")
        assert (first, second) == (1, 2)

    with ui.feature('Connectors/execute_many()'):
        db.execute_many([
            ("INSERT INTO items (name) VALUES (?)", ('c',)),
            "UPDATE items SET config = '{\"n\": 1}' WHERE name = 'a'",
        ])

    with ui.feature('Connectors/get_scalar()'):
        assert db.get_scalar("SELECT COUNT(*) FROM items") == 3
        assert db.get_scalar("SELECT id FROM items WHERE name = 'z'") is None
        assert db.get_scalar(
            "SELECT id, name FROM items WHERE id = ?", (2,),
            return_type='tuple') == (2, 'b')
        assert db.get_scalar(
            "SELECT config FROM items WHERE name = 'a'",
            load_json=True) == {'n': 1}

    with ui.feature('Connectors/get_results()'):
        query = "SELECT name, id FROM items WHERE id <= ? ORDER BY id"
        assert db.get_results(query, (2,)) == [('a', 1), ('b', 2)]
        assert db.get_results(query, (lambda: 2,), 'list') == ['a', 'b']
        assert db.get_results(query, (2,), 'dict') == {'a': 1, 'b': 2}
        assert db.get_results(query, (2,), 'hdict') == {'name': 'a', 'id': 1}
        assert db.get_results(query, (2,), 'tuple') == ('a', 1)
        assert db.get_results(query, (0,), 'tuple') is None
        assert db.get_results(
            query, (1,), incl_column_names=True) == ([('a', 1)], ['name', 'id'])
