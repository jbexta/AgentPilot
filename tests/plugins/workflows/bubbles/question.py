import asyncio
import json

from gui.tests import _load_mirror

chat_tests = _load_mirror('plugins.workflows.pages.chat')


def _ask(main, ui, *questions):
    """Open a chat whose agent asks ``questions``, and return the chat, its
    id and the Future the answers resolve."""
    chat, context_id = chat_tests._show_chat(
        main, ui, chat_tests._workflow(chat_tests.USER, chat_tests.AGENT),
        [('1', 'user', 'zz ask me'),
         ('2', 'question', json.dumps({'questions': list(questions)}))])

    def expect_answers():
        future = asyncio.get_event_loop().create_future()
        chat.workflow.members['2']._question_future = future
        return future
    return chat, context_id, ui.run_on_main(expect_answers)


def _picker(ui, chat):
    bubble = chat_tests._find(ui, chat, 'question').bubble
    return bubble, ui.wait_until(lambda: bubble._picker,
                                 message="The question has no options")


def _question(ui, bubble):
    return ui.run_on_main(bubble.toPlainText)


def test_question(main, ui):
    chat, context_id, answers = _ask(
        main, ui,
        {'question': 'zz pick one?',
         'options': [{'label': 'zz A'},
                     {'label': 'zz B', 'description': 'zz bee'}]},
        {'question': 'zz pick many?', 'multiSelect': True,
         'options': [{'label': 'zz X'}, {'label': 'zz Y'}, {'label': 'zz Z'}]},
        {'question': 'zz say?', 'options': []},
    )
    try:
        with ui.feature('Plugins/workflows/Chat/Bubbles/Question/options'):
            bubble, picker = _picker(ui, chat)
            assert _question(ui, bubble) == 'zz pick one?'
            rows = ui.run_on_main(lambda: [
                getattr(r, 'text_label', r.marker).text() for r in picker._rows])
            assert rows == ['zz A', 'zz B  —  zz bee', '  3.'], f"Rows are {rows}"

        with ui.feature('Plugins/workflows/Chat/Bubbles/Question/keyboard'):
            ui.click_widget(picker._rows[0])
            for key in ('down', 'down', 'up', 'enter'):
                ui.press(key)
            ui.wait_until(lambda: bubble.toPlainText() == 'zz pick many?',
                          message="Enter didn't move on to the next question")

        with ui.feature('Plugins/workflows/Chat/Bubbles/Question/multi select'):
            picker = ui.wait_until(lambda: bubble._picker is not picker
                                   and bubble._picker)
            ui.click_widget(picker._rows[0])
            ui.press('enter')
            assert _question(ui, bubble) == 'zz pick many?', \
                "Enter with nothing ticked answered"
            for key in ('space', 'down', 'down', 'space', 'enter'):
                ui.press(key)
            ui.wait_until(lambda: bubble.toPlainText() == 'zz say?',
                          message="Enter didn't send the ticked options")

        with ui.feature('Plugins/workflows/Chat/Bubbles/Question/free text'):
            picker = ui.wait_until(lambda: bubble._picker is not picker
                                   and bubble._picker)
            line_edit = picker._rows[-1].line_edit
            ui.click_widget(line_edit)
            ui.press('enter')
            assert not ui.run_on_main(answers.done), "An empty answer was sent"
            ui.type_text('zz custom')
            ui.press('enter')
            ui.wait_until(answers.done, message="The answers weren't sent")
            assert ui.run_on_main(answers.result) == {
                'zz pick one?': 'zz B', 'zz pick many?': 'zz X, zz Z',
                'zz say?': 'zz custom'}, ui.run_on_main(answers.result)
            assert not ui.run_on_main(picker.isEnabled), \
                "The options are still enabled after answering"
    finally:
        chat_tests._drop_chats(main, ui, context_id)

    chat, context_id, answers = _ask(
        main, ui, {'question': 'zz click?',
                   'options': [{'label': 'zz A'}, {'label': 'zz B'}]})
    try:
        with ui.feature('Plugins/workflows/Chat/Bubbles/Question/double click'):
            _, picker = _picker(ui, chat)
            ui.click_widget(picker._rows[1], double=True)
            ui.wait_until(answers.done, message="Double-clicking didn't answer")
            assert ui.run_on_main(answers.result) == {'zz click?': 'zz B'}
    finally:
        chat_tests._drop_chats(main, ui, context_id)
