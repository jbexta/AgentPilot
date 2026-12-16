import asyncio
import json

from gui import system
from plugins.workflows.managers.voices import set_nested_param
from utils import sql

VOICE = 'ZZ voice'
REFERENCE = json.dumps({'url': 'http://zz.invalid/ref.wav',
                        'local_path': '/tmp/zz_ref.wav'})
CLONE_MODEL = 'fal-ai/minimax/voice-clone'
SCHEMAS = {
    'zz/tts:v1': [{'key': 'gen_text'}, {'key': 'ref_audio'},
                  {'key': 'ref_text'}, {'key': 'seed'}],
    'zz/fallback': [{'key': 'prompt'},
                    {'key': 'my_voice_clip', 'type': 'media_upload'}],
    'zz/no-text': [{'key': 'ref_audio'}],
    'zz/no-ref': [{'key': 'text'}],
    'fal-ai/f5-tts': [{'key': 'gen_text'}, {'key': 'ref_audio_url'}],
    'fal-ai/minimax/speech-02-hd': [{'key': 'text'}],
    CLONE_MODEL: [{'key': 'audio_url'}],
}


def _await(ui, coro, timeout=30):
    loop = ui.run_on_main(asyncio.get_event_loop)
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)


def _model(name):
    return {'provider': 'fal', 'kind': 'AUDIO', '_model_name': name}


def _raises(ui, coro, text):
    try:
        _await(ui, coro)
    except ValueError as e:
        assert text in str(e), str(e)
    else:
        raise AssertionError(f"Didn't raise {text!r}")


def test_voices(main, ui):
    voices = system.manager.voices
    models = system.manager.models
    fal = system.manager.providers['fal']
    max_context = sql.get_scalar("SELECT MAX(id) FROM contexts") or 0
    saved = {}
    runs = []
    clone_result = {'custom_voice_id': 'zz-voice-123'}

    async def fake_run_model(model_obj=None, **kwargs):
        runs.append(model_obj)
        if model_obj['_model_name'] == CLONE_MODEL:
            return iter([json.dumps({'model_name': CLONE_MODEL,
                                     'request_id': 'zz-req'})])
        return iter([json.dumps({'filepath': '/tmp/zz_voice_out.wav'})])

    async def fake_transcription(model_name, request_id):
        return clone_result

    def setup():
        for name, schema in SCHEMAS.items():
            key = ('fal', 'AUDIO', name)
            saved[key] = (models.get(key), models.model_metadata.get(key))
            models[key] = {}
            models.model_metadata[key] = {'input_schema': schema}
        models.run_model = fake_run_model
        fal.get_transcription_result = fake_transcription

    def restore():
        for key, (config, metadata) in saved.items():
            for store, value in ((models, config),
                                 (models.model_metadata, metadata)):
                if value is None:
                    store.pop(key, None)
                else:
                    store[key] = value
        vars(models).pop('run_model', None)
        vars(fal).pop('get_transcription_result', None)

    try:
        ui.run_on_main(setup)

        with ui.feature('Plugins/workflows/Managers/voices/load()'):
            config = {'reference_audio': REFERENCE, 'reference_text': 'hi',
                      'model': _model('zz/tts:v1')}
            sql.execute("INSERT INTO voices (name, config) VALUES (?, ?)",
                        (VOICE, json.dumps(config)))
            ui.run_on_main(voices.load)
            assert voices[VOICE] == config, voices.get(VOICE)
            uuid = sql.get_scalar("SELECT uuid FROM voices WHERE name = ?",
                                  (VOICE,))
            assert voices.voice_id_names[uuid] == VOICE

        with ui.feature(
                'Plugins/workflows/Managers/voices/set_nested_param()'):
            params = {'a': 1}
            set_nested_param(params, 'voice_setting.voice_id', 'v')
            set_nested_param(params, 'voice_setting.speed', 2)
            set_nested_param(params, 'a', 3)
            assert params == {'a': 3, 'voice_setting': {
                'voice_id': 'v', 'speed': 2}}, params

        with ui.feature('Plugins/workflows/Managers/voices/get_param_map()'):
            assert voices.get_param_map(_model('zz/tts:v1')) == {
                'text': 'gen_text', 'ref_audio': 'ref_audio',
                'ref_text': 'ref_text'}
            assert voices.get_param_map(_model('fal-ai/f5-tts')) == {
                'text': 'gen_text', 'ref_audio': 'ref_audio_url',
                'extra': {'model_type': 'F5-TTS'}}

        with ui.feature('Plugins/workflows/Managers/voices/get_param_map()/'
                        'media upload fallback'):
            assert voices.get_param_map(_model('zz/fallback')) == {
                'text': 'prompt', 'ref_audio': 'my_voice_clip'}

        with ui.feature('Plugins/workflows/Managers/voices/get_param_map()/'
                        'unsupported models'):
            for name, text in (('zz/no-text', "text param"),
                               ('zz/no-ref', "voice cloning")):
                try:
                    voices.get_param_map(_model(name))
                except ValueError as e:
                    assert text in str(e), str(e)
                else:
                    raise AssertionError(f"{name} didn't raise")

        with ui.feature('Plugins/workflows/Managers/voices/prepare_model()'):
            model_obj = _await(ui, voices.prepare_model(
                {'model': _model('fal-ai/f5-tts'),
                 'reference_audio': REFERENCE}, 'Say this'))
            assert model_obj['model_params'] == {
                'gen_text': 'Say this', 'ref_audio_url': REFERENCE,
                'model_type': 'F5-TTS'}, model_obj

        with ui.feature('Plugins/workflows/Managers/voices/find_model_obj()'):
            assert voices.find_model_obj('zz/tts', 'fal') == _model(
                'zz/tts:v1')
            assert voices.find_model_obj('zz/tts', 'fal', kind='IMAGE') is None
            assert voices.find_model_obj('zz/tts', 'replicate') is None

        with ui.feature('Plugins/workflows/Managers/voices/voice ids'):
            sql.execute("UPDATE voices SET config = ? WHERE name = ?", (
                json.dumps({'model': _model('fal-ai/minimax/speech-02-hd'),
                            'reference_audio': REFERENCE}), VOICE))
            ui.run_on_main(voices.load)
            config = voices[VOICE]
            model_obj = _await(ui, voices.prepare_model(
                config, 'Hello', voice_name=VOICE))
            assert model_obj['model_params'] == {
                'text': 'Hello',
                'voice_setting': {'voice_id': 'zz-voice-123'}}, model_obj
            assert runs[-1]['model_params'] == {
                'audio_url': 'http://zz.invalid/ref.wav'}, runs[-1]
            stored = json.loads(sql.get_scalar(
                "SELECT config FROM voices WHERE name = ?", (VOICE,)))
            assert stored['voice_ids'] == {CLONE_MODEL: 'zz-voice-123'}, (
                stored)
            runs.clear()
            _await(ui, voices.prepare_model(config, 'Again'))
            assert not runs, "The voice was cloned again"

        with ui.feature('Plugins/workflows/Managers/voices/voice ids/errors'):
            base = {'model': _model('fal-ai/minimax/speech-02-hd')}
            _raises(ui, voices.prepare_model(base, 'x'),
                    'reference audio clip is required')
            clone_result.clear()
            _raises(ui, voices.prepare_model(
                {**base, 'reference_audio': 'http://zz.invalid/r.wav'}, 'x'),
                'returned no voice id')
            ui.run_on_main(lambda: models.pop(('fal', 'AUDIO', CLONE_MODEL)))
            _raises(ui, voices.prepare_model(
                {**base, 'reference_audio': 'http://zz.invalid/r.wav'}, 'x'),
                'sync voice models first')

        with ui.feature('Plugins/workflows/Managers/voices/generate_async()'):
            _raises(ui, voices.generate_async('ZZ no such voice', 'x'),
                    'not found')
            path = _await(ui, voices.generate_async(VOICE, 'Speak', {
                'model': _model('zz/tts:v1'),
                'reference_audio': REFERENCE}))
            assert path == '/tmp/zz_voice_out.wav', path
            assert runs[-1]['model_params']['gen_text'] == 'Speak', runs

        with ui.feature('Plugins/workflows/Managers/voices'):
            sql.execute("UPDATE voices SET config = ? WHERE name = ?", (
                json.dumps({'model': _model('zz/tts:v1'),
                            'reference_audio': REFERENCE,
                            'reference_text': 'zz said'}), VOICE))
            ui.run_on_main(voices.load)
            assert voices[VOICE]['reference_text'] == 'zz said'
            path = _await(ui, voices.generate_async(VOICE, 'Whole voice'))
            assert path == '/tmp/zz_voice_out.wav', path
            params = runs[-1]['model_params']
            assert (params['gen_text'], params['ref_text']) == (
                'Whole voice', 'zz said'), params
            assert 'ref_audio' in params, params
    finally:
        ui.run_on_main(restore)
        sql.execute("DELETE FROM voices WHERE name = ?", (VOICE,))
        ids = sql.get_results("SELECT id FROM contexts WHERE id > ?",
                              (max_context,), return_type='list')
        for cid in ids:
            sql.execute("DELETE FROM contexts_messages WHERE context_id = ?",
                        (cid,))
            sql.execute("DELETE FROM contexts WHERE id = ?", (cid,))
        ui.run_on_main(voices.load)
