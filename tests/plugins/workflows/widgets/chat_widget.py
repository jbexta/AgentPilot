import json
import os
import shutil
import tempfile
import time

from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent, QImage
from PySide6.QtWidgets import QWidget

from gui import system
from gui.gui_utils.icon_button import IconButton
from gui.tests import _load_mirror

chat_tests = _load_mirror('plugins.workflows.pages.chat')
USER, AGENT = chat_tests.USER, chat_tests.AGENT
_member, _workflow = chat_tests._member, chat_tests._workflow
_messages, _wait_idle = chat_tests._messages, chat_tests._wait_idle


def _input_text(ui, chat):
    return ui.run_on_main(chat.input_widget.message_text.toPlainText)


def test_input(main, ui):
    chat = chat_tests._fresh_chat(main, ui)
    message_text = chat.input_widget.message_text
    context_id = None
    try:
        with ui.feature('Plugins/workflows/Chat/Input/empty message'):
            ui.click_widget(message_text)
            ui.type_text('   ')
            ui.press('enter')
            time.sleep(1)
            assert ui.run_on_main(lambda: chat.workflow.context_id) is None, \
                "Enter sent a blank message"
            assert _input_text(ui, chat) == '   '
            chat_tests._clear_input(ui, chat)

        with ui.feature('Plugins/workflows/Chat/Input/new line'):
            ui.type_text('zz line one')
            ui.hotkey('shift', 'enter')
            ui.type_text('zz line two')
            assert _input_text(ui, chat) == 'zz line one\nzz line two'
            assert ui.run_on_main(lambda: chat.workflow.context_id) is None, \
                "Shift+Enter sent the message"

        with ui.feature('Plugins/workflows/Chat/Input/send with Enter'):
            ui.press('enter')
            context_id = ui.wait_until(lambda: chat.workflow.context_id,
                                       message="Enter didn't send")
            ui.wait_until(lambda: len(_messages(context_id)) >= 2, timeout=30,
                          message="The message got no response")
            assert _messages(context_id)[0] == (
                'user', 'zz line one\nzz line two'), _messages(context_id)
            assert _input_text(ui, chat) == '', "Sending didn't clear the input"
            _wait_idle(ui, chat, context_id)

        with ui.feature('Plugins/workflows/Chat/Input/code block shortcut'):
            ui.click_widget(message_text)
            ui.hotkey('ctrl', 'b')
            ui.type_text('zz')
            assert _input_text(ui, chat) == '```\nzz\n```', \
                f"Ctrl+B gave {_input_text(ui, chat)!r}"
            chat_tests._clear_input(ui, chat)

        with ui.feature('Plugins/workflows/Chat/Input/draft'):
            config = system.manager.config
            ui.type_text('zz draft')
            ui.wait_until(lambda: config.get(chat.draft_key) == 'zz draft',
                          message="The draft wasn't saved")
            chat_tests._clear_input(ui, chat)
            ui.wait_until(lambda: config.get(chat.draft_key) == '',
                          message="The cleared draft wasn't saved")
    finally:
        chat_tests._drop_chats(main, ui, context_id)


def test_stop_a_response(main, ui):
    config = _workflow(
        USER, _member('2', 'wait', name='Wait', duration=10, unit='seconds'),
        _member('3', 'agent', name='ZZ Late'))
    chat, context_id = chat_tests._show_chat(main, ui, config)
    runs = system.manager.runs
    queued = chat.message_collection.queued_bubbles

    def bubble_texts():
        return [queued.layout.itemAt(i).widget().text()
                for i in range(queued.layout.count())] if queued.isVisible() else []

    try:
        chat_tests._send(ui, chat, 'zz go')
        ui.wait_until(lambda: runs.is_running(context_id),
                      message="Sending didn't start the run")

        with ui.feature('Plugins/workflows/Chat/Input/queued while running'):
            ui.type_text('zz queued')
            ui.press('enter')
            ui.wait_until(lambda: _input_text(ui, chat) == '',
                          message="Enter while running didn't take the text")
            assert ('user', 'zz queued') not in _messages(context_id), \
                "Enter while running sent the message"
            assert ui.run_on_main(bubble_texts) == ['zz queued'], \
                f"The queue shows {ui.run_on_main(bubble_texts)}"

        with ui.feature('Plugins/workflows/Chat/Queued messages/click to edit'):
            ui.type_text('zz swapped')
            ui.click_widget(ui.run_on_main(lambda: queued.layout.itemAt(0).widget()))
            ui.wait_until(lambda: _input_text(ui, chat) == 'zz queued',
                          message="Clicking didn't move the message to the input")
            assert ui.run_on_main(bubble_texts) == ['zz swapped'], \
                f"The input didn't take its place: {ui.run_on_main(bubble_texts)}"

        with ui.feature('Plugins/workflows/Chat/Queued messages/up arrow'):
            chat_tests._clear_input(ui, chat)
            ui.press('up')
            ui.wait_until(lambda: _input_text(ui, chat) == 'zz swapped',
                          message="Up didn't move the last message to the input")
            assert ui.run_on_main(bubble_texts) == [], "The queue isn't empty"
            ui.press('enter')
            ui.wait_until(lambda: ui.run_on_main(bubble_texts) == ['zz swapped'],
                          message="Enter didn't queue the message again")

        with ui.feature('Plugins/workflows/Chat/Stop a response'):
            assert ui.run_on_main(chat.input_widget.send_button.text) == ''
            ui.click_widget(chat.input_widget.send_button)
            _wait_idle(ui, chat, context_id, timeout=20)
            roles = [role for role, _ in _messages(context_id)]
            assert 'assistant' not in roles, \
                f"A member ran after stopping: {_messages(context_id)}"
            assert _input_text(ui, chat) == 'zz swapped', \
                "Stopping didn't put the queued message in the input"
            assert ui.run_on_main(bubble_texts) == [], "The queue outlived the run"
            chat_tests._clear_input(ui, chat)
    finally:
        chat_tests._drop_chats(main, ui, context_id)


def test_run_button(main, ui):
    inputs = chat_tests._chat(main).input_widget
    context_id = None
    try:
        with ui.feature('Plugins/workflows/Chat/Input/voice input'):
            chat = chat_tests._fresh_chat(main, ui)
            assert ui.run_on_main(inputs.mic_button.isVisible), \
                "The mic isn't shown when a user is next"

        with ui.feature('Plugins/workflows/Chat/Input/Run button'):
            text = _member('1', 'text', name='Text', data='zz text out')
            chat, context_id = chat_tests._show_chat(main, ui, _workflow(text))
            assert ui.run_on_main(lambda: (
                inputs.message_text.isVisible(), inputs.mic_button.isVisible(),
                inputs.send_button.text(),
            )) == (False, False, 'Run'), "The input isn't in Run mode"
            ui.click_widget(inputs.send_button)
            ui.wait_until(lambda: _messages(context_id) == [('block', 'zz text out')],
                          timeout=15, message="Run didn't run the workflow")
            _wait_idle(ui, chat, context_id)
    finally:
        chat_tests._drop_chats(main, ui, context_id)


def test_workflow_params(main, ui):
    params = [{'name': 'zz_topic', 'description': '', 'type': 'String',
               'req': True, 'default': ''}]
    text = _member('1', 'text', name='Text', data='zz about {{ zz_topic }}')
    chat, context_id = chat_tests._show_chat(
        main, ui, _workflow(text, params=params))
    params_input = chat.input_widget.workflow_params_input
    try:
        with ui.feature('Plugins/workflows/Chat/Input/workflow params'):
            field = ui.wait_until(
                lambda: params_input.isVisible()
                and getattr(params_input, 'zz_topic_wgt', None),
                message="The workflow's param isn't shown above the input")
            assert ui.run_on_main(chat.input_widget.send_button.text) == ''
            ui.click_widget(field)
            ui.type_text('cats')
            ui.click_widget(chat.input_widget.send_button)
            ui.wait_until(
                lambda: _messages(context_id) == [('block', 'zz about cats')],
                timeout=15,
                message=f"The param wasn't used: {_messages(context_id)}")
            _wait_idle(ui, chat, context_id)
    finally:
        chat_tests._drop_chats(main, ui, context_id)


def test_instant_run(main, ui):
    button = chat_tests._chat(main).input_widget.instant_run_button
    context_id = None

    def edit_data(text):
        def field():
            return next((
                w.data_wgt
                for w in chat.workflow_settings.findChildren(QWidget)
                if type(w).__name__ == 'TextSettings' and w.isVisible()), None)
        ui.click_widget(ui.wait_until(field, message="No Data field to edit"))
        ui.hotkey('ctrl', 'a')
        ui.type_text(text)

    try:
        with ui.feature('Plugins/workflows/Chat/Instant run/'
                        'hidden for costly workflows'):
            chat = chat_tests._fresh_chat(main, ui)
            assert not ui.run_on_main(button.isVisible), \
                "The lightning button is shown for a user and agent"

        with ui.feature('Plugins/workflows/Chat/Instant run'):
            text = _member('1', 'text', name='Text', data='zz start')
            chat, context_id = chat_tests._show_chat(main, ui, _workflow(text))
            assert ui.run_on_main(lambda: (button.isVisible(), button.isChecked())) \
                == (True, True), "The lightning button isn't shown and checked"

        with ui.feature('Plugins/workflows/Chat/Instant run/before the first run'):
            chat_tests._set_editor(ui, chat, True)
            edit_data('P')
            time.sleep(1.5)
            assert _messages(context_id) == [], \
                f"Editing ran the workflow before a run: {_messages(context_id)}"

        with ui.feature('Plugins/workflows/Chat/Instant run/reruns on edit'):
            ui.click_widget(chat.input_widget.send_button)
            ui.wait_until(lambda: _messages(context_id) == [('block', 'P')],
                          timeout=15, message="Run didn't run the workflow")
            _wait_idle(ui, chat, context_id)
            edit_data('Q')
            ui.wait_until(lambda: _messages(context_id) == [('block', 'Q')],
                          timeout=15,
                          message=f"Editing didn't rerun: {_messages(context_id)}")
            _wait_idle(ui, chat, context_id)

        with ui.feature('Plugins/workflows/Chat/Instant run/turned off'):
            ui.click_widget(button)
            ui.wait_until(lambda: not button.isChecked(),
                          message="The lightning button didn't uncheck")
            edit_data('R')
            time.sleep(1.5)
            assert _messages(context_id) == [('block', 'Q')], \
                f"Editing reran while off: {_messages(context_id)}"
    finally:
        chat_tests._drop_chats(main, ui, context_id)


def test_attachments(main, ui):
    folder = tempfile.mkdtemp()
    image = os.path.join(folder, 'zz_pic.png')
    notes = os.path.join(folder, 'zz_notes.txt')
    with open(notes, 'w') as f:
        f.write('zz')

    def make_image():
        picture = QImage(8, 8, QImage.Format_RGB32)
        picture.fill(Qt.red)
        picture.save(image)

    def drop():
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(p) for p in (image, notes)])
        main.dropEvent(QDropEvent(QPointF(5, 5), Qt.CopyAction, mime,
                                  Qt.LeftButton, Qt.NoModifier))

    ui.run_on_main(make_image)
    chat = chat_tests._fresh_chat(main, ui)
    bar = chat.attachment_bar

    def names():
        return [a.filename for a in bar.attachments]

    context_id = None
    try:
        with ui.feature('Plugins/workflows/Chat/Attachments/dropped files'):
            ui.run_on_main(drop)
            assert ui.wait_until(names) == ['zz_pic.png', 'zz_notes.txt']
            assert ui.run_on_main(bar.isVisible), "The attachment bar is hidden"
            assert ui.run_on_main(lambda: (
                bar.attachments[0].icon_label.pixmap().isNull(),
                bar.attachments[0].text_label.text(),
            )) == (False, 'zz_pic.png'), "The image has no thumbnail or name"

        with ui.feature('Plugins/workflows/Chat/Attachments/send images'):
            chat_tests._send(ui, chat, 'zz with pic')
            context_id = ui.wait_until(lambda: chat.workflow.context_id)
            ui.wait_until(lambda: len(_messages(context_id)) >= 3, timeout=30,
                          message="The message got no response")
            assert _messages(context_id)[:2] == [
                ('image', json.dumps({'filepath': image})),
                ('user', 'zz with pic'),
            ], _messages(context_id)
            ui.wait_until(lambda: names() == ['zz_notes.txt'],
                          message=f"The bar has {names()} after sending")
            _wait_idle(ui, chat, context_id)

        with ui.feature('Plugins/workflows/Chat/Attachments/remove'):
            remove = ui.run_on_main(
                lambda: bar.attachments[0].findChild(IconButton))
            ui.click_widget(remove)
            ui.wait_until(lambda: names() == [],
                          message="The remove button didn't remove it")
    finally:
        ui.run_on_main(lambda: [bar.remove_attachment(a)
                                for a in list(bar.attachments)])
        chat_tests._drop_chats(main, ui, context_id)
        shutil.rmtree(folder, ignore_errors=True)


def test_workflow_editor(main, ui):
    chat = chat_tests._fresh_chat(main, ui)
    context_id = None
    try:
        with ui.feature('Plugins/workflows/Chat/Workflow editor/toggle'):
            chat_tests._set_editor(ui, chat, False)
            chat_tests._set_editor(ui, chat, True)

        with ui.feature('Plugins/workflows/Chat/Workflow editor/'
                        'messages shown once there are some'):
            assert not ui.run_on_main(chat.message_collection.isVisible), \
                "An empty chat shows its messages area"
            chat_tests._send(ui, chat, 'zz show messages')
            context_id = ui.wait_until(lambda: chat.workflow.context_id)
            ui.wait_until(chat.message_collection.isVisible,
                          message="The first message didn't show the messages")
            _wait_idle(ui, chat, context_id)

        with ui.feature('Plugins/workflows/Chat/Member chat bar'):
            bar = chat.member_bar
            chat_tests._set_editor(ui, chat, False)
            ui.wait_until(lambda: bar.isVisible() and hasattr(bar, 'model_wgt'),
                          message="Hiding the editor didn't show the model field")
            chat_tests._set_editor(ui, chat, True)
            ui.wait_until(lambda: not bar.isVisible(),
                          message="Showing the editor didn't hide the chat bar")
            text = _member('1', 'text', name='Text', data='zz')
            chat = chat_tests._fresh_chat(main, ui, _workflow(text))
            chat_tests._set_editor(ui, chat, False)
            time.sleep(0.3)
            assert not ui.run_on_main(bar.isVisible), \
                "A text member shows a chat bar"
            chat_tests._set_editor(ui, chat, True)
    finally:
        chat_tests._drop_chats(main, ui, context_id)
