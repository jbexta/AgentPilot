from gui.tests import _load_mirror

chat_tests = _load_mirror('plugins.workflows.pages.chat')
thinking_tests = _load_mirror('plugins.workflows.bubbles.thinking')


def test_agent_tool_result(main, ui):
    chat, context_id = chat_tests._show_chat(
        main, ui, chat_tests._workflow(chat_tests.USER, chat_tests.AGENT),
        [('1', 'user', 'zz use a tool'),
         ('2', 'agent_tool_result', 'zz tool said')])
    try:
        with ui.feature('Plugins/workflows/Chat/Bubbles/Agent tool result'):
            thinking_tests._toggles(ui, chat, 'agent_tool_result',
                                    'zz tool said', 'Show result')
    finally:
        chat_tests._drop_chats(main, ui, context_id)
