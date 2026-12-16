import json

from gui.tests import _load_mirror

chat_tests = _load_mirror('plugins.workflows.pages.chat')


def test_result(main, ui):
    output = json.dumps({'output': 'zz result out', 'status': 'success'})
    chat, context_id = chat_tests._show_chat(
        main, ui, chat_tests._workflow(chat_tests.USER, chat_tests.AGENT),
        [('1', 'user', 'zz results'), ('2', 'result', output),
         ('2', 'result', 'zz not json')])
    try:
        with ui.feature('Plugins/workflows/Chat/Bubbles/Result/output'):
            result = chat_tests._find(ui, chat, 'result', 'zz result out')
            assert chat_tests._plain(ui, result) == 'zz result out'

        with ui.feature('Plugins/workflows/Chat/Bubbles/Result/invalid'):
            result = chat_tests._find(ui, chat, 'result', 'zz not json')
            assert chat_tests._plain(ui, result) == 'Error parsing result'
    finally:
        chat_tests._drop_chats(main, ui, context_id)
