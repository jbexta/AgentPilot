"""Tests of the settings of a Claude Code member, in the workflow editor
and in the chat bar."""
import shutil
import tempfile

from gui.tests import _load_mirror
from utils import sql

_wf = _load_mirror('plugins.workflows.widgets.workflow_settings')
_chat = _load_mirror('plugins.workflows.pages.chat')
S = 'Plugins/claude_code/Claude Code settings'
MODES = ['default', 'acceptEdits', 'plan', 'bypassPermissions', 'dontAsk',
         'auto']


def test_member_settings(main, ui):
    folder = tempfile.mkdtemp(prefix='ap_cc_wd_')
    try:
        _, row_id, settings = _wf._open_member(
            main, ui, 'claude_code', 'ClaudeCodeSettings')
        working, options, tabs = settings.widgets

        def wait_saved(key, value):
            _wf._wait_saved(ui, row_id, '1', key, value)

        with ui.feature(S):
            assert list(tabs.pages) == [
                'Messages', 'Tools', 'Hooks', 'Voice'], tabs.pages

        with ui.feature(f'{S}/working dir'):
            picker = working.working_dir_wgt
            assert ui.run_on_main(picker.get_value) == '{{ cwd }}'
            _wf._type(ui, picker.path_input, folder)
            wait_saved('working_dir', folder)

        with ui.feature(f'{S}/options'):
            assert ui.run_on_main(lambda: [
                options.force_subscription_wgt.get_value(),
                options.strict_mcp_wgt.get_value(),
                options.share_session_wgt.get_value()]) == [
                True, False, False], "The options' defaults changed"
            ui.click_widget(options.strict_mcp_wgt)
            wait_saved('chat.strict_mcp', True)
            ui.click_widget(options.force_subscription_wgt)
            wait_saved('chat.force_subscription', False)

        with ui.feature(f'{S}/messages tab'):
            messages = _tab(ui, tabs, 'Messages')
            models = ui.run_on_main(lambda: _items(messages.claude_model_wgt))
            assert models[0] == 'Default', f"The models are {models}"
            assert ui.run_on_main(
                lambda: _items(messages.permission_mode_wgt)) == MODES
            toggles = ('max_turns', 'effort', 'max_budget')
            assert ui.run_on_main(lambda: [
                getattr(messages, f'{key}_tgl').isChecked()
                for key in toggles]) == [False] * 3, (
                "Max turns, effort or budget is on by default")
            assert ui.run_on_main(lambda: (
                messages.sys_msg_mode_wgt.get_value(),
                messages.verbatim_prompts_wgt.get_value())) == (
                'APPEND', False)
            ui.click_widget(messages.max_turns_tgl)
            wait_saved('chat.max_turns', 7)
            ui.click_widget(messages.effort_tgl)
            wait_saved('chat.effort', 'high')
            ui.click_widget(messages.max_budget_tgl)
            wait_saved('chat.max_budget', 1.0)
            _wf._choose(ui, messages.permission_mode_wgt, 'plan')
            wait_saved('chat.permission_mode', 'plan')
            _wf._choose(ui, messages.sys_msg_mode_wgt, 'REPLACE')
            wait_saved('chat.sys_msg_mode', 'REPLACE')
            _wf._type(ui, messages.sys_msg_wgt.widget, 'zz system')
            wait_saved('chat.sys_msg', 'zz system')

        with ui.feature(f'{S}/tools tab'):
            tools = _tab(ui, tabs, 'Tools')
            builtin, app_tools = tools.widgets
            names = ('bash', 'read', 'write', 'edit', 'glob', 'grep',
                     'agent', 'webfetch', 'websearch')
            assert ui.run_on_main(lambda: [
                getattr(builtin, f'{n}_wgt').get_value() for n in names]) == (
                [True] * 6 + [False] * 3), "The built-in tool defaults"
            ui.click_widget(builtin.websearch_wgt)
            wait_saved('builtin_tools.websearch', True)
            assert type(app_tools).__name__ == 'AgentTools'
            assert ui.run_on_main(app_tools.isVisible), (
                "The app tools aren't shown")

        with ui.feature(f'{S}/hooks tab'):
            hooks = _tab(ui, tabs, 'Hooks')
            ui.click_widget(hooks.tree_buttons.inner_widget.btn_add)
            ui.wait_until(lambda: hooks.tree.topLevelItemCount() == 1,
                          message="Add didn't add a hook")

            def cell(column):
                return hooks.tree.itemWidget(hooks.tree.topLevelItem(0),
                                             column)
            ui.wait_until(lambda: cell(1) is not None,
                          message="A PreToolUse hook has no matcher")
            saved = ui.wait_until(
                lambda: _wf._saved_member(row_id, '1').get('hooks.data'),
                timeout=5, message="The new hook wasn't saved")
            assert [(r['event'], r['matcher']) for r in saved] == [
                ('PreToolUse', 'All')], saved
            _wf._choose(ui, ui.run_on_main(lambda: cell(0)), 'Stop')
            ui.wait_until(lambda: cell(1) is None,
                          message="A Stop hook shows a matcher")
            ui.wait_until(
                lambda: [r['event'] for r in _wf._saved_member(
                    row_id, '1').get('hooks.data')] == ['Stop'],
                timeout=5, message="The hook's event wasn't saved")

        with ui.feature(f'{S}/voice tab'):
            voice = _tab(ui, tabs, 'Voice')
            ui.wait_until(voice.model_wgt.isVisible,
                          message="The voice model isn't shown")
            assert voice.schema[0]['model_kind'] == 'AUDIO'
    finally:
        _wf._remove_rows(main, ui, tables=('entities',))
        shutil.rmtree(folder, ignore_errors=True)


def test_chat_bar(main, ui):
    member = _chat._member('2', 'claude_code', name='ZZ Claude')
    chat, context_id = _chat._show_chat(
        main, ui, _chat._workflow(_chat.USER, member))
    try:
        with ui.feature(f'{S}/chat bar'):
            _bar_test(ui, chat, context_id,
                      ['claude_model', 'permission_mode', 'effort'],
                      'permission_mode', 'plan')
    finally:
        _chat._set_editor(ui, chat, True)
        _chat._drop_chats(main, ui, context_id)


def _bar_test(ui, chat, context_id, keys, key, value):
    """The chat bar shows the member's ``keys``, and picking ``value`` for
    ``key`` in it saves it to the member."""
    bar = chat.member_bar
    _chat._set_editor(ui, chat, False)
    ui.wait_until(lambda: bar.isVisible() and hasattr(bar, f'{key}_wgt'),
                  message="Hiding the editor didn't show the chat bar")
    shown = ui.run_on_main(lambda: [bar.param_key(p) for p in bar.schema])
    assert shown == keys, f"The chat bar shows {shown}"
    _wf._choose(ui, getattr(bar, f'{key}_wgt'), value)

    def saved():
        config = sql.get_scalar(
            "SELECT config FROM contexts WHERE id = ?", (context_id,),
            load_json=True)
        return next(m['config'] for m in config['members']
                    if m['id'] == '2').get(f'chat.{key}')
    ui.wait_until(lambda: saved() == value, timeout=5,
                  message=f"Picking {value!r} in the chat bar wasn't saved")


def _tab(ui, tabs, name):
    page = tabs.pages[name]
    ui.click_tab(tabs.content, ui.run_on_main(
        lambda: tabs.content.tabText(tabs.content.indexOf(page))))
    ui.wait_until(lambda: tabs.content.currentWidget() is page,
                  message=f"The {name} tab didn't open")
    return page


def _items(combo):
    return [combo.itemText(i) for i in range(combo.count())]
