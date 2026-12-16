import time

from gui.tests import _load_mirror

chat_tests = _load_mirror('plugins.workflows.pages.chat')
_find = chat_tests._find
CODE = "```python\nprint('zz')\n```"


def test_code(main, ui):
    from plugins.openinterpreter.computer import computer
    runs = []

    def run(lang, code):
        runs.append((lang, code))
        return [{'format': 'output', 'content': 'zz-out'}]

    workflow = chat_tests._workflow(chat_tests.USER, chat_tests.AGENT)
    created = []
    with chat_tests._patched(computer, 'run', run):
        try:
            with ui.feature('Plugins/workflows/Chat/Bubbles/Code/cancel autorun'):
                chat, context_id = chat_tests._show_chat(
                    main, ui, workflow,
                    [('1', 'user', 'zz code please'), ('2', 'code', CODE)])
                created.append(context_id)
                code = _find(ui, chat, 'code', 'zz')
                countdown = ui.wait_until(
                    lambda: code.btn_countdown.isVisible() and code.btn_countdown,
                    message="The last code message has no countdown")
                ui.click_widget(countdown)
                ui.wait_until(lambda: not countdown.isVisible(),
                              message="Clicking the countdown didn't hide it")
                ui.hover_widget(chat.input_widget)
                time.sleep(6.5)
                assert runs == [], "The cancelled code ran"

            with ui.feature('Plugins/workflows/Chat/Bubbles/Code/autorun'):
                ui.run_on_main(lambda: chat.goto_context(context_id))
                ui.hover_widget(chat.input_widget)
                ui.wait_until(lambda: runs, timeout=12,
                              message="The countdown didn't run the code")
                assert runs[0][0] == 'python' and "print('zz')" in runs[0][1], runs
                ui.wait_until(
                    lambda: ('output', 'zz-out') in chat_tests._messages(context_id),
                    message="The code's output wasn't sent")
                chat_tests._wait_idle(ui, chat, context_id)

            with ui.feature('Plugins/workflows/Chat/Bubbles/Code/run'):
                runs.clear()
                chat, context_id = chat_tests._show_chat(
                    main, ui, workflow,
                    [('1', 'user', 'zz code again'), ('2', 'code', CODE),
                     ('2', 'output', 'zz old out')])
                created.append(context_id)
                code = _find(ui, chat, 'code', 'zz')
                assert not ui.run_on_main(code.btn_countdown.isVisible), \
                    "A code message that isn't last counts down"
                ui.click_widget(code.bubble)
                ui.hotkey('ctrl', 'a')
                ui.type_text('```python\nzz_edited = 1\n```')
                chat_tests._hover_button(ui, chat, code, 'btn_rerun')
                ui.wait_until(lambda: runs, message="The run button didn't run")
                assert runs[0][0] == 'python' and 'zz_edited = 1' in runs[0][1] \
                    and "print('zz')" not in runs[0][1], f"It ran {runs}"
                branch_id = ui.wait_until(
                    lambda: chat_tests._branches(context_id)
                    and chat_tests._branches(context_id)[0],
                    message="Rerunning an earlier message didn't branch")
                ui.wait_until(
                    lambda: ('output', 'zz-out') in chat_tests._messages(branch_id),
                    message="The output wasn't sent to the branch")
                roles = [r for r, _ in chat_tests._messages(branch_id)]
                assert roles[0] == 'code', f"The branch has {roles}"
                chat_tests._wait_idle(ui, chat, context_id)
        finally:
            chat_tests._drop_chats(main, ui, *created)
