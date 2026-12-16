import json

from PySide6.QtWidgets import QPushButton, QWidget

from gui import system
from gui.tests import _load_mirror
from utils import sql

chat_tests = _load_mirror('plugins.workflows.pages.chat')
_find = chat_tests._find
TOOL_UUID = 'zz-test-tool-0000-0000'
TOOL_NAME = 'ZZ_test_tool'


def _add_tool(ui):
    config = {
        '_TYPE': 'workflow', 'name': TOOL_NAME, 'inputs': [],
        'members': [chat_tests._member('1', 'text', name='Text', data='zz')],
        'params': [{'name': 'zz_arg', 'description': '', 'type': 'String',
                    'req': True, 'default': ''}],
    }
    sql.execute("INSERT INTO tools (uuid, name, config) VALUES (?, ?, ?)",
                (TOOL_UUID, TOOL_NAME, json.dumps(config)))
    ui.run_on_main(system.manager.tools.load)


def _drop_tool(ui):
    sql.execute("DELETE FROM tools WHERE uuid = ?", (TOOL_UUID,))
    ui.run_on_main(system.manager.tools.load)


def _extension(ui, container, class_name):
    return ui.run_on_main(lambda: next(
        w for w in container.findChildren(QWidget)
        if type(w).__name__ == class_name))


def _confirm_button(ui, bar, text):
    return ui.run_on_main(lambda: next(
        b for b in bar.findChildren(QPushButton) if b.text() == text))


def test_tool(main, ui):
    tool_call = {'tool_uuid': TOOL_UUID, 'tool_call_id': 'zz_call',
                 'name': 'zz_test_tool', 'text': 'ZZ calling tool',
                 'args': json.dumps({'zz_arg': 'first'})}
    calls = []

    async def compute_tool_async(tool_uuid, params=None):
        calls.append((tool_uuid, params))
        return json.dumps({'output': 'zz tool out', 'status': 'success',
                           'tool_uuid': tool_uuid})

    _add_tool(ui)
    context_id = None
    try:
        chat, context_id = chat_tests._show_chat(
            main, ui, chat_tests._workflow(chat_tests.USER, chat_tests.AGENT),
            [('1', 'user', 'zz use the tool'),
             ('2', 'tool', json.dumps(tool_call))])

        with ui.feature('Plugins/workflows/Chat/Bubbles/Tool/display'):
            tool = _find(ui, chat, 'tool', 'zz_call')
            assert chat_tests._plain(ui, tool) == 'ZZ calling tool'
            field = _extension(ui, tool, 'ToolParams').zz_arg_wgt
            assert ui.run_on_main(field.get_value) == 'first', \
                "The param field isn't filled with the call's argument"

        with ui.feature('Plugins/workflows/Chat/Bubbles/Tool/rerun'):
            with chat_tests._patched(system.manager.tools, 'compute_tool_async',
                                     compute_tool_async):
                ui.click_widget(field)
                ui.hotkey('ctrl', 'a')
                ui.type_text('second')
                chat_tests._hover_button(ui, chat, tool, 'btn_rerun')
                ui.wait_until(lambda: calls, message="The tool wasn't rerun")
                chat_tests._wait_idle(ui, chat, context_id)
            assert calls == [(TOOL_UUID, {'zz_arg': 'second'})], f"Ran {calls}"
            result = next(json.loads(m) for r, m in chat_tests._messages(context_id)
                          if r == 'result')
            assert (result['output'], result['tool_call_id']) == (
                'zz tool out', 'zz_call'), f"The result is {result}"
            shown = _find(ui, chat, 'result', 'zz tool out')
            assert chat_tests._plain(ui, shown) == 'zz tool out'

        with ui.feature('Plugins/workflows/Chat/Bubbles/Tool/goto tool'):
            tool = _find(ui, chat, 'tool', 'zz_call')
            chat_tests._hover_button(ui, chat, tool, 'btn_goto_tool')
            tools_page = main.main_pages.pages['tools']
            ui.wait_until(tools_page.isVisible,
                          message="The tool button didn't open the Tools page")
            ui.wait_until(
                lambda: tools_page.tree.currentItem() is not None
                and tools_page.tree.currentItem().text(2) == TOOL_UUID,
                message="The tool isn't selected on the Tools page")
            chat_tests._open_chat(main, ui)

        with ui.feature('Plugins/workflows/Chat/Bubbles/Tool/approval'):
            tool = _find(ui, chat, 'tool', 'zz_call')
            bar = _extension(ui, tool, 'ConfirmBar')
            assert not ui.run_on_main(bar.isVisible), \
                "Approve and Reject show without a pending approval"
            for text, approved in (('Approve', True), ('Reject', False)):
                future = chat_tests._await_approval(
                    ui, chat, context_id, 'zz_call', 'Run zz?')
                try:
                    ui.wait_until(bar.isVisible,
                                  message="Approve and Reject aren't shown")
                    ui.click_widget(_confirm_button(ui, bar, text))
                    ui.wait_until(future.done, message=f"{text} didn't answer")
                    assert ui.run_on_main(future.result) is approved
                    ui.wait_until(lambda: not bar.isVisible(),
                                  message=f"The buttons stay after {text}")
                finally:
                    chat_tests._end_run(ui, context_id)
    finally:
        chat_tests._drop_chats(main, ui, context_id)
        _drop_tool(ui)
