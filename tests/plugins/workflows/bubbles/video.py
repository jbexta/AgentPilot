import json
import os
import shutil
import tempfile

from PySide6.QtWidgets import QLabel

from gui.tests import _load_mirror

chat_tests = _load_mirror('plugins.workflows.pages.chat')


def test_video(main, ui):
    folder = tempfile.mkdtemp()
    clip = os.path.join(folder, 'zz_clip.mp4')
    chat, context_id = chat_tests._show_chat(
        main, ui, chat_tests._workflow(chat_tests.USER, chat_tests.AGENT), [
            ('1', 'user', 'zz film'),
            ('2', 'video', json.dumps({'filepath': clip})),
            ('2', 'video', json.dumps({'zz': 'no path'})),
        ])
    try:
        with ui.feature('Plugins/workflows/Chat/Bubbles/Video/player'):
            bubble = chat_tests._find(ui, chat, 'video', 'zz_clip.mp4').bubble
            source = ui.run_on_main(lambda: (
                bubble.video_preview.media_player.source().toLocalFile()))
            assert source == clip, f"The player's source is {source!r}"

        with ui.feature('Plugins/workflows/Chat/Bubbles/Video/no path'):
            bubble = chat_tests._find(ui, chat, 'video', 'no path').bubble
            assert ui.run_on_main(lambda: (bubble.video_preview, [
                w.text() for w in bubble.findChildren(QLabel)])) == (
                None, ['No valid video path or URL provided'])
    finally:
        chat_tests._drop_chats(main, ui, context_id)
        shutil.rmtree(folder, ignore_errors=True)
