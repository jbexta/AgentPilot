"""The projects manager, on temp project, chat and task rows and temp
folders, which are all deleted afterwards."""
import json
import os
import tempfile
from pathlib import Path

from gui.tests import _load_mirror
from utils import sql
from utils.filesystem import get_application_path

fx = _load_mirror('plugins.projects.utils.vcs')

APP_PROJECT = 'Agent Pilot'


def _manager():
    from gui import system
    return system.manager.projects


def _app_id():
    return sql.get_scalar("SELECT id FROM projects WHERE name = ?",
                          (APP_PROJECT,))


def _project(name, config):
    return sql.execute("INSERT INTO projects (name, config) VALUES (?, ?)",
                       (name, json.dumps(config)))


def _chat(kind, cwd=''):
    return sql.execute(
        "INSERT INTO contexts (name, kind, cwd) VALUES ('zz_mgr', ?, ?)",
        (kind, cwd))


def _name(project_id):
    return sql.get_scalar("SELECT name FROM projects WHERE id = ?",
                          (project_id,))


def _raises(coro, text):
    try:
        fx._run(coro)
    except ValueError as e:
        assert text in str(e), e
        return
    raise AssertionError(f"Didn't refuse with {text!r}")


def test_projects_manager(main, ui):
    manager = _manager()
    with ui.feature('Plugins/projects/Projects manager'):
        assert type(manager).__name__ == 'ProjectManager'
        assert manager.table_name == 'projects'
        app_id = _app_id()
        assert app_id, "There's no Agent Pilot project"
        app_config = sql.get_scalar(
            "SELECT config FROM projects WHERE id = ?", (app_id,),
            load_json=True)
        assert app_config['_PROJECT_TYPE'] == 'application'
        plugins = sql.get_results(
            "SELECT name FROM projects WHERE parent_id = ? "
            "AND json_extract(config, '$._PROJECT_TYPE') = 'plugin'",
            (app_id,), return_type='list')
        assert 'projects' in plugins, f"No projects plugin project: {plugins}"

    with ui.feature('Plugins/projects/Projects manager/Agent Pilot project'):
        _app_project_steps(ui, manager)

    with ui.feature('Plugins/projects/Projects manager/plugin projects'):
        _plugin_project_steps(ui, manager)

    folder = tempfile.mkdtemp(prefix='zz_mgr_')
    project_id = _project('ZZ_mgr_project', {'working_dir': folder})
    chats = []
    try:
        _context_steps(ui, manager, project_id, folder, chats)
        _task_steps(ui, manager, project_id)
    finally:
        for context_id in chats:
            sql.execute("DELETE FROM contexts WHERE id = ?", (context_id,))
        sql.execute("DELETE FROM tasks WHERE kind LIKE ?",
                    (f'PROJECT:{project_id}:%',))
        sql.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        from gui import system
        ui.run_on_main(system.manager.tasks.load)
        fx._remove(folder)


def _app_project_steps(ui, manager):
    app_id = _app_id()
    try:
        sql.execute("UPDATE projects SET name = 'Application' WHERE id = ?",
                    (app_id,))
        ui.run_on_main(manager.ensure_application_project)
        assert _name(app_id) == APP_PROJECT, (
            "The Application project wasn't renamed")
        assert sql.get_scalar("SELECT COUNT(*) FROM projects WHERE name = ?",
                              (APP_PROJECT,)) == 1

        sql.execute("UPDATE projects SET name = 'ZZ_app_saved' WHERE id = ?",
                    (app_id,))
        ui.run_on_main(manager.ensure_application_project)
        new_id = _app_id()
        assert new_id and new_id != app_id, "A missing one wasn't created"
        config = sql.get_scalar("SELECT config FROM projects WHERE id = ?",
                                (new_id,), load_json=True)
        assert config['_PROJECT_TYPE'] == 'application'
        assert config['working_dir'] == get_application_path()
        paths = [m['path'] for m in config['block_maps.data']]
        assert 'README.md' in paths and '/docs/overview.md' in paths, paths

        sql.execute("UPDATE projects SET name = 'Application' WHERE id = ?",
                    (app_id,))
        ui.run_on_main(manager.ensure_application_project)
        assert _name(app_id) == 'Application', (
            "An Application project was renamed over the existing one")
    finally:
        sql.execute("DELETE FROM projects WHERE name = ? AND id != ?",
                    (APP_PROJECT, app_id))
        sql.execute("UPDATE projects SET name = ? WHERE id = ?",
                    (APP_PROJECT, app_id))
        ui.run_on_main(manager.load)


def _plugin_project_steps(ui, manager):
    app_id = _app_id()
    saved = sql.get_scalar("SELECT config FROM projects WHERE id = ?",
                           (app_id,))
    app = Path(tempfile.mkdtemp(prefix='zz_app_')).resolve()
    plugins = app / 'src' / 'plugins'

    def set_app_dir(path):
        sql.execute(
            "UPDATE projects SET config = json_set(config, '$.working_dir', ?)"
            " WHERE id = ?", (str(path), app_id))

    def added():
        return sql.get_results(
            "SELECT name, json_extract(config, '$._PROJECT_TYPE'), "
            "json_extract(config, '$.working_dir') FROM projects "
            "WHERE parent_id = ? AND json_extract(config, '$.working_dir') "
            "LIKE ? ORDER BY name", (app_id, f'{app}%'))

    try:
        for name in ('zz_beta', 'zz_alpha', '_zz_private'):
            (plugins / name).mkdir(parents=True)
        (plugins / 'zz_file.py').write_text('')
        set_app_dir(app)
        ui.run_on_main(manager.ensure_plugin_projects)
        assert added() == [
            ('zz_alpha', 'plugin', str(plugins / 'zz_alpha')),
            ('zz_beta', 'plugin', str(plugins / 'zz_beta')),
        ], added()

        ui.run_on_main(manager.ensure_plugin_projects)
        assert len(added()) == 2, "A plugin with a project got another"

        set_app_dir(app / 'missing')
        ui.run_on_main(manager.ensure_plugin_projects)
        assert len(added()) == 2
    finally:
        sql.execute(
            "DELETE FROM projects WHERE parent_id = ? "
            "AND json_extract(config, '$.working_dir') LIKE ?",
            (app_id, f'{app}%'))
        sql.execute("UPDATE projects SET config = ? WHERE id = ?",
                    (saved, app_id))
        ui.run_on_main(manager.load)
        fx._remove(app)


def _context_steps(ui, manager, project_id, folder, chats):
    def chat(kind, cwd=''):
        chats.append(_chat(kind, cwd))
        return chats[-1]

    with ui.feature(
            'Plugins/projects/Projects manager/get_context_project()'):
        expected = ('ZZ_mgr_project', {'working_dir': folder})
        task_id = sql.execute("INSERT INTO tasks (name, kind) VALUES (?, ?)",
                              ('zz_mgr_task', f'PROJECT:{project_id}'))
        assert manager.get_context_project(
            chat(f'PROJECT:{project_id}')) == expected
        assert manager.get_context_project(
            chat(f'TASK:{task_id}')) == expected, "A task chat has no project"
        for kind in ('PROJECT:abc', 'CHAT', f'PROJECT:{project_id + 10**6}',
                     f'TASK:{task_id + 10**6}'):
            assert manager.get_context_project(chat(kind)) is None, kind
        assert manager.get_context_project(None) is None
        assert manager.get_context_project(10**9) is None

    with ui.feature('Plugins/projects/Projects manager/get_context_cwd()'):
        own = tempfile.mkdtemp(prefix='zz_own_')
        try:
            kind = f'PROJECT:{project_id}'
            assert manager.get_context_cwd(chat(kind, own)) == own

            unsaved = chat(kind)
            assert manager.get_context_cwd(unsaved) == folder
            assert sql.get_scalar("SELECT cwd FROM contexts WHERE id = ?",
                                  (unsaved,)) == folder, (
                "The project's folder wasn't saved to the chat")

            gone = os.path.join(own, 'gone')
            assert manager.get_context_cwd(chat(kind, gone)) == folder
            assert manager.get_context_cwd(chat('CHAT')) == ''
            assert manager.get_context_cwd(None) == ''
        finally:
            fx._remove(own)


def _task_steps(ui, manager, project_id):
    def task(task_id):
        return sql.get_results(
            "SELECT name, kind, parent_id, json_extract(config, '$.task') "
            "FROM tasks WHERE id = ?", (task_id,))[0]

    with ui.feature('Plugins/projects/Projects manager/add_task()'):
        kind = f'PROJECT:{project_id}'
        task_id = json.loads(fx._run(manager.add_task(
            project_id, 'ZZ task', 'Write the thing')))['id']
        assert task(task_id) == ('ZZ task', kind, None, 'Write the thing')
        sub_id = json.loads(fx._run(manager.add_task(
            project_id, 'ZZ sub task', 'A part of it', parent_id=task_id)))['id']
        assert task(sub_id) == ('ZZ sub task', kind, task_id, 'A part of it')
        _raises(manager.add_task(project_id, 'ZZ task', '  '),
                'description is required')
        _raises(manager.add_task(project_id + 10**6, 'ZZ task', 'x'),
                'No project with id')
        other_id = sql.execute(
            "INSERT INTO tasks (name, kind) VALUES ('zz_mgr_other', ?)",
            (f'PROJECT:{project_id + 10**6}',))
        _raises(manager.add_task(project_id, 'ZZ task', 'x',
                                 parent_id=other_id),
                f'No task with id {other_id}')
        sql.execute("DELETE FROM tasks WHERE id = ?", (other_id,))
        assert not sql.get_scalar(
            "SELECT COUNT(*) FROM tasks WHERE kind = ? AND name = 'ZZ task' "
            "AND id != ?", (kind, task_id)), "A refused task was added"
