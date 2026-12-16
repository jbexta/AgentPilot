from gui.tests import _load_mirror
from utils import sql

_wf = _load_mirror('plugins.workflows.members.workflow')
F = 'Plugins/workflows/Members/Query'


def test_query(main, ui):
    def query(text, **config):
        wf = _wf._make(main, _wf._config(_wf._member(
            1, {'_TYPE': 'query', 'query': text, **config})))
        messages = _wf._run(wf)
        assert len(messages) == 1, f"The query saved {messages}"
        return messages[0][1:]

    pair = "SELECT 'a', 1 UNION ALL SELECT 'b', 2"
    with _wf._scratch():
        with ui.feature(F + '/results'):
            expected = {
                'Rows': "[('a', 1), ('b', 2)]",
                'List': "['a', 'b']",
                'Dict': "{'a': 1, 'b': 2}",
                'Tuple': "('a', 1)",
            }
            for return_type, output in expected.items():
                got = query(pair, return_type=return_type)
                assert got == ('sys', output), f"{return_type} output {got}"
            got = query("SELECT 'a' AS x, 1 AS y", return_type='Hdict')
            assert got == ('sys', "{'x': 'a', 'y': 1}"), f"Hdict output {got}"
            assert query(pair) == ('sys', expected['Rows']), (
                "The default isn't rows")

        with ui.feature(F + '/scalar'):
            assert query('SELECT 40 + 2', method='Scalar') == ('sys', '42')
            assert query('SELECT 1 WHERE 0', method='Scalar') == (
                'sys', 'None')

        with ui.feature(F + '/execute'):
            try:
                got = query("INSERT INTO settings (field, value) "
                            "VALUES ('ap_test_query', 'x')", method='Execute')
                row_id = sql.get_scalar(
                    "SELECT id FROM settings WHERE field = 'ap_test_query'")
                assert got == ('sys', str(row_id)), (
                    f"Execute output {got}, not the row id {row_id}")
            finally:
                sql.execute(
                    "DELETE FROM settings WHERE field = 'ap_test_query'")
