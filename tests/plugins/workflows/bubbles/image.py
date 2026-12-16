import json
import os
import shutil
import tempfile
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from gui.tests import _load_mirror

chat_tests = _load_mirror('plugins.workflows.pages.chat')


def test_image(main, ui):
    folder = tempfile.mkdtemp()
    image = os.path.join(folder, 'zz_image.png')
    missing = os.path.join(folder, 'zz_missing.png')

    def make_image():
        picture = QImage(16, 16, QImage.Format_RGB32)
        picture.fill(Qt.blue)
        picture.save(image)

    ui.run_on_main(make_image)
    chat, context_id = chat_tests._show_chat(
        main, ui, chat_tests._workflow(chat_tests.USER, chat_tests.AGENT), [
            ('1', 'user', 'zz draw'),
            ('2', 'image', json.dumps({'filepath': image})),
            ('2', 'image', json.dumps({'filepath': missing})),
            ('2', 'image', json.dumps({'zz': 'no path'})),
            ('2', 'image', json.dumps({'request_id': 'zz_req', 'status': 'pending'})),
        ])

    def bubble(text):
        return chat_tests._find(ui, chat, 'image', text).bubble

    def status(text):
        label = bubble(text).status_label
        return ui.run_on_main(lambda: label.isVisible() and label.text())

    try:
        with ui.feature('Plugins/workflows/Chat/Bubbles/Image/preview'):
            shown = bubble('zz_image.png')
            assert ui.run_on_main(lambda: (
                shown.image_preview.isVisible(), shown.status_label.isVisible(),
            )) == (True, False), "The image isn't shown"

        with ui.feature('Plugins/workflows/Chat/Bubbles/Image/generating'):
            assert status('zz_req') == 'Generating image...'

        with ui.feature('Plugins/workflows/Chat/Bubbles/Image/errors'):
            assert status('zz_missing.png') == f'Error loading image: {missing}'
            assert status('no path') == 'No valid image path or URL provided'

        with ui.feature('Plugins/workflows/Chat/Bubbles/Image/open media'):
            commands = []
            proxy = SimpleNamespace(path=os.path, system=commands.append,
                                    startfile=commands.append)
            container = chat_tests._find(ui, chat, 'image', 'zz_image.png')
            module = chat_tests._module_of(container)
            with chat_tests._patched(module, 'os', proxy):
                chat_tests._hover_button(ui, chat, container, 'open_button')
                ui.wait_until(lambda: len(commands) == 1,
                              message="Open Media didn't open the file")
                chat_tests._hover_button(
                    ui, chat, container, 'open_containing_folder_button')
                ui.wait_until(lambda: len(commands) == 2,
                              message="Open Containing Folder didn't open")
                no_path = chat_tests._find(ui, chat, 'image', 'no path')
                chat_tests._hover_button(ui, chat, no_path, 'open_button')
                ui.wait_until(lambda: chat_tests._notified(main, 'No file found'),
                              message="Opening a message without a file didn't warn")
            assert image in commands[0] and folder in commands[1] \
                and image not in commands[1], f"Ran {commands}"
            assert len(commands) == 2, "A message without a file opened something"
    finally:
        chat_tests._drop_chats(main, ui, context_id)
        shutil.rmtree(folder, ignore_errors=True)
