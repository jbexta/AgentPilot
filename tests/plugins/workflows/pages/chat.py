"""Tests of the chat page, and the helpers the other chat tests share,
loaded with ``gui.tests._load_mirror('plugins.workflows.pages.chat')``."""
import asyncio
import json
import sys
import time
from contextlib import contextmanager

import pyautogui
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox

from gui import system
from plugins.workflows.utils.workflows import clear_context_messages
from utils import sql

AUTO_TITLE = 'Dummy test response.'


def _member(member_id, member_type, **config):
    return {'id': member_id, 'linked_id': None,
            'loc_x': 40 + 120 * int(member_id), 'loc_y': 64,
            'config': {'_TYPE': member_type, **config}}


USER = _member('1', 'user', name='You')
AGENT = _member('2', 'agent', name='Agent')


def _workflow(*members, **config):
    return {'_TYPE': 'workflow', 'name': 'ZZ chat', 'members': list(members),
            'inputs': [], 'options': {}, 'params': [], **config}


def _chat(main):
    return main.main_pages.pages['chat']


def _open_chat(main, ui):
    chat = _chat(main)
    if not ui.run_on_main(chat.isVisible):
        ui.click_widget(main.main_pages.settings_sidebar.page_buttons['chat'])
        ui.wait_until(chat.isVisible, message="The chat page didn't open")
    return chat


def _fresh_chat(main, ui, config=None):
    """Open a new, unsaved chat with ``config``, a user and an agent by
    default."""
    chat = _open_chat(main, ui)
    ui.run_on_main(lambda: chat.new_context(
        config=config or _workflow(USER, AGENT)))
    return chat


def _add_chat(config, messages=(), name=''):
    """Save a chat with ``messages`` of ``(member_id, role, content[, log])``
    and return its id. Each user message starts a new turn."""
    context_id = sql.execute(
        "INSERT INTO contexts (kind, config, name) VALUES ('CHAT', ?, ?)",
        (json.dumps(config), name))
    alt_turn = 1
    for member_id, role, content, *log in messages:
        if role == 'user':
            alt_turn = 1 - alt_turn
        sql.execute(
            "INSERT INTO contexts_messages "
            "(context_id, member_id, role, msg, alt_turn, log) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (context_id, member_id, role, content, alt_turn,
             json.dumps(log[0]) if log else ''))
    return context_id


def _show_chat(main, ui, config, messages=(), name=''):
    """Save a chat (see ``_add_chat``), open it and return the chat page
    and its id."""
    context_id = _add_chat(config, messages, name)
    chat = _open_chat(main, ui)
    ui.run_on_main(lambda: chat.goto_context(context_id))
    return chat, context_id


def _drop_chats(main, ui, *context_ids):
    """Delete the chats and their branches, leaving a new chat open if
    one of them is shown."""
    chat = _chat(main)
    if ui.run_on_main(lambda: chat.workflow.context_id) in context_ids:
        ui.run_on_main(lambda: chat.new_context(config=_workflow(USER, AGENT)))
    for context_id in context_ids:
        if context_id is None:
            continue
        clear_context_messages(context_id)
        sql.execute("DELETE FROM contexts WHERE id = ?", (context_id,))


def _messages(context_id):
    return sql.get_results(
        "SELECT role, msg FROM contexts_messages "
        "WHERE context_id = ? ORDER BY id", (context_id,))


def _branches(context_id):
    return sql.get_results(
        "SELECT id FROM contexts WHERE parent_id = ? ORDER BY id",
        (context_id,), return_type='list')


def _wait_idle(ui, chat, context_id, timeout=30):
    ui.wait_until(
        lambda: not system.manager.runs.is_running(context_id)
        and not chat.workflow.responding,
        timeout=timeout, message="The chat is still running")


def _send(ui, chat, text):
    """Type ``text`` in the input and press Enter."""
    ui.click_widget(chat.input_widget.message_text)
    ui.type_text(text)
    ui.press('enter')


def _clear_input(ui, chat):
    ui.click_widget(chat.input_widget.message_text)
    ui.hotkey('ctrl', 'a')
    ui.press('backspace')
    ui.wait_until(lambda: chat.input_widget.message_text.toPlainText() == '',
                  message="The input didn't clear")


def _set_editor(ui, chat, visible):
    """Show or hide the workflow editor with the cog in its header."""
    splitter = chat.workflow_settings.splitter
    if ui.run_on_main(splitter.isVisible) != visible:
        ui.click_widget(chat.workflow_settings.header_widget.btn_collapse)
    ui.wait_until(lambda: splitter.isVisible() == visible,
                  message=f"The cog didn't {'show' if visible else 'hide'} "
                          f"the editor")


def _find(ui, chat, role, text=''):
    """Wait for the message container of ``role`` whose content holds
    ``text``, and return it."""
    def find():
        return next((
            c for c in chat.message_collection.chat_bubbles
            if c.message.role == role and text in c.message.content), None)
    return ui.wait_until(find, message=f"No {role} message with {text!r}")


def _plain(ui, container):
    return ui.run_on_main(container.bubble.toPlainText)


def _hover_button(ui, chat, container, name):
    """Hover the message and click its button ``name``."""
    ui.hover_widget(chat.input_widget)
    ui.hover_widget(container)
    button = ui.wait_until(
        lambda: getattr(container, name).isVisible() and getattr(container, name),
        message=f"{name} didn't show on hover")
    ui.click_widget(button)


def _right_click(ui, widget):
    x, y = ui.get_widget_coords(widget)
    ui.move_mouse(x, y)
    pyautogui.rightClick(x, y)


def _menu_labels(ui):
    """The labels of the open popup menu, without accelerators."""
    def labels():
        menu = QApplication.activePopupWidget()
        if not isinstance(menu, QMenu):
            return None
        return [a.text().split('\t')[0].replace('&', '')
                for a in menu.actions() if a.isVisible() and a.text()]
    return ui.wait_until(labels, message="No context menu opened")


def _choose(ui, label):
    """Click the action ``label`` of the open popup menu."""
    def coords():
        menu = QApplication.activePopupWidget()
        if not isinstance(menu, QMenu):
            return None
        action = next((
            a for a in menu.actions()
            if a.text().split('\t')[0].replace('&', '') == label), None)
        if action is None or not action.isEnabled():
            return None
        point = menu.mapToGlobal(menu.actionGeometry(action).center())
        return point.x(), point.y()
    ui.click_coords(*ui.wait_until(
        coords, message=f"No enabled {label!r} in the context menu"))


def _notified(main, text):
    return any(text in n.label.text()
               for n in main.notification_manager.notifications)


@contextmanager
def _patched(obj, name, value):
    """Set ``obj.name`` to ``value`` until the block ends."""
    own = name in vars(obj)
    old = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield value
    finally:
        if own:
            setattr(obj, name, old)
        else:
            delattr(obj, name)


def _module_of(obj):
    return sys.modules[type(obj).__module__]


def _await_approval(ui, chat, context_id, call_id, label):
    """Make the chat look like its run awaits approval of the tool call
    ``call_id``, as a real tool call would, and return the Future the
    answer resolves."""
    from plugins.workflows.managers.runs import WorkflowRun

    def start():
        runs = system.manager.runs
        run = runs.runs.setdefault(
            context_id, WorkflowRun(chat.workflow, notify=False))
        future = asyncio.get_event_loop().create_future()
        run.pending_confirms[call_id] = (future, label)
        runs.signals.changed.emit()
        return future
    return ui.run_on_main(start)


def _end_run(ui, context_id):
    def end():
        system.manager.runs.runs.pop(context_id, None)
        system.manager.runs.signals.changed.emit()
    ui.run_on_main(end)


def _title(ui, chat):
    return ui.run_on_main(
        chat.workflow_settings.header_widget.context_bar.title_label.text)


def _chat_name(context_id):
    return sql.get_scalar("SELECT name FROM contexts WHERE id = ?",
                          (context_id,))


def test_send_message(main, ui):
    chat = main.main_pages.pages['chat']
    with ui.feature('Plugins/workflows/Chat/send a message'):
        ui.click_widget(main.main_pages.settings_sidebar.page_buttons['chat'])
        ui.click_widget(chat.input_widget.message_text)
        ui.type_text('Hello')
        ui.click_widget(chat.input_widget.send_button)
        context_id = ui.wait_until(lambda: chat.workflow.context_id)

        def messages():
            return sql.get_results(
                "SELECT role, msg FROM contexts_messages "
                "WHERE context_id = ? ORDER BY id", (context_id,))
        ui.wait_until(lambda: len(messages()) >= 2, timeout=30,
                      message="The message got no response")
        ui.wait_until(
            lambda: not system.manager.runs.is_running(context_id), timeout=30,
            message="The chat is still running")
        assert messages()[:2] == [
            ('user', 'Hello'), ('assistant', 'Dummy test response.'),
        ], f"Chat has {messages()}"


def test_chat_page(main, ui):
    with ui.feature('Plugins/workflows/Chat'):
        chat = _fresh_chat(main, ui)
        _set_editor(ui, chat, True)
        assert ui.run_on_main(lambda: (
            chat.workflow_settings.isVisible(),
            chat.input_widget.message_text.isVisible(),
            chat.input_widget.send_button.isVisible(),
        )) == (True, True, True), "The editor or the input isn't shown"
        members = ui.run_on_main(lambda: sorted(
            m.member_type for m in chat.workflow_settings.members_in_view.values()))
        assert members == ['agent', 'user'], f"The chat's members are {members}"

    context_id = None
    try:
        with ui.feature('Plugins/workflows/Chat/Switching pages'):
            chat, context_id = _show_chat(
                main, ui, _workflow(USER, AGENT),
                [('1', 'user', 'zz stay'), ('2', 'assistant', 'zz stayed')])
            pages = main.main_pages
            ui.click_widget(pages.settings_sidebar.page_buttons['settings'])
            ui.wait_until(lambda: not chat.isVisible(),
                          message="The settings page didn't open")
            ui.click_widget(pages.settings_sidebar.page_buttons['chat'])
            ui.wait_until(chat.isVisible, message="The chat page didn't open")
            assert ui.run_on_main(lambda: chat.workflow.context_id) == context_id, \
                "Coming back to the chat page opened another chat"
            _find(ui, chat, 'assistant', 'zz stayed')
    finally:
        _drop_chats(main, ui, context_id)


def test_new_chat(main, ui):
    chat_button = main.main_pages.settings_sidebar.page_buttons['chat']
    context_id = None
    try:
        with ui.feature('Plugins/workflows/Chat/New chat/copies the workflow'):
            config = _workflow(USER, _member('2', 'agent', name='ZZ Copied'))
            chat, context_id = _show_chat(
                main, ui, config,
                [('1', 'user', 'zz old'), ('2', 'assistant', 'zz old answer')])
            contexts = sql.get_scalar("SELECT COUNT(*) FROM contexts")
            ui.click_widget(chat_button)
            ui.wait_until(
                lambda: chat.workflow.context_id is None
                and not chat.workflow.message_history.messages,
                message="The Chat button didn't open a new chat")
            names = ui.run_on_main(lambda: sorted(
                m.config.get('name') for m in chat.workflow.members.values()))
            assert names == ['You', 'ZZ Copied'], f"The new chat has {names}"
            prev = chat.workflow_settings.header_widget.context_bar.btn_prev_context
            assert ui.run_on_main(prev.isEnabled), "The previous arrow is disabled"

        with ui.feature('Plugins/workflows/Chat/New chat/'
                        'not saved until the first message'):
            assert sql.get_scalar("SELECT COUNT(*) FROM contexts") == contexts, \
                "The new chat was saved before any message"

        with ui.feature('Plugins/workflows/Chat/New chat/empty chat is kept'):
            workflow = ui.run_on_main(lambda: chat.workflow)
            ui.click_widget(chat_button)
            time.sleep(0.5)
            assert ui.run_on_main(lambda: chat.workflow) is workflow, \
                "The Chat button replaced an empty chat"
            assert sql.get_scalar("SELECT COUNT(*) FROM contexts") == contexts
    finally:
        _drop_chats(main, ui, context_id)


def test_title(main, ui):
    context_bar = _chat(main).workflow_settings.header_widget.context_bar
    created = []
    try:
        with ui.feature('Plugins/workflows/Chat/Title/rename'):
            chat, context_id = _show_chat(
                main, ui, _workflow(USER, AGENT),
                [('1', 'user', 'zz name me')], name='ZZ old title')
            created.append(context_id)
            assert _title(ui, chat) == 'ZZ old title'
            ui.click_widget(context_bar.title_label)
            ui.hotkey('ctrl', 'a')
            ui.type_text('ZZ renamed')
            ui.wait_until(lambda: _chat_name(context_id) == 'ZZ renamed',
                          message="The new title wasn't saved")

        with ui.feature('Plugins/workflows/Chat/Title/auto title'):
            chat = _fresh_chat(main, ui)
            _send(ui, chat, 'zz title me')
            context_id = ui.wait_until(lambda: chat.workflow.context_id)
            created.append(context_id)
            ui.wait_until(lambda: _chat_name(context_id) == AUTO_TITLE,
                          timeout=20, message="The chat wasn't auto titled")
            ui.wait_until(lambda: _title(ui, chat) == AUTO_TITLE,
                          message="The header doesn't show the auto title")
            _wait_idle(ui, chat, context_id)

        with ui.feature('Plugins/workflows/Chat/Title/typed title kept'):
            chat = _fresh_chat(main, ui)
            ui.click_widget(context_bar.title_label)
            ui.type_text('ZZ typed title')
            _send(ui, chat, 'zz keep my title')
            context_id = ui.wait_until(lambda: chat.workflow.context_id)
            created.append(context_id)
            _wait_idle(ui, chat, context_id)
            time.sleep(1)
            assert _chat_name(context_id) == 'ZZ typed title', \
                f"The typed title became {_chat_name(context_id)!r}"

        with ui.feature('Plugins/workflows/Chat/Title/auto title off'):
            config = system.manager.config
            key = 'system.auto_title_model'
            model = config.get(key)
            ui.run_on_main(lambda: config.__setitem__(key, ''))
            try:
                chat = _fresh_chat(main, ui)
                _send(ui, chat, 'zz no title')
                context_id = ui.wait_until(lambda: chat.workflow.context_id)
                created.append(context_id)
                _wait_idle(ui, chat, context_id)
                time.sleep(1)
                assert _chat_name(context_id) == '', \
                    f"The chat was titled {_chat_name(context_id)!r}"
            finally:
                ui.run_on_main(lambda: config.__setitem__(key, model))
    finally:
        _drop_chats(main, ui, *created)


def test_browse_chats(main, ui):
    header = _chat(main).workflow_settings.header_widget
    context_bar = header.context_bar
    first = second = None
    try:
        first = _add_chat(_workflow(USER, AGENT), [('1', 'user', 'zz first')])
        chat, second = _show_chat(main, ui, _workflow(USER, AGENT),
                                  [('1', 'user', 'zz second')])

        def click(button):
            ui.hover_widget(header)
            ui.click_widget(button)

        with ui.feature('Plugins/workflows/Chat/Browse chats/previous'):
            click(context_bar.btn_prev_context)
            ui.wait_until(lambda: chat.workflow.context_id == first,
                          message="The left arrow didn't open the previous chat")
            _find(ui, chat, 'user', 'zz first')

        with ui.feature('Plugins/workflows/Chat/Browse chats/next'):
            click(context_bar.btn_next_context)
            ui.wait_until(lambda: chat.workflow.context_id == second,
                          message="The right arrow didn't open the next chat")
            _find(ui, chat, 'user', 'zz second')

        with ui.feature('Plugins/workflows/Chat/Browse chats/last chat'):
            click(context_bar.btn_next_context)
            ui.wait_until(lambda: not context_bar.btn_next_context.isEnabled(),
                          message="The right arrow isn't disabled on the last chat")
            assert ui.run_on_main(lambda: chat.workflow.context_id) == second
    finally:
        _drop_chats(main, ui, first, second)


def test_context_info(main, ui):
    context_id = None
    try:
        with ui.feature('Plugins/workflows/Chat/Context info'):
            chat, context_id = _show_chat(main, ui, _workflow(USER, AGENT),
                                          [('1', 'user', 'zz info')])
            header = chat.workflow_settings.header_widget
            ui.hover_widget(header)
            ui.click_widget(header.context_bar.btn_info)
            box = ui.wait_for_modal(QMessageBox)
            text = ui.run_on_main(box.text)
            assert f'Context ID: {context_id}\nLeaf ID: {context_id}' in text, \
                f"The info box says {text!r}"
            ui.confirm(QMessageBox.Ok)
    finally:
        _drop_chats(main, ui, context_id)
