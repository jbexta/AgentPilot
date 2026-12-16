import json
import os
import shutil
import tempfile
import wave

from gui.tests import _load_mirror

chat_tests = _load_mirror('plugins.workflows.pages.chat')


def test_audio(main, ui):
    folder = tempfile.mkdtemp()
    sound = os.path.join(folder, 'zz_sound.wav')
    with wave.open(sound, 'wb') as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(8000)
        f.writeframes(b'\0\0' * 800)
    chat, context_id = chat_tests._show_chat(
        main, ui, chat_tests._workflow(chat_tests.USER, chat_tests.AGENT), [
            ('1', 'user', 'zz play'),
            ('2', 'audio', json.dumps({'filepath': sound})),
            ('2', 'audio', json.dumps({'filepath': '/zz/missing/zz_gone.wav'})),
            ('2', 'audio', 'zz not json'),
        ])

    def preview(text):
        bubble = chat_tests._find(ui, chat, 'audio', text).bubble
        return ui.run_on_main(lambda: (
            bubble.audio_preview.filepath, bubble.audio_preview.filename_label.text()))

    try:
        with ui.feature('Plugins/workflows/Chat/Bubbles/Audio/player'):
            assert preview('zz_sound.wav') == (sound, 'zz_sound.wav')

        with ui.feature('Plugins/workflows/Chat/Bubbles/Audio/missing file'):
            assert preview('zz_gone.wav') == (None, 'zz_gone.wav')
            assert preview('zz not json') == (None, 'Error parsing audio')
    finally:
        chat_tests._drop_chats(main, ui, context_id)
        shutil.rmtree(folder, ignore_errors=True)
