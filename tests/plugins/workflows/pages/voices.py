from gui import system
from gui.tests import _load_mirror
from plugins.workflows.pages.voices import SEED_VOICE_MODELS
from utils import sql

h = _load_mirror('plugins.workflows.pages.__init__')
VOICE = 'ZZ_voice'
DEFAULT_TEXT = 'This is a preview of my cloned voice.'


def test_voice_settings(main, ui):
    page = h.open_page(main, ui, 'voices')
    settings = page.config_widget
    voices = system.manager.voices
    calls = []
    state = {'error': None}

    async def generate_async(voice_name, text, voice_config=None):
        calls.append((voice_name, text))
        if state['error']:
            raise RuntimeError(state['error'])
        return None

    voices.generate_async = generate_async
    try:
        _clean_up(ui, page)
        with ui.feature('Plugins/workflows/Pages/Voices'):
            h.add_item(page, ui, VOICE)
            ui.wait_until(lambda: page.get_selected_item_id() == _id(),
                          message="Add didn't add and select the voice")
            ui.wait_until(lambda: all(w.isVisible() for w in (
                settings.model_wgt, settings.reference_audio_wgt,
                settings.reference_text_wgt, settings.preview_text_wgt)),
                message="The voice's settings aren't shown")

        with ui.feature('Plugins/workflows/Pages/Voices/voice settings'):
            h.type_into(ui, settings.reference_text_wgt, 'zz reference')
            h.type_into(ui, settings.preview_text_wgt, 'zz preview')
            ui.wait_until(lambda: (_config().get('reference_text'),
                                   _config().get('preview_text'))
                          == ('zz reference', 'zz preview'), timeout=5,
                          message="The voice's settings didn't save")

        with ui.feature('Plugins/workflows/Pages/Voices/preview'):
            h.type_into(ui, settings.preview_text_wgt, 'zz preview')
            ui.click_widget(settings.preview_wgt)
            ui.wait_until(lambda: calls == [(VOICE, 'zz preview')],
                          message="Preview didn't generate the preview text")

        with ui.feature('Plugins/workflows/Pages/Voices/preview/default text'):
            h.type_into(ui, settings.preview_text_wgt, '')
            ui.click_widget(settings.preview_wgt)
            ui.wait_until(lambda: calls[-1:] == [(VOICE, DEFAULT_TEXT)],
                          message="An empty preview text didn't use the default")

        with ui.feature('Plugins/workflows/Pages/Voices/preview/error'):
            state['error'] = 'zz voice failure'
            h.clear_notifications(main, ui)
            ui.click_widget(settings.preview_wgt)
            h.wait_notified(main, ui, 'zz voice failure')
    finally:
        del voices.generate_async
        _clean_up(ui, page)


def test_sync_voice_models(main, ui):
    page = h.open_page(main, ui, 'voices')
    providers = system.manager.providers
    synced = []
    loaded = set(SEED_VOICE_MODELS)

    class FakeProvider:
        def __init__(self, name):
            self.name = name

        async def sync_models(self, model_names, default_kind):
            synced.append((self.name, model_names, default_kind))

    providers.get = lambda name, default=None: (
        FakeProvider(name) if name in loaded else default)
    try:
        with ui.feature('Plugins/workflows/Pages/Voices/sync voice models'):
            h.clear_notifications(main, ui)
            ui.click_widget(page.tree_buttons.inner_widget.btn_sync_voice_models)
            h.wait_notified(main, ui, 'Voice models synced')
            assert synced == [(name, models, 'AUDIO')
                              for name, models in SEED_VOICE_MODELS.items()], (
                f"Synced {synced}")

        with ui.feature('Plugins/workflows/Pages/Voices/sync voice models/missing provider'):
            synced.clear()
            skipped, *loaded_names = SEED_VOICE_MODELS
            loaded.discard(skipped)
            h.clear_notifications(main, ui)
            ui.click_widget(page.tree_buttons.inner_widget.btn_sync_voice_models)
            h.wait_notified(main, ui, 'Voice models synced')
            assert [name for name, *_ in synced] == loaded_names, (
                f"Synced {synced} with {skipped!r} missing")
    finally:
        del providers.get


def _id():
    return sql.get_scalar("SELECT id FROM voices WHERE name = ?", (VOICE,))


def _config():
    return sql.get_scalar("SELECT config FROM voices WHERE name = ?", (VOICE,),
                          load_json=True) or {}


def _clean_up(ui, page):
    ui.dismiss_modals()
    sql.execute("DELETE FROM voices WHERE name = ?", (VOICE,))
    ui.run_on_main(page.load)
