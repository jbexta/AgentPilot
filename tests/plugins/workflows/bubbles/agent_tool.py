import json
import os
import shutil
import tempfile

import PySide6.QtGui
from PySide6.QtGui import QTextCursor

from gui.tests import _load_mirror

chat_tests = _load_mirror('plugins.workflows.pages.chat')


def _use(use_id, name, tool_input=None, **extra):
    return ('2', 'agent_tool', json.dumps(
        {'id': use_id, 'name': name, 'input': tool_input or {}, **extra}))


def _link_point(bubble, text):
    """The screen point of the second character of ``text`` in the
    bubble."""
    found = bubble.document().find(text)
    cursor = QTextCursor(bubble.document())
    cursor.setPosition(found.selectionStart() + 2)
    point = bubble.cursorRect(cursor).center()
    point.setX(point.x() - 2)
    global_point = bubble.viewport().mapToGlobal(point)
    return global_point.x(), global_point.y()


def test_agent_tool(main, ui):
    folder = tempfile.mkdtemp()
    edited = os.path.join(folder, 'zz_diff_file.py')
    with open(edited, 'w') as f:
        f.write('zz a\nzz c\n')
    cwd = ui.run_on_main(
        lambda: chat_tests._chat(main).workflow.params.get('cwd'))
    read_path = os.path.join('zz_dir', 'zz_read.py')
    diff = {'path': edited, 'old_text': 'zz a\nzz b', 'new_text': 'zz a\nzz c'}
    chat, context_id = chat_tests._show_chat(
        main, ui, chat_tests._workflow(chat_tests.USER, chat_tests.AGENT), [
            ('1', 'user', 'zz code something'),
            _use('zz_bash', 'Bash', {'command': 'ls zz', 'run_in_background': True,
                                     'description': 'zz listing'}),
            _use('zz_read', 'Read', {'file_path': os.path.join(cwd, read_path),
                                     'offset': 10, 'limit': 20}),
            _use('zz_search', 'WebSearch', {'query': 'zz query'}),
            _use('zz_plan', 'ExitPlanMode', {'plan': 'zz the plan'}),
            _use('zz_bare', 'ZZBare'),
            _use('zz_other', 'ZZOther', {'zz_key': 'zz_value'}),
            ('2', 'agent_tool', 'zz not json'),
            _use('zz_diff', 'Edit', diff=diff),
        ])

    def shown(use_id):
        return chat_tests._plain(
            ui, chat_tests._find(ui, chat, 'agent_tool', use_id))

    try:
        with ui.feature('Plugins/workflows/Chat/Bubbles/Agent tool/summaries'):
            expected = {
                'zz_bash': ('Bash', 'background', 'zz listing', 'ls zz'),
                'zz_read': ('Read', f'{read_path} [10:30]'),
                'zz_search': ('Searching', 'zz query'),
                'zz_plan': ('Plan', 'zz the plan'),
                'zz_other': ('ZZOther', '"zz_key": "zz_value"'),
            }
            for use_id, parts in expected.items():
                text = shown(use_id)
                assert all(p in text for p in parts), f"{use_id} shows {text!r}"
            assert shown('zz_read').count(cwd) == 0, \
                "The read path isn't relative to the project"
            assert shown('zz_bare') == 'ZZBare'
            assert shown('zz not json') == 'zz not json'

        with ui.feature('Plugins/workflows/Chat/Bubbles/Agent tool/diff'):
            text = shown('zz_diff')
            assert all(p in text for p in (
                'Edit', 'zz_diff_file.py', '+1', '-1', 'zz b', 'zz c')), \
                f"The diff shows {text!r}"

        with ui.feature('Plugins/workflows/Chat/Bubbles/Agent tool/'
                        'open diff file'):
            opened = []

            class Desktop:
                @staticmethod
                def openUrl(url):
                    opened.append(url.toLocalFile())

            container = chat_tests._find(ui, chat, 'agent_tool', 'zz_diff')
            ui.get_widget_coords(container.bubble)  # scrolls it into view
            with chat_tests._patched(PySide6.QtGui, 'QDesktopServices', Desktop):
                ui.click_coords(*ui.run_on_main(
                    lambda: _link_point(container.bubble, 'zz_diff_file.py')))
                ui.wait_until(lambda: opened, message="The file link opened nothing")
            assert opened == [edited], f"Opened {opened}"

        with ui.feature('Plugins/workflows/Chat/Bubbles/Agent tool/approval'):
            for use_id, button, approved in (('zz_bash', 'btn_accept', True),
                                             ('zz_search', 'btn_reject', False)):
                container = chat_tests._find(ui, chat, 'agent_tool', use_id)
                assert not ui.run_on_main(getattr(container, button).isVisible)
                future = chat_tests._await_approval(
                    ui, chat, context_id, use_id, 'Allow zz command?')
                try:
                    ui.wait_until(
                        lambda: 'Allow zz command?' in container.bubble.toPlainText(),
                        message="The approval prompt isn't shown")
                    ui.wait_until(getattr(container, button).isVisible,
                                  message=f"{button} isn't shown")
                    ui.click_widget(getattr(container, button))
                    ui.wait_until(future.done, message=f"{button} didn't answer")
                    assert ui.run_on_main(future.result) is approved
                    ui.wait_until(
                        lambda: not getattr(container, button).isVisible()
                        and 'Allow zz' not in container.bubble.toPlainText(),
                        message=f"The approval stays after {button}")
                finally:
                    chat_tests._end_run(ui, context_id)
    finally:
        chat_tests._drop_chats(main, ui, context_id)
        shutil.rmtree(folder, ignore_errors=True)
