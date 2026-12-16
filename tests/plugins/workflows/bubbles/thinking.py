from gui.tests import _load_mirror

chat_tests = _load_mirror('plugins.workflows.pages.chat')


def _toggles(ui, chat, role, text, label):
    """The message folds ``text`` behind ``label``, and clicking it shows
    and hides it again."""
    container = chat_tests._find(ui, chat, role, text)
    shown = chat_tests._plain(ui, container)
    assert label in shown and text not in shown, f"It shows {shown!r}"
    ui.click_widget(container.bubble)
    ui.wait_until(lambda: text in container.bubble.toPlainText(),
                  message="Clicking didn't show it")
    ui.click_widget(container.bubble)
    ui.wait_until(lambda: label in container.bubble.toPlainText(),
                  message="Clicking again didn't hide it")


def test_thinking(main, ui):
    chat, context_id = chat_tests._show_chat(
        main, ui, chat_tests._workflow(chat_tests.USER, chat_tests.AGENT),
        [('1', 'user', 'zz think'), ('2', 'thinking', 'zz deep thought')])
    try:
        with ui.feature('Plugins/workflows/Chat/Bubbles/Thinking'):
            _toggles(ui, chat, 'thinking', 'zz deep thought', 'Show thinking')
    finally:
        chat_tests._drop_chats(main, ui, context_id)
