from gui.tests import _load_mirror

chat_tests = _load_mirror('plugins.workflows.pages.chat')
_find, _plain = chat_tests._find, chat_tests._plain


def test_edit_and_resend(main, ui):
    chat, context_id = chat_tests._show_chat(
        main, ui, chat_tests._workflow(chat_tests.USER, chat_tests.AGENT),
        [('1', 'user', 'zz first'), ('2', 'assistant', 'zz first answer')])
    branches = chat_tests._branches
    try:
        with ui.feature('Plugins/workflows/Chat/Edit and resend/edit'):
            first = _find(ui, chat, 'user', 'zz first')
            ui.click_widget(first.bubble)
            ui.wait_until(lambda: first.bubble.is_edit_mode,
                          message="Clicking your message didn't edit it")
            ui.press('end')
            ui.type_text(' edited')
            assert _plain(ui, first) == 'zz first edited'

        with ui.feature('Plugins/workflows/Chat/Edit and resend/resend'):
            chat_tests._hover_button(ui, chat, first, 'btn_resend')
            branch_id = ui.wait_until(lambda: branches(context_id) and branches(context_id)[0],
                                      message="Resending didn't start a branch")
            ui.wait_until(lambda: chat_tests._messages(branch_id) == [
                ('user', 'zz first edited'), ('assistant', 'Dummy test response.')],
                timeout=30, message=f"The branch has {chat_tests._messages(branch_id)}")
            chat_tests._wait_idle(ui, chat, context_id)
            assert chat_tests._messages(context_id) == [
                ('user', 'zz first'), ('assistant', 'zz first answer')], \
                "Resending changed the old branch"

        with ui.feature('Plugins/workflows/Chat/Edit and resend/branches'):
            def first_bubble():
                return chat.message_collection.chat_bubbles[0].bubble

            def texts():
                return [c.message.content for c in chat.message_collection.chat_bubbles]

            bubble = ui.run_on_main(first_bubble)
            ui.hover_widget(chat.input_widget)
            ui.hover_widget(bubble)
            ui.wait_until(lambda: bubble.branch_buttons.btn_back.isVisible(),
                          message="Hovering didn't show the back arrow")
            assert not ui.run_on_main(bubble.branch_buttons.btn_next.isVisible), \
                "The newest branch shows a next arrow"
            ui.click_widget(bubble.branch_buttons.btn_back)
            ui.wait_until(lambda: texts() == ['zz first', 'zz first answer'],
                          message=f"Back didn't show the old branch: {texts()}")

            bubble = ui.run_on_main(first_bubble)
            ui.hover_widget(chat.input_widget)
            ui.hover_widget(bubble)
            ui.wait_until(lambda: bubble.branch_buttons.btn_next.isVisible(),
                          message="Hovering didn't show the next arrow")
            ui.click_widget(bubble.branch_buttons.btn_next)
            ui.wait_until(
                lambda: texts() == ['zz first edited', 'Dummy test response.'],
                message=f"Next didn't show the new branch: {texts()}")

        with ui.feature('Plugins/workflows/Chat/Edit and resend/'
                        'delete refused with branches'):
            first = _find(ui, chat, 'user', 'zz first edited')
            chat_tests._right_click(ui, first.bubble)
            chat_tests._choose(ui, 'Delete message')
            ui.wait_until(lambda: chat_tests._notified(main, 'has branches'),
                          message="Deleting a branched message didn't warn")
            assert ('user', 'zz first edited') in chat_tests._messages(branch_id)

        with ui.feature('Plugins/workflows/Chat/Edit and resend/empty message'):
            first = _find(ui, chat, 'user', 'zz first edited')
            ui.click_widget(first.bubble)
            ui.hotkey('ctrl', 'a')
            ui.press('backspace')
            chat_tests._hover_button(ui, chat, first, 'btn_resend')
            ui.wait_until(lambda: first.bubble.text == '',
                          message="The message wasn't emptied")
            assert branches(context_id) == [branch_id], \
                "Resending an empty message started a branch"
            assert not ui.run_on_main(lambda: chat.workflow.responding)
    finally:
        chat_tests._drop_chats(main, ui, context_id)
