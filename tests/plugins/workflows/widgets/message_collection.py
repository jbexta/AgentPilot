import json
import os
import time
from urllib.parse import quote

import pyautogui
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox

from gui.tests import _load_mirror
from utils import sql

chat_tests = _load_mirror('plugins.workflows.pages.chat')
USER, AGENT = chat_tests.USER, chat_tests.AGENT
_member, _workflow = chat_tests._member, chat_tests._workflow
_find, _plain = chat_tests._find, chat_tests._plain


def _shown(ui, chat, role, text):
    """Whether the message holding ``text`` has a bubble on show."""
    return ui.run_on_main(lambda: any(
        c.message.role == role and text in c.message.content
        and not c.isHidden() for c in chat.message_collection.chat_bubbles))


def test_paging_and_scrolling(main, ui):
    messages = []
    for i in range(35):
        messages += [('1', 'user', f'zz question {i}'),
                     ('2', 'assistant', f'zz answer {i}')]
    chat, context_id = chat_tests._show_chat(
        main, ui, _workflow(USER, AGENT), messages)
    collection = chat.message_collection
    scroll_bar = collection.scroll_area.verticalScrollBar()
    try:
        chat_tests._set_editor(ui, chat, False)
        with ui.feature('Plugins/workflows/Chat/Messages/paging'):
            assert ui.run_on_main(lambda: (
                len(collection.chat_bubbles), collection.loaded_from,
            )) == (30, 40), "The chat didn't load just its latest 30 messages"
            assert ui.run_on_main(
                lambda: collection.chat_bubbles[-1].message.content
            ) == 'zz answer 34'

        with ui.feature('Plugins/workflows/Chat/Messages/auto scroll'):
            ui.wait_until(lambda: scroll_bar.value() == scroll_bar.maximum() > 0,
                          message="The chat didn't open at the bottom")
            chat_tests._send(ui, chat, 'zz scroll more')
            ui.wait_until(
                lambda: chat.workflow.message_history.messages[-1].role
                == 'assistant' and len(chat.workflow.message_history.messages) == 72,
                timeout=30, message="The message got no response")
            chat_tests._wait_idle(ui, chat, context_id)
            ui.wait_until(lambda: scroll_bar.value() == scroll_bar.maximum(),
                          message="New messages didn't keep it at the bottom")

        with ui.feature('Plugins/workflows/Chat/Messages/load older'):
            ui.hover_widget(collection.scroll_area.viewport())
            for _ in range(60):
                if ui.run_on_main(lambda: collection.loaded_from) == 0:
                    break
                pyautogui.scroll(15)
                time.sleep(0.1)
            ui.wait_until(lambda: collection.loaded_from == 0,
                          message="Scrolling up didn't load the older messages")
            assert ui.run_on_main(lambda: len(collection.chat_bubbles)) == 72
            assert ui.run_on_main(
                lambda: collection.chat_bubbles[0].message.content
            ) == 'zz question 0'
            assert ui.run_on_main(scroll_bar.value) < ui.run_on_main(
                scroll_bar.maximum), "Loading older messages jumped to the end"
    finally:
        chat_tests._set_editor(ui, chat, True)
        chat_tests._drop_chats(main, ui, context_id)


def test_step_groups(main, ui):
    cwd = ui.run_on_main(
        lambda: chat_tests._chat(main).workflow.params.get('cwd'))
    diff = {'path': os.path.join(cwd, 'zz_group_file.py'),
            'old_text': 'zz a\nzz b', 'new_text': 'zz a\nzz c'}
    messages = [
        ('1', 'user', 'zz do it'),
        ('2', 'agent_tool', json.dumps(
            {'id': 'zz_edit', 'name': 'Edit', 'input': {}, 'diff': diff})),
        ('2', 'thinking', 'zz pondering'),
        ('2', 'agent_tool_result', 'zz edited'),
        ('2', 'assistant', 'zz done'),
        ('1', 'user', 'zz again'),
        ('2', 'thinking', 'zz single thought'),
        ('2', 'assistant', 'zz done again'),
    ]
    chat, context_id = chat_tests._show_chat(
        main, ui, _workflow(USER, AGENT), messages)
    groups = chat.message_collection.groups
    try:
        with ui.feature('Plugins/workflows/Chat/Messages/step groups'):
            group = ui.wait_until(lambda: len(groups) == 1 and groups[0],
                                  message=f"There are {len(groups)} groups")
            label = ui.run_on_main(lambda: next(
                w.text() for w in group.findChildren(QLabel) if 'steps' in w.text()))
            assert '3 steps' in label and '+1' in label and '-1' in label, \
                f"The group's header is {label!r}"
            assert ui.run_on_main(lambda: [
                c.message.role for c in group.containers]) == [
                'agent_tool', 'thinking', 'agent_tool_result']
            assert not ui.run_on_main(group.body.isVisible), "The group is expanded"
            ui.click_widget(group.toggle_button)
            ui.wait_until(group.body.isVisible, message="The group didn't expand")
            ui.click_widget(group.toggle_button)
            ui.wait_until(lambda: not group.body.isVisible(),
                          message="The group didn't collapse")

        with ui.feature('Plugins/workflows/Chat/Messages/single steps'):
            single = _find(ui, chat, 'thinking', 'zz single thought')
            assert ui.run_on_main(lambda: single.group) is None, \
                "A single thinking message was grouped"
    finally:
        chat_tests._drop_chats(main, ui, context_id)


def test_group_chat(main, ui):
    config = _workflow(USER, _member('2', 'agent', name='ZZ Alpha'),
                       _member('3', 'agent', name='ZZ Beta'))
    messages = [('1', 'user', 'zz hello all'),
                ('2', 'assistant', 'zz alpha reply',
                 {'member_id': '2', 'zz': 'alpha log'})]
    chat, context_id = chat_tests._show_chat(main, ui, config, messages)
    bar = chat.message_collection.waiting_for_bar
    duo_id = None
    try:
        with ui.feature('Plugins/workflows/Chat/Messages/avatars and names'):
            alpha = _find(ui, chat, 'assistant', 'zz alpha reply')
            assert ui.run_on_main(lambda: (
                alpha.member_name_label.text(),
                alpha.profile_pic_label is not None,
            )) == ('ZZ Alpha', True), "The message has no name or avatar"
            ui.click_widget(alpha.profile_pic_label)
            window = ui.wait_until(lambda: alpha.log_windows and alpha.log_windows[-1],
                                   message="The avatar didn't open the log")
            log = ui.run_on_main(window.centralWidget().toPlainText)
            assert '"zz": "alpha log"' in log, f"The log window shows {log!r}"
            ui.run_on_main(window.close)

        with ui.feature('Plugins/workflows/Chat/Messages/waiting bar'):
            ui.wait_until(bar.isVisible, message="The waiting bar is hidden")
            assert ui.run_on_main(bar.member_name_label.text) == 'Waiting for ZZ Beta'
            ui.click_widget(bar.play_button)
            ui.wait_until(
                lambda: sql.get_scalar(
                    "SELECT msg FROM contexts_messages WHERE context_id = ? "
                    "AND member_id = '3'", (context_id,)),
                timeout=30, message="The play button didn't resume with Beta")
            chat_tests._wait_idle(ui, chat, context_id)
            ui.wait_until(lambda: bar.member_name_label.text() == 'Waiting for you',
                          message="The waiting bar didn't move on to you")

        with ui.feature('Plugins/workflows/Chat/Messages/two-member chats'):
            chat, duo_id = chat_tests._show_chat(
                main, ui, _workflow(USER, AGENT),
                [('1', 'user', 'zz duo'), ('2', 'assistant', 'zz duo reply')])
            reply = _find(ui, chat, 'assistant', 'zz duo reply')
            assert ui.run_on_main(lambda: (
                reply.member_name_label, reply.profile_pic_label,
            )) == (None, None), "A two-member chat shows names or avatars"
    finally:
        chat_tests._drop_chats(main, ui, context_id, duo_id)


def test_hidden_bubbles(main, ui):
    nested = _member('4', 'workflow', name='ZZ Nested', inputs=[],
                     members=[_member('1', 'agent', name='ZZ Inner')])
    config = _workflow(
        USER, _member('2', 'agent', name='ZZ Hidden', **{'group.hide_bubbles': True}),
        _member('3', 'agent', name='ZZ Shown'), nested)
    messages = [
        ('1', 'user', 'zz hi'),
        ('2', 'assistant', 'zz hidden reply'),
        ('3', 'assistant', 'zz shown reply'),
        ('3', 'hidden', 'zz never shown'),
        ('4.1', 'assistant', 'zz inner reply'),
        ('4', 'assistant', 'zz nested copy'),
    ]
    chat, context_id = chat_tests._show_chat(main, ui, config, messages)

    def reopen(**options):
        sql.execute("UPDATE contexts SET config = ? WHERE id = ?",
                    (json.dumps({**config, 'options': options}), context_id))
        ui.run_on_main(lambda: chat.goto_context(context_id))

    try:
        with ui.feature('Plugins/workflows/Chat/Messages/hidden bubbles'):
            assert _shown(ui, chat, 'assistant', 'zz shown reply')
            for visible in (False, True):
                if visible:
                    reopen(show_hidden_bubbles=True)
                assert _shown(ui, chat, 'assistant', 'zz hidden reply') == visible
                ui.run_on_main(lambda: chat.new_sentence('assistant', '2', 'zz hidden stream'))
                assert ui.run_on_main(lambda: any(
                    c.message.content == 'zz hidden stream'
                    for c in chat.message_collection.chat_bubbles)) == visible
                assert _shown(ui, chat, 'assistant', 'zz hidden stream') == visible
                assert not ui.run_on_main(lambda: any(
                    c.message.role == 'hidden' for c in chat.message_collection.chat_bubbles))

        with ui.feature('Plugins/workflows/Chat/Messages/nested bubbles'):
            reopen()
            assert _shown(ui, chat, 'assistant', 'zz nested copy')
            assert not _shown(ui, chat, 'assistant', 'zz inner reply'), \
                "A nested member's message is shown"
            reopen(show_nested_bubbles=True)
            assert _shown(ui, chat, 'assistant', 'zz inner reply'), \
                "'show nested bubbles' didn't show the nested member's message"
            assert not _shown(ui, chat, 'assistant', 'zz nested copy'), \
                "'show nested bubbles' still shows the workflow's copy"
    finally:
        chat_tests._drop_chats(main, ui, context_id)


def test_collapse_and_markdown(main, ui):
    long_text = '\n\n'.join(f'zz paragraph {i}' for i in range(150))
    messages = [('1', 'user', 'zz long please'),
                ('2', 'assistant', long_text),
                ('1', 'user', 'zz now short'),
                ('2', 'assistant', '**zz bold** text')]
    chat, context_id = chat_tests._show_chat(
        main, ui, _workflow(USER, AGENT), messages)
    try:
        chat_tests._set_editor(ui, chat, False)
        long_message = _find(ui, chat, 'assistant', 'zz paragraph 149')
        bubble = long_message.bubble

        with ui.feature('Plugins/workflows/Chat/Messages/collapse large bubbles'):
            ui.wait_until(lambda: bubble.collapsed,
                          message="The large message isn't collapsed")
            assert ui.run_on_main(lambda: (
                long_message.collapse_button.isVisible(),
                long_message.fade_overlay.isVisible(),
            )) == (True, True), "The collapse button or fade isn't shown"
            last = _find(ui, chat, 'assistant', 'zz bold')
            assert not ui.run_on_main(lambda: last.bubble.collapsed)
            ui.click_widget(long_message.collapse_button)
            ui.wait_until(lambda: not bubble.collapsed,
                          message="The collapse button didn't expand it")
            ui.click_widget(long_message.collapse_button)
            ui.wait_until(lambda: bubble.collapsed,
                          message="The collapse button didn't collapse it")

        with ui.feature('Plugins/workflows/Chat/Messages/expand by clicking'):
            ui.click_widget(bubble)
            ui.wait_until(lambda: not bubble.collapsed,
                          message="Clicking the collapsed message didn't expand it")

        with ui.feature('Plugins/workflows/Chat/Messages/hover buttons'):
            last = _find(ui, chat, 'assistant', 'zz bold')
            ui.hover_widget(chat.input_widget)
            assert not ui.run_on_main(last.markdown_button.isVisible), \
                "A message's buttons show without hovering it"
            ui.hover_widget(last)
            ui.wait_until(last.markdown_button.isVisible,
                          message="Hovering didn't show the buttons")
            ui.hover_widget(chat.input_widget)
            ui.wait_until(lambda: not last.markdown_button.isVisible(),
                          message="Leaving didn't hide the buttons")

        with ui.feature('Plugins/workflows/Chat/Messages/markdown toggle'):
            assert _plain(ui, last) == 'zz bold text'
            chat_tests._hover_button(ui, chat, last, 'markdown_button')
            ui.wait_until(lambda: last.bubble.toPlainText() == '**zz bold** text',
                          message="The code button didn't show the raw text")
            ui.click_widget(last.markdown_button)
            ui.wait_until(lambda: last.bubble.toPlainText() == 'zz bold text',
                          message="The code button didn't render it again")
    finally:
        chat_tests._set_editor(ui, chat, True)
        chat_tests._drop_chats(main, ui, context_id)


def test_context_menu(main, ui):
    messages = [
        ('1', 'user', 'zz menu question'),
        ('2', 'assistant', 'zz menu answer',
         {'member_id': '2', 'zz': 'menu log'}),
        ('1', 'user', 'zz delete me'),
        ('2', 'assistant', 'zz last'),
    ]
    chat, context_id = chat_tests._show_chat(
        main, ui, _workflow(USER, AGENT), messages)
    answer = _find(ui, chat, 'assistant', 'zz menu answer')
    clipboard = ui.run_on_main(lambda: QApplication.clipboard().text())

    def has(text):
        return ('assistant', text) in chat_tests._messages(context_id) \
            or ('user', text) in chat_tests._messages(context_id)

    try:
        with ui.feature('Plugins/workflows/Chat/Context menu/copy'):
            chat_tests._right_click(ui, answer.bubble)
            chat_tests._choose(ui, 'Select All')
            chat_tests._right_click(ui, answer.bubble)
            chat_tests._choose(ui, 'Copy')
            ui.wait_until(
                lambda: QApplication.clipboard().text() == 'zz menu answer',
                message="Copy didn't copy the message")

        with ui.feature('Plugins/workflows/Chat/Context menu/search the web'):
            opened = []

            class Desktop:
                @staticmethod
                def openUrl(url):
                    opened.append(url.toString())

            with chat_tests._patched(chat_tests._module_of(answer),
                                     'QDesktopServices', Desktop):
                ui.click_widget(chat.input_widget.message_text)
                chat_tests._right_click(ui, answer.bubble)
                chat_tests._choose(ui, 'Search the web')
                ui.wait_until(lambda: opened, message="Nothing was searched")
            assert opened == [
                'https://www.google.com/search?q=' + quote('zz menu answer')
            ], f"Searched {opened}"

        with ui.feature('Plugins/workflows/Chat/Context menu/view log'):
            chat_tests._right_click(ui, answer.bubble)
            chat_tests._choose(ui, 'View log')
            window = ui.wait_until(lambda: answer.log_windows and answer.log_windows[-1],
                                   message="View log didn't open a window")
            assert ui.run_on_main(window.windowTitle) == 'Message Input'
            assert '"zz": "menu log"' in ui.run_on_main(
                window.centralWidget().toPlainText)
            ui.run_on_main(window.close)

        with ui.feature('Plugins/workflows/Chat/Context menu/goto member'):
            chat_tests._set_editor(ui, chat, True)
            chat_tests._right_click(ui, answer.bubble)
            chat_tests._choose(ui, 'Goto member')
            ui.wait_until(
                lambda: chat.workflow_settings.members_in_view['2'].isSelected(),
                message="Goto member didn't select the agent")

        with ui.feature('Plugins/workflows/Chat/Context menu/no log'):
            question = _find(ui, chat, 'user', 'zz menu question')
            chat_tests._right_click(ui, question.bubble)
            labels = chat_tests._menu_labels(ui)
            ui.press('esc')
            assert 'Delete message' in labels, f"The menu has {labels}"
            assert 'View log' not in labels and 'Goto member' not in labels, \
                f"A message without a log offers {labels}"

        with ui.feature('Plugins/workflows/Chat/Context menu/delete cancelled'):
            doomed = _find(ui, chat, 'user', 'zz delete me')
            chat_tests._right_click(ui, doomed.bubble)
            chat_tests._choose(ui, 'Delete message')
            ui.confirm(QMessageBox.No)
            assert has('zz delete me'), "Answering No deleted the message"

        with ui.feature('Plugins/workflows/Chat/Context menu/delete message'):
            chat_tests._right_click(ui, doomed.bubble)
            chat_tests._choose(ui, 'Delete message')
            ui.confirm(QMessageBox.Yes)
            ui.wait_until(lambda: not has('zz delete me'),
                          message="Delete didn't delete the message")
            ui.wait_until(lambda: not any(
                c.message.content == 'zz delete me'
                for c in chat.message_collection.chat_bubbles),
                message="The deleted message is still shown")
            assert has('zz last'), "Delete removed other messages"
    finally:
        ui.run_on_main(lambda: QApplication.clipboard().setText(clipboard))
        chat_tests._drop_chats(main, ui, context_id)
