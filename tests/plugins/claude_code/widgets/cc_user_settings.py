"""Tests of the settings.json tabs of the Claude page, and of the editor
bundling them. They edit a temp home's files, never the user's own."""
import shutil

from gui.tests import _load_mirror, scratch_window

_claude = _load_mirror('plugins.claude_code.pages.claude')
_wf = _load_mirror('plugins.workflows.widgets.workflow_settings')
P = 'Plugins/claude_code/Claude page'
read, write, tab = _claude.read, _claude.write, _claude.tab
rows, add_row, delete_row = _claude.rows, _claude.add_row, _claude.delete_row


def test_general(main, ui):
    page = _claude.open_page(main, ui)
    with _claude.fake_home(page, ui) as home:
        path = home / '.claude' / 'settings.json'
        write(path, {'model': 'zz-model', 'theme': 'light',
                     'cleanupPeriodDays': 9, 'zzOther': {'keep': 1}})
        general = tab(ui, page, 'General')

        def wait_file(check, message):
            ui.wait_until(lambda: check(read(path)), timeout=5,
                          message=message)

        with ui.feature(f'{P}/General tab'):
            assert ui.run_on_main(lambda: (
                general.model_wgt.get_value(), general.theme_wgt.get_value(),
                general.cleanupPeriodDays_tgl.isChecked(),
                general.cleanupPeriodDays_wgt.get_value())) == (
                'zz-model', 'light', True, 9), "The file wasn't loaded"
            _claude.type_into(ui, general.model_wgt.widget, 'zz-new')
            wait_file(lambda d: d.get('model') == 'zz-new',
                      "The model wasn't written")
            data = read(path)
            assert (data['zzOther'], data['theme'],
                    data['cleanupPeriodDays']) == ({'keep': 1}, 'light', 9), (
                f"Saving lost other values: {data}")
            ui.click_widget(general.alwaysThinkingEnabled_wgt)
            wait_file(lambda d: d.get('alwaysThinkingEnabled') is True,
                      "Always thinking wasn't written")
            write(path, {**read(path), 'model': 'zz-external'})
            tab(ui, page, 'General')
            ui.wait_until(
                lambda: general.model_wgt.get_value() == 'zz-external',
                message="Loading the tab didn't re-read the file")

        with ui.feature(f'{P}/General tab/blank and switched off values'):
            ui.click_widget(general.model_wgt.widget)
            ui.hotkey('ctrl', 'a')
            ui.press('backspace')
            wait_file(lambda d: 'model' not in d and d.get('theme'),
                      "A blank model wasn't removed")
            ui.click_widget(general.cleanupPeriodDays_tgl)
            wait_file(lambda d: 'cleanupPeriodDays' not in d,
                      "Switching off the cleanup period didn't remove it")

        with ui.feature(f'{P}/General tab/invalid file'):
            path.write_text('{not json')
            tab(ui, page, 'General')
            ui.wait_until(
                lambda: (general.model_wgt.get_value(),
                         general.theme_wgt.get_value()) == ('', 'dark'),
                message="An invalid file didn't load as empty")
            _claude.type_into(ui, general.model_wgt.widget, 'zz-fixed')
            wait_file(lambda d: d.get('model') == 'zz-fixed',
                      "The invalid file wasn't replaced")
            path.unlink()
            tab(ui, page, 'General')
            ui.wait_until(lambda: general.model_wgt.get_value() == '',
                          message="A missing file didn't load as empty")

        with ui.feature(f'{P}/General tab/save failure'):
            shutil.rmtree(path.parent)
            path.parent.write_text('')
            try:
                _claude.type_into(ui, general.model_wgt.widget, 'zz-fail')
                ui.wait_until(
                    lambda: any(f'Failed to write {path}' in text
                                for text in _claude.notifications(main)),
                    timeout=5, message="A failed save showed no warning")
            finally:
                path.parent.unlink()


def test_permissions(main, ui):
    page = _claude.open_page(main, ui)
    with _claude.fake_home(page, ui) as home:
        path = home / '.claude' / 'settings.json'
        write(path, {'permissions': {
            'allow': ['Bash(ls)'], 'deny': ['Read(.env)'],
            'defaultMode': 'plan'}, 'zzOther': 1})
        scalars, lists = tab(ui, page, 'Permissions').widgets

        def permissions():
            return read(path).get('permissions')

        with ui.feature(f'{P}/Permissions tab'):
            assert ui.run_on_main(scalars.defaultMode_wgt.get_value) == 'plan'
            assert rows(ui, lists) == [
                {'kind': 'allow', 'pattern': 'Bash(ls)'},
                {'kind': 'deny', 'pattern': 'Read(.env)'}], rows(ui, lists)
            add_row(ui, lists, 1, 'Bash(git *)')
            ui.wait_until(
                lambda: (permissions() or {}).get('allow') == [
                    'Bash(ls)', 'Bash(git *)'],
                timeout=5, message="The new allow pattern wasn't written")
            _wf._choose(ui, scalars.defaultMode_wgt, 'acceptEdits')
            ui.wait_until(
                lambda: (permissions() or {}).get('defaultMode')
                == 'acceptEdits', timeout=5,
                message="The default mode wasn't written")
            delete_row(ui, lists, 1, 1)
            ui.wait_until(lambda: 'deny' not in (permissions() or {}),
                          timeout=5, message="Deleting the deny row kept it")
            data = read(path)
            assert data['permissions']['allow'] == [
                'Bash(ls)', 'Bash(git *)'] and data['zzOther'] == 1, data
            add_row(ui, lists, 1, '')
            assert read(path)['permissions'] == data['permissions'], (
                "A row without a pattern was written")
            emptied = {'permissions': {'allow': ['zz']}, 'zz': 1}
            ui.run_on_main(lambda: lists.write_rows_to_file(
                emptied, [{'kind': 'allow', 'pattern': '  '}]))
            assert emptied == {'zz': 1}, (
                f"An empty permissions was kept: {emptied}")


def test_hooks(main, ui):
    page = _claude.open_page(main, ui)
    with _claude.fake_home(page, ui) as home:
        path = home / '.claude' / 'settings.json'
        write(path, {'hooks': {'PostToolUse': [{'matcher': 'Write', 'hooks': [
            {'type': 'command', 'command': 'zz fmt'},
            {'type': 'prompt', 'prompt': 'zz check'}]}]}})
        hooks = tab(ui, page, 'Hooks')

        with ui.feature(f'{P}/Hooks tab'):
            assert rows(ui, hooks) == [{
                'event': 'PostToolUse', 'matcher': 'Write',
                'command': 'zz fmt'}], rows(ui, hooks)
            add_row(ui, hooks, 2, 'zz notify')
            expected = {('PostToolUse', 'Write'): ['zz fmt'],
                        ('PreToolUse', None): ['zz notify']}
            ui.wait_until(lambda: _commands(path) == expected, timeout=5,
                          message="The new hook wasn't written by event "
                                  "and matcher")
            add_row(ui, hooks, 2, '')
            assert _commands(path) == expected, (
                "A row without a command was written")
            for index in (2, 1, 0):
                delete_row(ui, hooks, index, 2)
            ui.wait_until(lambda: 'hooks' not in read(path), timeout=5,
                          message="Deleting every hook kept `hooks`")


def _commands(path):
    """The shell commands of a settings file's hooks, by event and
    matcher."""
    return {
        (event, entry.get('matcher')): [
            hook['command'] for hook in entry['hooks']
            if hook.get('type') == 'command']
        for event, entries in read(path).get('hooks', {}).items()
        for entry in entries
    }


def test_advanced(main, ui):
    page = _claude.open_page(main, ui)
    with _claude.fake_home(page, ui) as home:
        path = home / '.claude' / 'settings.json'
        status_line = {'type': 'command', 'command': 'zz status',
                       'padding': 2}
        write(path, {'enabledMcpjsonServers': ['zz-a'],
                     'disabledMcpjsonServers': ['zz-b'],
                     'statusLine': status_line})
        scalars, servers = tab(ui, page, 'MCP & Advanced').widgets

        with ui.feature(f'{P}/MCP & Advanced tab'):
            assert ui.run_on_main(lambda: (
                scalars.statusLine_type_wgt.get_value(),
                scalars.statusLine_command_wgt.get_value(),
                scalars.statusLine_padding_tgl.isChecked(),
                scalars.statusLine_padding_wgt.get_value())) == (
                'command', 'zz status', True, 2), "The file wasn't loaded"
            assert rows(ui, servers) == [
                {'state': 'enabled', 'name': 'zz-a'},
                {'state': 'disabled', 'name': 'zz-b'}], rows(ui, servers)
            _claude.type_into(ui, scalars.apiKeyHelper_wgt.widget,
                              '/zz/key.sh')
            ui.wait_until(lambda: read(path).get('apiKeyHelper')
                          == '/zz/key.sh', timeout=5,
                          message="The API key helper wasn't written")
            data = read(path)
            assert data['statusLine'] == status_line, data
            assert 'forceLoginMethod' not in data, (
                "A blank login method was written")
            ui.click_widget(scalars.enableAllProjectMcpServers_wgt)
            ui.wait_until(
                lambda: read(path).get('enableAllProjectMcpServers') is True,
                timeout=5, message="Enabling all MCP servers wasn't written")
            add_row(ui, servers, 1, 'zz-c')
            ui.wait_until(
                lambda: read(path).get('enabledMcpjsonServers') == [
                    'zz-a', 'zz-c'],
                timeout=5, message="The new MCP server wasn't written")
            delete_row(ui, servers, 1, 1)
            ui.wait_until(
                lambda: 'disabledMcpjsonServers' not in read(path),
                timeout=5, message="Deleting the disabled server kept it")


def test_settings_editor(main, ui):
    page = _claude.open_page(main, ui)
    editor_class = _claude.settings_module(page).CC_User_Settings

    def build(window):
        editor = editor_class(parent=window)
        editor.build_schema()
        editor.load()
        return editor

    with _claude.fake_home(page, ui) as home:
        path = home / '.claude' / 'settings.json'
        write(path, {'model': 'zz-editor', 'zzOther': 1})
        with scratch_window(main, build) as editor:
            with ui.feature('Plugins/claude_code/Claude settings editor'):
                assert list(editor.pages) == [
                    'General', 'Permissions', 'Hooks', 'MCP & Advanced']
                general = tab(ui, editor, 'General')
                ui.wait_until(
                    lambda: general.model_wgt.get_value() == 'zz-editor',
                    message="The editor didn't load the user's settings")
                _claude.type_into(ui, general.model_wgt.widget, 'zz-edited')
                ui.wait_until(
                    lambda: read(path).get('model') == 'zz-edited',
                    timeout=5, message="The editor didn't write the user's "
                                       "settings.json")
                assert read(path)['zzOther'] == 1
