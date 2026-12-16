import json
import os
import shutil
import tempfile

from gui.tests import _load_mirror
from utils import sql

_wf = _load_mirror('plugins.workflows.members.workflow')
F = 'Plugins/workflows/Members/Image'
MODEL = {'_model_name': 'ap-test-image', 'kind': 'IMAGE',
         'provider': 'litellm', 'model_params': {'size': 'small'}}


def _media(main, member_type, **config):
    """Run a media member, return its messages, the error it raised and
    its workflow."""
    wf = _wf._make(main, _wf._config(_wf._member(
        1, {'_TYPE': member_type, **config})))
    try:
        _wf._run(wf)
        error = None
    except Exception as e:
        error = e
    return [m[1:] for m in _wf._messages(wf)], error, wf


def _log(wf):
    return json.loads(sql.get_scalar(
        "SELECT log FROM contexts_messages WHERE context_id = ? "
        "ORDER BY id LIMIT 1", (wf.context_id,)))


def test_image(main, ui):
    import aiohttp
    import plugins.workflows.members as members_module
    from plugins.workflows.members import download_url_to_file

    with _wf._scratch():
        with ui.feature(F + '/model required'):
            messages, error, _ = _media(main, 'image')
            assert 'Model is required' in str(error), (
                f"Model mode without a model raised {error!r}")
            assert messages == [], f"It saved {messages}"

        with ui.feature(F + '/other modes'):
            _, error, _ = _media(main, 'image', mode='URL')
            assert 'media URL is required' in str(error), (
                f"URL mode raised {error!r}")
            _, error, _ = _media(main, 'image', mode='Nonsense')
            assert 'Invalid mode' in str(error), (
                f"An unknown mode raised {error!r}")

        with ui.feature(F + '/cache'):
            cached = os.path.join(tempfile.gettempdir(), 'ap_cached.png')
            other = _wf._make(main, _wf._config(
                _wf._member(1, _wf._text('A', 'a'))))
            for params, path in (({'size': 'small'}, cached),
                                 ({'size': 'big'}, '/tmp/ap_other.png')):
                log = {'model': {**MODEL, 'model_params': params}}
                ui.run_on_main(lambda: other.save_message(
                    'image', json.dumps({'filepath': path}), '1', log))
            messages, error, wf = _media(main, 'image', model=MODEL,
                                         use_cache=True)
            assert error is None, f"A cached image raised {error!r}"
            assert messages == [('image', json.dumps({'filepath': cached}))], (
                f"The cache gave {messages}, not the image of the same params")

        with ui.feature(F):
            log = _log(wf)
            assert log['member_id'] == '1', f"The image's log is {log}"
            assert log['model']['_model_name'] == MODEL['_model_name'], (
                f"The image's log has no model: {log}")
            messages, error, wf = _media(main, 'image', **{
                'browse.path': '/tmp/x.png'})
            assert 'model' not in _log(wf), "A file image logged a model"

        with ui.feature(F + '/download'):
            base = tempfile.mkdtemp()
            real_session = aiohttp.ClientSession
            real_app_path = members_module.get_application_path

            class Response:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *args):
                    return False

                def raise_for_status(self):
                    pass

                async def read(self):
                    return b'data'

            class Session(Response):
                def get(self, url):
                    if 'fail' in url:
                        raise OSError('offline')
                    return Response()

            def download(url, *args):
                return _wf._on_loop(download_url_to_file(url, *args))

            aiohttp.ClientSession = Session
            members_module.get_application_path = lambda: base
            try:
                url = 'https://example.invalid/pic.png?x=1'
                paths = [download(url, base), download(url, base),
                         download(url, base, 'named.jpg')]
                names = [os.path.basename(p) for p in paths]
                assert names == ['pic.png', 'pic_1.png', 'named.png'], (
                    f"It downloaded to {names}")
                with open(paths[0], 'rb') as f:
                    assert f.read() == b'data', "The file's content is wrong"
                for ext, folder in (('.mp4', 'videos'), ('.mp3', 'music'),
                                    ('.png', 'images')):
                    path = download(f'https://example.invalid/clip{ext}')
                    assert path == os.path.join(base, folder, f'clip{ext}'), (
                        f"A {ext} file was downloaded to {path}")
                assert download('https://example.invalid/fail.png') is None, (
                    "A failed download returned a path")
            finally:
                aiohttp.ClientSession = real_session
                members_module.get_application_path = real_app_path
                shutil.rmtree(base, ignore_errors=True)
