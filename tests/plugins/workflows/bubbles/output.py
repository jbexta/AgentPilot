from gui.tests import _load_mirror

chat_tests = _load_mirror('plugins.workflows.pages.chat')


def test_other_roles(main, ui):
    texts = {'output': 'zz output text', 'instruction': 'zz instruction text',
             'system': 'zz system text'}
    chat, context_id = chat_tests._show_chat(
        main, ui, chat_tests._workflow(chat_tests.USER, chat_tests.AGENT),
        [('1', 'user', 'zz roles'),
         *(('2', role, text) for role, text in texts.items())])
    try:
        with ui.feature('Plugins/workflows/Chat/Bubbles/Other roles'):
            for role, text in texts.items():
                container = chat_tests._find(ui, chat, role, text)
                assert ui.run_on_main(lambda: (
                    container.isVisible(), container.bubble.toPlainText(),
                )) == (True, text), f"The {role} message isn't shown"
    finally:
        chat_tests._drop_chats(main, ui, context_id)
