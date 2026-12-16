"""Tests of the settings of a Codex member, in the workflow editor and in
the chat bar."""
import shutil
import tempfile

from gui.tests import _load_mirror
from utils import sql

_wf = _load_mirror('plugins.workflows.widgets.workflow_settings')
_chat = _load_mirror('plugins.workflows.pages.chat')
S = 'Plugins/codex/Codex settings'


def test_member_settings(main, ui):
    folder = tempfile.mkdtemp(prefix='ap_codex_wd_')
    try:
        _, row_id, settings = _wf._open_member(
            main, ui, 'codex', 'CodexSettings')
        working, options, tabs = settings.widgets

        def wait_saved(key, value):
            _wf._wait_saved(ui, row_id, '1', key, value)

        with ui.feature(S):
            assert list(tabs.pages) == ['Messages', 'Tools'], tabs.pages

        with ui.feature(f'{S}/working dir'):
            picker = working.working_dir_wgt
            assert ui.run_on_main(picker.get_value) == '{{ cwd }}'
            _wf._type(ui, picker.path_input, folder)
            wait_saved('working_dir', folder)

        with ui.feature(f'{S}/options'):
            assert ui.run_on_main(lambda: (
                options.force_subscription_wgt.get_value(),
                options.share_session_wgt.get_value())) == (True, False)
            ui.click_widget(options.force_subscription_wgt)
            wait_saved('chat.force_subscription', False)
            ui.click_widget(options.share_session_wgt)
            wait_saved('chat.share_session', True)

        with ui.feature(f'{S}/messages tab'):
            messages = _tab(ui, tabs, 'Messages')
            assert ui.run_on_main(lambda: (
                messages.codex_model_wgt.get_value(),
                messages.effort_tgl.isChecked(),
                messages.approval_policy_wgt.get_value(),
                messages.sandbox_wgt.get_value())) == (
                '', False, 'on-request', 'workspace-write'), (
                "The message defaults")
            assert ui.run_on_main(lambda: (
                _items(messages.approval_policy_wgt),
                _items(messages.sandbox_wgt))) == (
                ['untrusted', 'on-request', 'never'],
                ['read-only', 'workspace-write', 'danger-full-access'])
            model = messages.codex_model_wgt
            models = sql.get_results("""
                SELECT name, json_extract(config, '$._model_name')
                FROM models WHERE kind = 'CHAT' AND api_id IN (
                    SELECT id FROM apis WHERE lower(name) = 'openai'
                ) ORDER BY name""")
            assert ui.run_on_main(lambda: _items(model)) == [
                'Default', *(name for name, _ in models)]
            name, model_id = models[0]
            _wf._choose(ui, model, name)
            wait_saved('chat.codex_model', model_id)
            ui.click_widget(messages.effort_tgl)
            wait_saved('chat.effort', 'medium')
            _wf._choose(ui, messages.sandbox_wgt, 'read-only')
            wait_saved('chat.sandbox', 'read-only')
            _wf._choose(ui, messages.approval_policy_wgt, 'never')
            wait_saved('chat.approval_policy', 'never')
            _wf._type(ui, messages.sys_msg_wgt.widget, 'zz system')
            wait_saved('chat.sys_msg', 'zz system')

        with ui.feature(f'{S}/tools tab'):
            tools = _tab(ui, tabs, 'Tools')
            assert type(tools).__name__ == 'AgentTools'
            assert ui.run_on_main(tools.isVisible), (
                "The app tools aren't shown")
    finally:
        _wf._remove_rows(main, ui, tables=('entities',))
        shutil.rmtree(folder, ignore_errors=True)


def test_chat_bar(main, ui):
    member = _chat._member('2', 'codex', name='ZZ Codex')
    chat, context_id = _chat._show_chat(
        main, ui, _chat._workflow(_chat.USER, member))
    bar = chat.member_bar
    try:
        with ui.feature(f'{S}/chat bar'):
            _chat._set_editor(ui, chat, False)
            ui.wait_until(
                lambda: bar.isVisible() and hasattr(bar, 'approval_policy_wgt'),
                message="Hiding the editor didn't show the chat bar")
            shown = ui.run_on_main(
                lambda: [bar.param_key(p) for p in bar.schema])
            assert shown == ['codex_model', 'approval_policy', 'effort'], (
                f"The chat bar shows {shown}")
            _wf._choose(ui, bar.approval_policy_wgt, 'untrusted')
            ui.wait_until(
                lambda: _saved(context_id).get('chat.approval_policy')
                == 'untrusted', timeout=5,
                message="Picking an approval in the chat bar wasn't saved")
    finally:
        _chat._set_editor(ui, chat, True)
        _chat._drop_chats(main, ui, context_id)


def _saved(context_id):
    """The saved config of the chat's Codex member."""
    config = sql.get_scalar("SELECT config FROM contexts WHERE id = ?",
                            (context_id,), load_json=True)
    return next(m['config'] for m in config['members'] if m['id'] == '2')


def _tab(ui, tabs, name):
    page = tabs.pages[name]
    ui.click_tab(tabs.content, ui.run_on_main(
        lambda: tabs.content.tabText(tabs.content.indexOf(page))))
    ui.wait_until(lambda: tabs.content.currentWidget() is page,
                  message=f"The {name} tab didn't open")
    return page


def _items(combo):
    return [combo.itemText(i) for i in range(combo.count())]
