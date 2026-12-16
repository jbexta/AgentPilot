import os
import shutil
import tempfile
import wave

from PIL import Image

from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.widgets.workflow_settings')
FEATURE = 'Plugins/workflows/Member settings/Media'


def _png(folder, name, color='red'):
    path = os.path.join(folder, name)
    Image.new('RGB', (8, 8), color).save(path)
    return path


def _wav(folder, name):
    path = os.path.join(folder, name)
    with wave.open(path, 'wb') as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b'\0\0' * 800)
    return path


def test_media_settings(main, ui):
    folder = tempfile.mkdtemp()
    ws, row_id, settings = _wf._open_member(main, ui, 'image', 'ImageSettings')
    tabs = settings.widgets[1]
    try:
        with ui.feature(FEATURE):
            assert ui.run_on_main(lambda: (
                settings.widgets[0].path_wgt.isVisible(),
                [tabs.content.tabText(i) for i in range(tabs.content.count())],
            )) == (True, ['Model', 'URL']), "Media settings lack the path or tabs"
            assert hasattr(settings, 'multi_preview'), "Media settings have no preview row"

        with ui.feature(f'{FEATURE}/path'):
            path = _png(folder, 'picked.png')
            _wf._type(ui, settings.widgets[0].path_wgt.path_input, path)
            _wf._wait_saved(ui, row_id, '1', 'browse.path', path)

        with ui.feature(f'{FEATURE}/tabs'):
            ui.click_tab(tabs.content, 'URL')
            url_settings = tabs.pages['URL']
            _wf._type(ui, url_settings.url_wgt.widget, 'https://example.invalid/a.png')
            _wf._wait_saved(ui, row_id, '1', 'mode', 'URL')
            ui.click_tab(tabs.content, 'Model')
            _wf._type(ui, settings.widgets[0].path_wgt.path_input, '')
            _wf._wait_saved(ui, row_id, '1', 'mode', 'Model')

        with ui.feature(f'{FEATURE}/generate'):
            generate = tabs.pages['Model'].widgets[1]
            assert not ui.run_on_main(generate.generate_wgt.isVisible), (
                "Generate is shown outside a chat")
            chat, chat_ws = _wf._open_chat(main, ui, {
                '_TYPE': 'workflow', 'inputs': [],
                'members': [_wf._member('1', 'image', 100, 80)]})
            chat_settings = _wf._member_settings(ui, chat_ws, 'ImageSettings')
            generate = chat_settings.widgets[1].pages['Model'].widgets[1]
            preview = chat_settings.multi_preview
            ui.wait_until(generate.generate_wgt.isVisible,
                          message="Generate isn't shown in a chat")
            ui.click_widget(generate.collapse_preview_wgt)
            ui.wait_until(lambda: preview.collapsed,
                          message="The collapse toggle didn't collapse the preview")
            ui.click_widget(generate.collapse_preview_wgt)
            ui.wait_until(lambda: not preview.collapsed,
                          message="The collapse toggle didn't expand the preview")
    finally:
        _wf._close_chat(main, ui)
        _wf._remove_rows(main, ui)
        shutil.rmtree(folder, ignore_errors=True)


def test_media_download(main, ui):
    from utils.filesystem import get_application_path
    videos_dir = os.path.join(get_application_path(), 'videos')
    had_videos_dir = os.path.isdir(videos_dir)
    folder = tempfile.mkdtemp()
    ws, row_id, settings = _wf._open_member(main, ui, 'video', 'VideoSettings')
    tabs = settings.widgets[1]
    url_settings = tabs.pages['URL']
    button = url_settings.download_wgt

    def fail(url, output_dir):
        raise RuntimeError('zz no network in tests')
    try:
        with ui.feature(f'{FEATURE}/download'):
            ui.click_tab(tabs.content, 'URL')
            ui.click_widget(button)
            ui.wait_until(lambda: button.isEnabled() and button.text() == 'Download',
                          message="Download with an empty URL changed the button")
            assert not ui.run_on_main(lambda: settings.multi_preview._previews), (
                "Download with an empty URL showed a preview")

            _wf._type(ui, url_settings.url_wgt.widget, 'https://example.invalid/zz')
            ui.run_on_main(lambda: setattr(url_settings, '_run_ytdlp', fail))
            ui.click_widget(button)
            ui.wait_until(lambda: _wf._notified(main, 'Download failed'), timeout=5,
                          message="A failed download wasn't reported")
            ui.wait_until(lambda: button.isEnabled() and button.text() == 'Download',
                          message="The Download button wasn't restored after failing")

            sound = _wav(folder, 'downloaded.wav')
            ui.run_on_main(lambda: setattr(url_settings, '_run_ytdlp',
                                           lambda url, output_dir: sound))
            ui.click_widget(button)
            ui.wait_until(lambda: len(settings.multi_preview._previews) == 1, timeout=5,
                          message="A download didn't show in the preview")
            assert ui.run_on_main(lambda: list(settings.multi_preview._filepaths.values())) == [sound]
    finally:
        ui.run_on_main(lambda: url_settings.__dict__.pop('_run_ytdlp', None))
        _wf._remove_rows(main, ui)
        shutil.rmtree(folder, ignore_errors=True)
        if not had_videos_dir and os.path.isdir(videos_dir) and not os.listdir(videos_dir):
            os.rmdir(videos_dir)
