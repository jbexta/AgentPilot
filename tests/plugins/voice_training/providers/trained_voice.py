import asyncio
import hashlib
import json
import os

from gui import system
from gui.tests import _load_mirror

vmt = _load_mirror('plugins.voice_training.pages.voice_models')

P = 'Plugins/voice_training/Trained voice provider'


def test_trained_voice_provider(main, ui):
    provider = system.manager.providers.get('trained_voice')
    assert provider is not None, "The trained_voice provider isn't loaded"
    page = vmt._page(main, ui)
    with vmt.patched(ui) as fx:
        try:
            item_id = vmt._add_voice(ui, page)
            uuid = vmt._uuid(item_id)
            rel = f'jobs/{uuid}'

            with ui.feature(f'{P}/unavailable voice'):
                _raises(ui, _speak(provider, 'zz-no-such-voice', 'Hi'),
                        'This trained voice was deleted')
                _raises(ui, _speak(provider, uuid, 'Hi'),
                        'This voice has not finished training')
                assert not fx.runner.ran('infer-cli'), fx.runner.commands

            ui.run_on_main(lambda: fx.manager.set_meta(
                item_id, model_on='Local', ref_clip='clips/ref.wav',
                ref_text="It's me"))

            with ui.feature(f'{P}/empty text'):
                for text in ('', '   '):
                    _raises(ui, _speak(provider, uuid, text),
                            'There is no text to speak')
                assert not fx.runner.ran('infer-cli'), fx.runner.commands

            with ui.feature(f'{P}/speak'):
                result = _await(ui, _speak(provider, uuid, "Hello, it's me",
                                           speed=1.25, nfe_step=16))
                name = hashlib.md5(
                    "Hello, it's me|1.25|16".encode()).hexdigest()[:16]
                path = os.path.join(fx.job_dir(item_id), 'outputs',
                                    f'{name}.wav')
                assert result == path, result
                command = fx.runner.ran('infer-cli')[-1]
                for part in (f'-p {rel}/model.safetensors',
                             f'-r {rel}/clips/ref.wav', "-s 'It'\"'\"'s me'",
                             "-t 'Hello, it'\"'\"'s me'", '--speed 1.25',
                             '--nfe_step 16', f'-o {rel}/outputs',
                             f'-w {name}.wav'):
                    assert part in command, f"{part!r} not in {command}"
                vmt._touch(path)
                again = _await(ui, _speak(provider, uuid, "Hello, it's me",
                                          speed=1.25, nfe_step=16))
                assert again == path, again
                assert len(fx.runner.ran('infer-cli')) == 1, (
                    "The same text and settings were generated again")
                other = _await(ui, _speak(provider, uuid, "Hello, it's me"))
                assert other != path, "Other settings reused the file"
                assert len(fx.runner.ran('infer-cli')) == 2
                command = fx.runner.ran('infer-cli')[-1]
                assert '--speed 1.0 --nfe_step 32' in command, command
        finally:
            vmt._clean_up(ui, fx, page)


async def _speak(provider, uuid, text, **params):
    stream = await provider.run_model({
        'provider': 'trained_voice', 'kind': 'AUDIO', '_model_name': uuid,
        'model_params': {'text': text, **params}})
    return json.loads(next(stream))['filepath']


def _await(ui, coro, timeout=30):
    loop = ui.run_on_main(asyncio.get_event_loop)
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)


def _raises(ui, coro, text):
    try:
        _await(ui, coro)
    except ValueError as e:
        assert text in str(e), str(e)
    else:
        raise AssertionError(f"Didn't raise {text!r}")
