"""Tests of the Claude settings page, and the helpers the tests of its
settings tabs share, loaded with
``gui.tests._load_mirror('plugins.claude_code.pages.claude')``.

Everything the page reads or writes under ``~`` goes to a temp home
instead (see ``fake_home``), so the user's own Claude Code files are
never touched."""
import json
import os
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtWidgets import QMessageBox

from gui.tests import _load_mirror
from utils import sql

P = 'Plugins/claude_code/Claude page'
# Sorts before every other project, so the Project scope starts on it.
PROJECT = '!ZZ cc project'
TABS = ['Import', 'Defaults', 'CLAUDE.md', 'Memory', 'General',
        'Permissions', 'Hooks', 'MCP & Advanced']

_pages = _load_mirror('plugins.workflows.pages.__init__')
_member_tests = _load_mirror('plugins.claude_code.members.conversation'
                             '.claude_code')


def Scaffolded_Test(self, main, ui):
    with fake_home(self, ui):
        with ui.feature(P):
            assert list(self.pages) == TABS, f"The tabs are {list(self.pages)}"
            scopes = ui.run_on_main(lambda: [
                self.scope_bar.scope_combo.itemText(i)
                for i in range(self.scope_bar.scope_combo.count())])
            assert scopes == ['User (global)', 'Project', 'Project (local)']
        _load_mirror('gui.widgets.config_tabs').Scaffolded_Test(
            self, main, ui)


def test_scope(main, ui):
    page = open_page(main, ui)
    bar = page.scope_bar
    with fake_home(page, ui) as home, project(home) as folder:
        user_file = home / '.claude' / 'settings.json'
        project_file = folder / '.claude' / 'settings.json'
        local_file = folder / '.claude' / 'settings.local.json'
        write(user_file, {'model': 'zz-user'})
        write(project_file, {'model': 'zz-project'})
        write(local_file, {'model': 'zz-local'})
        general = tab(ui, page, 'General')

        def shows(path, model):
            ui.wait_until(
                lambda: bar.path_lbl.text() == str(path)
                and general.model_wgt.get_value() == model,
                message=f"The page doesn't show {path} with {model!r}")

        with ui.feature(f'{P}/scope/project'):
            scope(ui, page, 'Project', PROJECT)
            shows(project_file, 'zz-project')
            projects = ui.run_on_main(lambda: [
                bar.project_combo.itemText(i)
                for i in range(bar.project_combo.count())])
            assert PROJECT in projects, f"The projects are {projects}"

        with ui.feature(f'{P}/scope/project local'):
            scope(ui, page, 'Project (local)', PROJECT)
            shows(local_file, 'zz-local')

        with ui.feature(f'{P}/scope/user'):
            scope(ui, page, 'User (global)')
            shows(user_file, 'zz-user')
            assert not ui.run_on_main(bar.project_combo.isVisible), (
                "The user scope shows the project list")

        with ui.feature(f'{P}/scope'):
            scope(ui, page, 'Project', PROJECT)
            shows(project_file, 'zz-project')
            type_into(ui, general.model_wgt.widget, 'zz-edited')
            ui.wait_until(lambda: read(project_file).get('model') == 'zz-edited',
                          timeout=5, message="The edit wasn't written to the "
                                             "project's settings.json")
            assert read(user_file) == {'model': 'zz-user'}, (
                "Editing the project scope changed the user's file")


def test_claude_md_and_memory(main, ui):
    page = open_page(main, ui)
    mod = page_module(page)
    with fake_home(page, ui) as home, project(home) as folder:
        user_md = home / '.claude' / 'CLAUDE.md'
        nested_md = folder / '.claude' / 'CLAUDE.md'
        local_md = folder / 'CLAUDE.local.md'

        with ui.feature(f'{P}/CLAUDE.md tab/no folder'):
            tree = tab(ui, page, 'CLAUDE.md')
            ui.wait_until(
                lambda: str(tree.root_directory) == str(home / '.claude'),
                message="The tab isn't at the user's .claude folder")
            assert (home / '.claude').is_dir(), (
                "The user's missing .claude folder wasn't made")

        for path in (user_md, nested_md, local_md):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('zz')

        with ui.feature(f'{P}/CLAUDE.md tab'):
            tree = tab(ui, page, 'CLAUDE.md')
            _shows_file(ui, tree, home / '.claude', user_md)
            scope(ui, page, 'Project', PROJECT)
            _shows_file(ui, tree, folder, nested_md)
            scope(ui, page, 'Project (local)', PROJECT)
            _shows_file(ui, tree, folder, local_md)
            (folder / 'CLAUDE.md').write_text('zz')
            root, found = mod.claude_md_location('project', str(folder))
            assert (str(root), str(found)) == (
                str(folder), str(folder / 'CLAUDE.md')), (
                "The project's own CLAUDE.md isn't preferred")
            root, found = mod.claude_md_location('project', str(home / 'zz'))
            assert (str(root), found) == (str(home / 'zz'), None)
            scope(ui, page, 'User (global)')

        memory_dir = (home / '.claude' / 'projects'
                      / mod.project_key_for_directory(str(folder))
                      / 'memory')
        index = memory_dir / 'MEMORY.md'
        note = memory_dir / 'zz-note.md'
        with ui.feature(f'{P}/Memory tab'):
            memory = tab(ui, page, 'Memory')
            splitter, tree = memory.splitter, memory.tree
            ui.wait_until(lambda: not splitter.isVisible()
                          and memory.notice.isVisible(),
                          message="The user scope shows a memory folder, or "
                                  "no notice")
            scope(ui, page, 'Project', PROJECT)
            ui.wait_until(
                lambda: splitter.isVisible()
                and str(memory.memory_dir) == str(memory_dir)
                and tree.topLevelItemCount() == 0,
                message="A project without memory isn't shown empty")
            memory_dir.mkdir(parents=True)
            index.write_text('- [Zz title](zz-note.md) — old\n')
            note.write_text('---\nname: zz-note\ndescription: old\n'
                            'metadata:\n  type: user\n---\n\nzz body\n')
            ui.wait_until(
                lambda: _memory_rows(tree) == [
                    ['MEMORY.md', ''], ['zz-note', 'user']],
                message=f"The memory files aren't listed, index first: "
                        f"{ui.run_on_main(lambda: _memory_rows(tree))}")

        with ui.feature(f'{P}/Memory tab/editing'):
            fields = memory.config_widget
            ui.click_tree_item_cell(tree, 1, 0)
            ui.wait_until(
                lambda: fields.isVisible()
                and fields.get_config().get('name') == 'zz-note',
                message="Selecting a memory didn't show its fields")
            type_into(ui, fields.description_wgt, 'zz new')
            ui.wait_until(
                lambda: index.read_text()
                == '- [Zz title](zz-note.md) — zz new\n',
                message=f"The index line wasn't updated keeping its "
                        f"title: {index.read_text()!r}")
            meta, body = mod.split_frontmatter(note.read_text())
            assert (meta.get('description'), meta.get('metadata'),
                    body.strip()) == ('zz new', {'type': 'user'}, 'zz body'), (
                note.read_text())

        with ui.feature(f'{P}/Memory tab/add and delete'):
            ui.click_widget(memory.tree_buttons.inner_widget.btn_add)
            ui.wait_for_modal()
            ui.type_text('Zz Added')
            ui.press('enter')
            added = memory_dir / 'zz-added.md'
            ui.wait_until(
                lambda: added.exists()
                and memory.selected_path() == added,
                message="Adding a memory didn't make and select its file")
            assert '- [zz-added](zz-added.md) — \n' in index.read_text(), (
                index.read_text())
            ui.click_widget(memory.tree_buttons.inner_widget.btn_delete)
            ui.confirm(QMessageBox.Yes)
            ui.wait_until(lambda: not added.exists()
                          and tree.topLevelItemCount() == 2,
                          message="Deleting a memory didn't remove it")
            assert 'zz-added' not in index.read_text(), index.read_text()
            scope(ui, page, 'User (global)')
            ui.wait_until(lambda: not splitter.isVisible(),
                          message="Going back to the user scope kept the "
                                  "memory folder")


def _memory_rows(tree):
    return [[tree.topLevelItem(i).text(c) for c in range(2)]
            for i in range(tree.topLevelItemCount())]


def test_import(main, ui):
    page = open_page(main, ui)
    mod = page_module(page)
    with fake_home(page, ui) as home:
        cwd = str(home / 'zz_import_proj')
        logs = home / '.claude' / 'projects' / 'zz-proj'
        logs.mkdir(parents=True)
        long_text = 'Second zz chat ' + 'y' * 90
        _jsonl(logs / 'a.jsonl', [
            {'type': 'permission-mode', 'permissionMode': 'default',
             'sessionId': 'zz-s1'},
            _line(cwd, 'zz-s1', 1, 'user', 'Fix the zz bug',
                  slug='fix-zz-bug'),
            _line(cwd, 'zz-s1', 2, 'user',
                  '<command-name>/clear</command-name>', parent=1),
            _line(cwd, 'zz-s1', 3, 'assistant', [
                {'type': 'thinking', 'thinking': 'Think zz'},
                {'type': 'thinking', 'thinking': ' '},
                {'type': 'text', 'text': 'On it'},
                {'type': 'tool_use', 'id': 'zz-t1', 'name': 'Write',
                 'input': {'file_path': '/zz/a.py', 'content': 'new'}},
            ], parent=2),
            _line(cwd, 'zz-s1', 4, 'user', [
                {'type': 'tool_result', 'tool_use_id': 'zz-t1',
                 'content': 'Written'},
            ], parent=3,
                toolUseResult={'type': 'update', 'originalFile': 'old'}),
            _line(cwd, 'zz-s1', 5, 'assistant', 'Subagent zz', parent=4,
                  isSidechain=True),
            _line(cwd, 'zz-s1', 6, 'user', '   ', parent=4),
        ], extra='{not json')
        _jsonl(logs / 'b.jsonl', [
            _line(cwd, 'zz-s2', 7, 'user', 'Continue zz', parent=4,
                  minute=10),
            _line(cwd, 'zz-s2', 8, 'assistant', 'Done zz', parent=7,
                  minute=11),
        ])
        _jsonl(logs / 'c.jsonl', [
            _line(cwd, 'zz-s4', 9, 'user', long_text, minute=20),
            _line(cwd, 'zz-s4', 10, 'assistant',
                  [{'type': 'text', 'text': 'Ok zz'}], parent=9, minute=21),
        ])
        _jsonl(logs / 'd.jsonl', [
            {'type': 'user', 'uuid': 'zz-cc-11', 'sessionId': 'zz-s5',
             'message': {'role': 'user', 'content': 'zz without cwd'}},
        ])
        importer = tab(ui, page, 'Import')
        try:
            _import_steps(main, ui, importer, mod, cwd, logs, long_text)
        finally:
            ui.dismiss_modals()
            _drop_projects(cwd)


def _import_steps(main, ui, importer, mod, cwd, logs, long_text):
    skipped = ' 1 file(s) had no cwd and were skipped.'

    with ui.feature(f'{P}/Import tab/import'):
        status = _import(ui, importer)
        assert status == (
            "2 new chat(s), 0 updated with 9 new message(s) across "
            "1 project(s). 0 already up-to-date." + skipped), status
        project_id = sql.get_scalar(
            "SELECT id FROM projects "
            "WHERE json_extract(config, '$.working_dir') = ?", (cwd,))
        assert project_id, "No project was made for the working dir"
        assert sql.get_scalar("SELECT name FROM projects WHERE id = ?",
                              (project_id,)) == 'zz_import_proj'
        chats = _chats(project_id)
        assert len(chats) == 2, f"The project's chats are {chats}"
        first, second = (chat_id for chat_id, _ in chats)

    with ui.feature(f'{P}/Import tab/import/chat names'):
        assert [name for _, name in chats] == [
            'fix zz bug', long_text[:80]], chats

    with ui.feature(f'{P}/Import tab/import/resumed sessions'):
        assert [role for role, _, _ in _imported(first)] == [
            'user', 'thinking', 'assistant', 'agent_tool',
            'agent_tool_result', 'user', 'assistant'], _imported(first)
        assert [msg for role, msg, _ in _imported(first)
                if role in ('user', 'assistant')] == [
            'Fix the zz bug', 'On it', 'Continue zz', 'Done zz']
        logs = [log for _, _, log in _imported(first)]
        assert [log['session_id'] for log in logs] == ['zz-s1'] * 5 + [
            'zz-s2'] * 2, "Lines aren't logged under their own session"
        assert all(log['uuid'] == log['source_uuid'] for log in logs), (
            "Lines aren't logged with their uuid to branch at")
        assert [msg for _, msg, _ in _imported(second)] == [
            long_text, 'Ok zz']

    with ui.feature(f'{P}/Import tab/import/skipped lines'):
        texts = [msg for chat_id in (first, second)
                 for _, msg, _ in _imported(chat_id)]
        for text in ('/clear', 'Subagent zz', 'zz without cwd'):
            assert not any(text in msg for msg in texts), (
                f"{text!r} was imported")
        assert all(msg.strip() for msg in texts), (
            "An empty message was imported")

    with ui.feature(f'{P}/Import tab/import/tool calls'):
        messages = _imported(first)
        call = json.loads(messages[3][1])
        assert (call['name'], call['kind'], call['paths']) == (
            'Write', 'edit', ['/zz/a.py']), call
        assert (call['diff']['old_text'], call['diff']['new_text']) == (
            'old', 'new'), call['diff']
        assert messages[4][1] == 'Result: Written', messages[4]

    with ui.feature(f'{P}/Import tab/files without a working dir'):
        assert status.endswith(skipped), status

    with ui.feature(f'{P}/Import tab/re-import'):
        with open(logs / 'c.jsonl', 'a', encoding='utf-8') as fh:
            fh.write(json.dumps(_line(cwd, 'zz-s4', 12, 'assistant',
                                      'More zz', parent=10, minute=22)))
            fh.write('\n')
        status = _import(ui, importer)
        assert status == (
            "0 new chat(s), 1 updated with 1 new message(s) across "
            "1 project(s). 1 already up-to-date." + skipped), status
        assert len(_chats(project_id)) == 2, "Re-importing added a chat"
        assert [msg for _, msg, _ in _imported(second)] == [
            long_text, 'Ok zz', 'More zz'], _imported(second)
        assert len(_imported(first)) == 7, "Re-importing doubled messages"

    with ui.feature(f'{P}/Import tab/cancel delete'):
        ui.click_widget(importer.delete_btn)
        ui.confirm(QMessageBox.No)
        time.sleep(0.3)
        assert len(_chats(project_id)) == 2, "Declining deleted the chats"

    with ui.feature(f'{P}/Import tab/delete imported chats'):
        imported = sql.get_results(
            "SELECT DISTINCT context_id FROM contexts_messages "
            "WHERE json_extract(log, '$.session_id') IS NOT NULL",
            return_type='list')
        count = sql.get_scalar(
            "SELECT COUNT(*) FROM contexts_messages WHERE context_id IN "
            "(SELECT context_id FROM contexts_messages "
            "WHERE json_extract(log, '$.session_id') IS NOT NULL)")
        before = ui.run_on_main(importer.status_lbl.text)
        ui.click_widget(importer.delete_btn)
        ui.confirm(QMessageBox.Yes)
        status = ui.wait_until(
            lambda: importer.status_lbl.text() != before
            and importer.status_lbl.text(),
            message="Deleting showed no summary")
        assert status == (f"Deleted {len(imported)} chat(s) and {count} "
                          f"message(s)."), status
        assert _chats(project_id) == [], "The imported chats remain"
        assert not _imported(first), "The imported messages remain"

    with ui.feature(f'{P}/Import tab/no logs'):
        shutil.rmtree(logs.parent)
        status = _import(ui, importer)
        assert status == (
            "0 new chat(s), 0 updated with 0 new message(s) across "
            "0 project(s). 0 already up-to-date."), status
        assert _chats(project_id) == [], "Importing nothing added chats"

    with ui.feature(f'{P}/Import tab/import failure'):
        def broken():
            raise RuntimeError('zz import broke')

        saved = mod.import_claude_code_sessions
        mod.import_claude_code_sessions = broken
        try:
            status = _import(ui, importer)
        finally:
            mod.import_claude_code_sessions = saved
        assert status == 'Import failed: zz import broke', status
        ui.wait_until(lambda: any('zz import broke' in text
                                  for text in notifications(main)),
                      message="The failure wasn't shown")


def test_defaults(main, ui):
    page = open_page(main, ui)
    mod = page_module(page)
    folder = Path(tempfile.mkdtemp(prefix='ap_cc_default_'))
    (folder / 'CLAUDE.md').write_text('zz default context')
    defaults = tab(ui, page, 'Defaults')
    fields, context = defaults.widgets[0], defaults.context
    picker = fields.default_working_dir_wgt.path_input
    original = ui.run_on_main(picker.text)
    try:
        with ui.feature(f'{P}/Defaults tab'):
            type_into(ui, picker, str(folder))
            ui.wait_until(lambda: mod.get_default_cwd() == str(folder),
                          timeout=5, message="The default dir wasn't saved")
            ui.wait_until(
                lambda: context.text_wgt.get_value() == 'zz default context'
                and context.claude_md_wgt.get_value(),
                message="The context files of the new dir aren't shown")

        with ui.feature('Plugins/claude_code/Claude Code member/'
                        'default working dir'):
            member = _member_tests._cls()(
                config={}, workflow=_member_tests._Workflow())
            assert member.default_working_dir() == str(folder)
            ui.click_widget(picker)
            ui.hotkey('ctrl', 'a')
            ui.press('backspace')
            ui.wait_until(lambda: mod.get_default_cwd() == mod.DEFAULT_CWD,
                          timeout=5,
                          message="A blank dir isn't the app's claude folder")
            assert member.default_working_dir() == mod.DEFAULT_CWD
            assert os.path.basename(mod.DEFAULT_CWD) == 'claude'
    finally:
        ui.dismiss_modals()
        if original and ui.run_on_main(picker.text) != original:
            type_into(ui, picker, original)
        ui.dismiss_modals()
        shutil.rmtree(folder, ignore_errors=True)


# --- Helpers shared with the tests of the settings tabs ---------------------

def open_page(main, ui):
    return _pages.open_page(main, ui, 'claude')


def page_module(page):
    return sys.modules[type(page).__module__]


def settings_module(page):
    """The module of the settings.json tabs."""
    return sys.modules[page_module(page).CCSettings_General.__module__]


@contextmanager
def fake_home(page, ui):
    """Make ``Path.home()`` of the page and its settings tabs a new temp
    folder, yielded, and leave the page in the user scope afterwards."""
    home = Path(tempfile.mkdtemp(prefix='ap_cc_home_'))
    modules = (page_module(page), settings_module(page))

    class HomePath(type(Path())):
        @classmethod
        def home(cls):
            return cls(home)

    saved = [module.Path for module in modules]
    for module in modules:
        module.Path = HomePath
    try:
        yield home
    finally:
        ui.dismiss_modals()
        combo = page.scope_bar.scope_combo
        ui.run_on_main(lambda: combo.setCurrentIndex(0))
        for module, path in zip(modules, saved):
            module.Path = path
        shutil.rmtree(home, ignore_errors=True)


@contextmanager
def project(home):
    """A project named PROJECT, with a working dir in ``home``, yielded."""
    folder = home / 'zz_project'
    folder.mkdir()
    project_id = sql.execute(
        "INSERT INTO projects (name, config) VALUES (?, ?)",
        (PROJECT, json.dumps({'working_dir': str(folder)})))
    try:
        yield folder
    finally:
        sql.execute("DELETE FROM projects WHERE id = ?", (project_id,))


def tab(ui, page, name):
    """Show the tab ``name`` of a ConfigTabs, going through another tab
    first so every tab is loaded afresh. Returns the tab's widget."""
    target = page.pages[name]
    if ui.run_on_main(lambda: page.content.currentWidget() is target):
        other = next(n for n in page.pages if n != name)
        _click_tab(ui, page, other)
    _click_tab(ui, page, name)
    return target


def _click_tab(ui, page, name):
    target = page.pages[name]
    ui.click_tab(page.content, ui.run_on_main(
        lambda: page.content.tabText(page.content.indexOf(target))))
    ui.wait_until(lambda: page.content.currentWidget() is target,
                  message=f"The {name} tab didn't open")


def scope(ui, page, label, project_name=None):
    """Pick the scope ``label``, and the project ``project_name``."""
    bar = page.scope_bar
    choose_row(ui, bar.scope_combo, label)
    ui.wait_until(lambda: bar.scope_combo.currentText() == label,
                  message=f"The scope isn't {label}")
    if project_name:
        ui.wait_until(bar.project_combo.isVisible,
                      message="The project list isn't shown")
        if ui.run_on_main(bar.project_combo.currentText) != project_name:
            choose_row(ui, bar.project_combo, project_name)
        ui.wait_until(
            lambda: bar.project_combo.currentText() == project_name,
            message=f"The project isn't {project_name}")


def choose_row(ui, combo, text):
    """Open a QComboBox and click its row labelled ``text``."""
    ui.click_widget(combo)
    view = ui.run_on_main(combo.view)
    ui.wait_until(view.isVisible, message="The combo's list didn't open")

    def coords():
        row = combo.findText(text)
        assert row >= 0, f"{text!r} isn't in the combo"
        index = view.model().index(row, 0)
        view.scrollTo(index)
        point = view.viewport().mapToGlobal(view.visualRect(index).center())
        return point.x(), point.y()
    ui.click_coords(*ui.run_on_main(coords))
    ui.wait_until(lambda: not view.isVisible(),
                  message="The combo's list didn't close")


def type_into(ui, widget, text):
    """Replace the text of an input by typing."""
    ui.click_widget(widget)
    ui.hotkey('ctrl', 'a')
    ui.type_text(text)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def read(path):
    """The settings file at ``path``, or {} if it's missing or invalid."""
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}


def notifications(main):
    """The texts of the notifications showing."""
    return [n.label.text() for n in main.notification_manager.notifications]


def rows(ui, json_tree):
    """The rows of a ConfigJsonTree, as dicts."""
    return ui.run_on_main(lambda: [
        json_tree._get_row_dict(json_tree.tree.topLevelItem(i))
        for i in range(json_tree.tree.topLevelItemCount())])


def add_row(ui, json_tree, column, text):
    """Add a row to a ConfigJsonTree and type ``text`` in its ``column``."""
    count = ui.run_on_main(json_tree.tree.topLevelItemCount)
    ui.click_widget(json_tree.tree_buttons.inner_widget.btn_add)
    ui.wait_until(lambda: json_tree.tree.topLevelItemCount() == count + 1,
                  message="Add didn't add a row")
    ui.click_tree_item_cell(json_tree.tree, count, column, double=True)
    ui.type_text(text)
    ui.press('enter')


def delete_row(ui, json_tree, index, column):
    """Select row ``index`` of a ConfigJsonTree by its ``column`` and
    delete it."""
    count = ui.run_on_main(json_tree.tree.topLevelItemCount)
    ui.click_tree_item_cell(json_tree.tree, index, column)
    ui.click_widget(json_tree.tree_buttons.inner_widget.btn_delete)
    ui.wait_until(lambda: json_tree.tree.topLevelItemCount() == count - 1,
                  message="Delete didn't remove the row")


# --- Import fixtures ---------------------------------------------------------

def _line(cwd, session_id, n, kind, content, parent=None, minute=0,
          **extra):
    """A session log line of ``kind``, with uuid ``zz-cc-<n>``."""
    return {
        'type': kind, 'uuid': f'zz-cc-{n}',
        'parentUuid': f'zz-cc-{parent}' if parent else None,
        'sessionId': session_id, 'cwd': cwd,
        'timestamp': f'2026-01-01T10:{minute:02d}:{n:02d}Z',
        'message': {'role': kind, 'content': content}, **extra,
    }


def _jsonl(path, lines, extra=None):
    text = '\n'.join(json.dumps(line) for line in lines)
    path.write_text(text + (f'\n{extra}' if extra else '') + '\n')


def _import(ui, importer):
    """Click Import and return the summary it shows."""
    before = ui.run_on_main(importer.status_lbl.text)
    ui.click_widget(importer.import_btn)
    return ui.wait_until(
        lambda: importer.import_btn.isEnabled()
        and importer.status_lbl.text() not in (before, 'Importing…')
        and importer.status_lbl.text(),
        timeout=15, message="Importing showed no summary")


def _chats(project_id):
    return sql.get_results(
        "SELECT id, name FROM contexts WHERE kind = ? ORDER BY id",
        (f'PROJECT:{project_id}',))


def _imported(context_id):
    """The ``(role, msg, log)`` of a chat's messages."""
    return [(role, msg, json.loads(log)) for role, msg, log in sql.get_results(
        "SELECT role, msg, log FROM contexts_messages "
        "WHERE context_id = ? ORDER BY id", (context_id,))]


def _drop_projects(cwd):
    """Delete the projects made for ``cwd``, with their chats."""
    for project_id in sql.get_results(
            "SELECT id FROM projects "
            "WHERE json_extract(config, '$.working_dir') = ?",
            (cwd,), return_type='list'):
        kind = f'PROJECT:{project_id}'
        sql.execute("DELETE FROM contexts_messages WHERE context_id IN "
                    "(SELECT id FROM contexts WHERE kind = ?)", (kind,))
        sql.execute("DELETE FROM contexts WHERE kind = ?", (kind,))
        sql.execute("DELETE FROM projects WHERE id = ?", (project_id,))


def _shows_file(ui, tree, root, path):
    """Wait until a file tree is at ``root`` with ``path`` current."""
    ui.wait_until(
        lambda: str(tree.root_directory) == str(root)
        and str(tree.current_file) == str(path),
        message=f"The tab isn't at {root} with {path.name} selected, it's "
                f"at {tree.root_directory} with {tree.current_file}")
