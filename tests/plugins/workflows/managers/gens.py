import asyncio
import json
from collections import deque
from types import SimpleNamespace

from gui import system
from gui.gui_utils.helpers import Attention
from plugins.workflows.managers import gens as gens_module
from plugins.workflows.managers.gens import MediaGen, resolve_gen_key

PROVIDER = 'zz_gen_provider'
MODEL = {'provider': PROVIDER, 'kind': 'IMAGE', '_model_name': 'zz/gen',
         'model_params': {}}


class _Display:
    def __init__(self):
        self.statuses = []
        self.results = None
        self.saves = 0

    def show_status(self, text):
        self.statuses.append(text)

    def set_results(self, results):
        self.results = results

    def isVisible(self):
        return True

    def _save_config(self):
        self.saves += 1


class _Provider:
    def __init__(self):
        self.statuses = deque()
        self.result = ['http://zz.invalid/out.png']

    async def get_request_status(self, model_name, request_id):
        status = self.statuses.popleft() if self.statuses else {
            'status': 'in_progress'}
        if isinstance(status, Exception):
            raise status
        return status

    async def get_request_result(self, model_name, request_id):
        return self.result


def _widget(member_id, parent=None, model=MODEL):
    return SimpleNamespace(member_id=member_id, parent=parent,
                           get_current_model=lambda: model)


def _studio(path=None):
    clip = SimpleNamespace(member_config={}, updates=0)
    clip.update = lambda: setattr(clip, 'updates', clip.updates + 1)
    studio = SimpleNamespace(timeline=SimpleNamespace(clips={'c1': clip}),
                             current_file_path=path, parent=None, saves=0)
    studio.update_config = lambda: setattr(studio, 'saves', studio.saves + 1)
    return studio, clip


def test_gens(main, ui):
    gens = system.manager.gens
    models = system.manager.models
    providers = system.manager.providers
    provider = _Provider()
    responses = deque()
    shown = []
    keys = []
    old_display = gens_module.display_message
    old_download = gens_module.download_url_to_file

    async def fake_run_model(model_obj=None, **kwargs):
        response = responses.popleft()
        if isinstance(response, Exception):
            raise response
        return iter([json.dumps(response)] if response is not None else [])

    async def fake_download(url):
        return f'/tmp/zz_downloaded_{url.rsplit("/", 1)[-1]}'

    def start(widget, display=None, response=None):
        key = resolve_gen_key(widget)[0]
        keys.append(key)
        responses.append(response)

        def run():
            if display is not None:
                gens.attach(display, key)
            gens.generate(widget)
        ui.run_on_main(run)
        return key

    def wait_done(key, message):
        ui.wait_until(lambda: key not in gens.gens, timeout=5,
                      message=message)

    try:
        def setup():
            providers[PROVIDER] = provider
            models.run_model = fake_run_model
            gens.POLL_INTERVAL_MS = 50
        ui.run_on_main(setup)
        gens_module.display_message = lambda message, **kw: shown.append(
            message)
        gens_module.download_url_to_file = fake_download

        with ui.feature('Plugins/workflows/Managers/gens/resolve_gen_key()'):
            widget = _widget('7')
            assert resolve_gen_key(widget) == (
                (f'widget:{id(widget)}', '7'), None)
            settings = SimpleNamespace(multi_preview=object(), member_id=8,
                                       parent=None)
            widget = _widget('ignored', parent=settings)
            del widget.member_id
            assert resolve_gen_key(widget) == (
                (f'widget:{id(settings)}', '8'), None)
            studio, _ = _studio('/tmp/zz_project.json')
            settings.parent = studio
            assert resolve_gen_key(widget) == (
                ('/tmp/zz_project.json', '8'), studio)
            studio.current_file_path = None
            assert resolve_gen_key(widget)[0] == (f'studio:{id(studio)}', '8')

        with ui.feature('Plugins/workflows/Managers/gens/generate()'):
            display = _Display()
            key = start(_widget('g1'), display, {'filepath': '/tmp/zz.png'})
            wait_done(key, "The generation didn't finish")
            assert display.results == [{'filepath': '/tmp/zz.png'}], (
                display.results)
            assert display.statuses[0] == 'Preparing...', display.statuses
            assert display.statuses[-1] == '', display.statuses
            key = start(_widget('g2', model=None), response={'zz': 1})
            assert key not in gens.gens and len(responses) == 1, (
                "A widget without a model generated")
            responses.clear()
            widget = _widget('g3')
            key = resolve_gen_key(widget)[0]
            keys.append(key)
            busy = MediaGen()
            busy.task = ui.run_on_main(
                lambda: asyncio.get_event_loop().create_future())
            gens.gens[key] = busy
            responses.append({'filepath': '/tmp/zz_twice.png'})
            ui.run_on_main(lambda: gens.generate(widget))
            assert gens.gens[key] is busy and len(responses) == 1, (
                "A clip already generating was started again")
            responses.clear()
            ui.run_on_main(lambda: (busy.task.cancel(), gens.gens.pop(key)))
            assert not gens.is_running(key)

        with ui.feature('Plugins/workflows/Managers/gens/generate()/errors'):
            for response, status in (
                    (RuntimeError('zz boom'), 'Failed'),
                    (None, 'No response from model'),
                    ({'zz': 1}, 'Unrecognized model response')):
                display = _Display()
                key = start(_widget(f'e{status}'), display, response)
                wait_done(key, f"{status!r} didn't finish the generation")
                assert display.statuses[-1] == status, display.statuses
            assert shown == ['Generation failed: zz boom'], shown

        with ui.feature('Plugins/workflows/Managers/gens/polling'):
            display = _Display()
            provider.statuses.extend([
                {'status': 'queued', 'position': 2},
                {'status': 'in_progress'}, {'status': 'completed'}])
            key = start(_widget('p1'), display,
                        {'request_id': 'r1', 'model_name': 'zz/gen'})
            wait_done(key, "Polling didn't finish")
            for status in ('Queued...', 'Queued (pos: 2)', 'Generating...',
                           'Downloading...'):
                assert status in display.statuses, display.statuses
            assert display.results == [
                {'filepath': '/tmp/zz_downloaded_out.png'}], display.results
            assert display.saves >= 1, "The pending request wasn't saved"

        with ui.feature('Plugins/workflows/Managers/gens/polling/failed'):
            display = _Display()
            provider.statuses.append({'status': 'failed'})
            key = start(_widget('p2'), display,
                        {'request_id': 'r2', 'model_name': 'zz/gen'})
            wait_done(key, "A failed request wasn't dropped")
            assert display.statuses[-1] == 'Failed', display.statuses
            assert gens.pending_for(key) == []

        with ui.feature('Plugins/workflows/Managers/gens/polling/no media'):
            display = _Display()
            provider.statuses.append({'status': 'completed'})
            provider.result = []
            key = start(_widget('p3'), display,
                        {'request_id': 'r3', 'model_name': 'zz/gen'})
            wait_done(key, "A request without media didn't finish")
            assert display.statuses[-1] == 'No media in response', (
                display.statuses)

        with ui.feature('Plugins/workflows/Managers/gens'):
            provider.result = ['http://zz.invalid/out.png']
            studio, _ = _studio('/tmp/zz_reselect.json')
            first = _Display()
            key = start(_widget('c1', parent=studio), first,
                        {'request_id': 'r7', 'model_name': 'zz/gen'})
            assert key == ('/tmp/zz_reselect.json', 'c1'), key
            ui.wait_until(lambda: key in gens.gens and gens.gens[key].timers,
                          timeout=5, message="The request wasn't polled")
            second = _Display()
            ui.run_on_main(lambda: gens.attach(second, key, studio))
            assert gens.is_running(key), "Reselecting the clip stopped it"
            provider.statuses.append({'status': 'completed'})
            wait_done(key, "The generation didn't survive reselecting")
            assert second.results == [
                {'filepath': '/tmp/zz_downloaded_out.png'}], second.results
            assert first.results is None, "The old preview got the media"

        def adopt(member_id, ctx):
            key = (f'zz:{member_id}', member_id)
            keys.append(key)
            display = _Display()
            ui.run_on_main(lambda: (gens.attach(display, key),
                                    gens.ensure_polling(key, None, [ctx])))
            return key, display

        with ui.feature(
                'Plugins/workflows/Managers/gens/polling/unknown provider'):
            ctx = {'request_id': 'r4', 'model_name': 'zz/gen',
                   'provider': 'zz_missing_provider'}
            key, display = adopt('p4', ctx)
            ui.wait_until(lambda: not gens.gens[key].timers, timeout=5,
                          message="Polling an unknown provider didn't stop")
            assert display.statuses[-1] == (
                "Provider 'zz_missing_provider' not found"), display.statuses
            assert gens.pending_for(key) == [ctx], "The request was dropped"

        with ui.feature('Plugins/workflows/Managers/gens/polling/poll errors'):
            provider.statuses.append(RuntimeError('zz flaky'))
            ctx = {'request_id': 'r5', 'model_name': 'zz/gen',
                   'provider': PROVIDER}
            key, display = adopt('p5', ctx)
            ui.wait_until(lambda: not gens.gens[key].timers, timeout=5,
                          message="A poll error didn't stop polling")
            assert display.statuses[-1] == 'Poll error: zz flaky', (
                display.statuses)
            assert gens.pending_for(key) == [ctx], "The request was dropped"

        with ui.feature('Plugins/workflows/Managers/gens/ensure_polling()'):
            ctx = {'request_id': 'r6', 'model_name': 'zz/gen',
                   'provider': PROVIDER}
            key = ('zz:p6', 'p6')
            keys.append(key)
            studio, _ = _studio()
            ui.run_on_main(lambda: gens.ensure_polling(key, studio, [ctx]))
            ui.run_on_main(lambda: gens.ensure_polling(
                key, None, [dict(ctx), {'model_name': 'no id'}]))
            gen = gens.gens[key]
            assert list(gen.timers) == ['r6'], gen.timers
            assert gen.pending == [ctx] and gen.studio is studio
            assert gens.is_running(key)

        with ui.feature('Plugins/workflows/Managers/gens/deliver to clip'):
            studio, clip = _studio('/tmp/zz_studio.json')
            key = start(_widget('c1', parent=studio), None,
                        {'filepath': '/tmp/zz_clip.png'})
            wait_done(key, "The clip's generation didn't finish")
            assert clip.member_config == {
                'preview.results': [{'filepath': '/tmp/zz_clip.png'}],
                'preview.pending': []}, clip.member_config
            assert studio.saves == 1 and clip.updates == 1
            assert gens.unread[key] == Attention.DONE
            assert gens.is_clip_unread(studio, 'c1')

        with ui.feature('Plugins/workflows/Managers/gens/attach()'):
            gens.gens[key] = MediaGen(studio)
            gens.gens[key].status = 'Queued...'
            display = _Display()
            ui.run_on_main(lambda: gens.attach(display, key, studio))
            assert display.statuses == ['Queued...'], display.statuses
            assert not gens.is_clip_unread(studio, 'c1'), "Still unread"
            assert clip.updates == 2, "The clip's badge wasn't refreshed"
            assert gens.get_display(key) is display
    finally:
        def restore():
            providers.pop(PROVIDER, None)
            vars(models).pop('run_model', None)
            vars(gens).pop('POLL_INTERVAL_MS', None)
            for key in keys:
                gen = gens.gens.pop(key, None)
                for timer in (gen.timers.values() if gen else ()):
                    timer.stop()
                gens.unread.pop(key, None)
                gens.displays.pop(key, None)
        ui.run_on_main(restore)
        gens_module.display_message = old_display
        gens_module.download_url_to_file = old_download
