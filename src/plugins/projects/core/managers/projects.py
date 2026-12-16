
import json
import os
import sys

from utils import sql
from utils.helpers import BaseManager, llm_tool


class ProjectManager(BaseManager):
    def __init__(self, system):
        super().__init__(
            system,
            table_name='projects',
            folder_key='projects',
            load_columns=['name', 'config'],
            add_item_options={'title': 'New Project', 'prompt': 'Enter a name for the project:'},
            del_item_options={'title': 'Delete Project',
                              'prompt': 'Are you sure you want to delete this project?'},
        )

    def load(self):
        super().load()
        self.ensure_application_project()
        self.ensure_plugin_projects()

    def ensure_application_project(self):
        """Create the Agent Pilot project if it does not already exist.
        """
        from utils.filesystem import get_application_path

        sql.execute("""
            UPDATE projects SET name = 'Agent Pilot'
            WHERE name = 'Application'
                AND json_extract(config, '$._PROJECT_TYPE') = 'application'
                AND NOT EXISTS (
                    SELECT 1 FROM projects WHERE name = 'Agent Pilot'
                )""")
        exists = sql.get_scalar(
            "SELECT id FROM projects WHERE name = 'Agent Pilot'"
        )
        if not exists:
            app_path = get_application_path()
            if getattr(sys, 'frozen', False):
                app_path = os.path.join(app_path, 'SOURCE')
            config = {
                '_PROJECT_TYPE': 'application',
                'working_dir': app_path,
                'block_maps.data': [
                    {'block': 'readme:blocks:e1d93f11-85c0-42b4-9829-6052bb8ac9f6', 'path': 'README.md'},
                    {'block': 'fields_doc:blocks:82c58055-66be-46cb-a911-89f327249f6e', 'path': '/docs/fields.md'},
                    {'block': 'widgets_doc:blocks:e918e35a-89d9-4464-9315-b6405d4f6ced', 'path': '/docs/widgets.md'},
                    {'block': 'pages_doc:blocks:30a77434-702a-4173-b02e-22c170c1f188', 'path': '/docs/pages.md'},
                    {'block': 'gui_architecture:blocks:b3245998-3a81-4fe0-a032-a2c9bf2ce169', 'path': '/docs/gui_architecture.md'},
                    {'block': 'plugins:blocks:64ca8d4b-e24d-4ba6-ac2f-95240ea5d57a', 'path': '/docs/plugins.md'},
                    {'block': 'module-doc:blocks:67feac57-afeb-4f2d-a8c3-ad02d109273b', 'path': '/docs/modules.md'},
                    {'block': 'overview:blocks:673d84a8-fd6b-4f41-b585-87fd53026401', 'path': '/docs/overview.md'},
                    {'block': 'security:blocks:bfd09a85-c262-4bb5-8208-1e0a3d8f7c81', 'path': 'SECURITY.md'},
                    {'block': 'coding-style:blocks:160d648e-f088-426e-b875-acb692bfb04a', 'path': 'CONTRIBUTING.md'},
                ],
            }
            sql.execute(
                "INSERT INTO projects (name, config) VALUES (?, ?)",
                ('Agent Pilot', json.dumps(config)),
            )
            super().load()

    def ensure_plugin_projects(self):
        """Create a Plugin project under the Agent Pilot project for each
        plugin in its source that has none."""
        app_id, app_dir = sql.get_results("""
            SELECT id, json_extract(config, '$.working_dir')
            FROM projects WHERE name = 'Agent Pilot'""")[0]
        plugins_dir = os.path.join(app_dir or '', 'src', 'plugins')
        if not os.path.isdir(plugins_dir):
            return

        existing = sql.get_results("""
            SELECT json_extract(config, '$.working_dir')
            FROM projects WHERE parent_id = ?""",
            (app_id,), return_type='list',
        )
        added = False
        for name in sorted(os.listdir(plugins_dir)):
            path = os.path.join(plugins_dir, name)
            if (not os.path.isdir(path) or name.startswith('_')
                    or path in existing):
                continue
            config = {'_PROJECT_TYPE': 'plugin', 'working_dir': path}
            sql.execute(
                "INSERT INTO projects (name, config, parent_id) "
                "VALUES (?, ?, ?)",
                (name, json.dumps(config), app_id),
            )
            added = True
        if added:
            super().load()

    def get_context_project(self, context_id):
        """The name and config of the project owning *context_id*, if any.

        A project chat carries its project on the context kind
        (``PROJECT:<id>``), a task chat (``TASK:<id>``) on its task's kind
        (``PROJECT:<id>``).
        """
        if context_id is None:
            return None

        kind = sql.get_scalar(
            "SELECT kind FROM contexts WHERE id = ?", (context_id,)
        )
        if kind and kind.startswith('TASK:'):
            kind = sql.get_scalar(
                "SELECT kind FROM tasks WHERE id = ?", (kind.split(':', 1)[1],)
            )
        if not kind or not kind.startswith('PROJECT:'):
            return None

        try:
            project_id = int(kind.split(':')[1])
        except (ValueError, IndexError):
            return None

        row = sql.get_results(
            "SELECT name, config FROM projects WHERE id = ?", (project_id,)
        )
        if not row:
            return None
        name, config = row[0]
        return name, json.loads(config)

    def get_context_cwd(self, context_id):
        """The working dir of a chat, its project's until saved to the chat,
        or its own once it has one, e.g. in its worktree."""
        cwd = sql.get_scalar(
            "SELECT cwd FROM contexts WHERE id = ?", (context_id,),
        ) if context_id is not None else None
        if cwd and os.path.isdir(cwd):
            return cwd
        project = self.get_context_project(context_id)
        project_dir = project[1].get('working_dir', '') if project else ''
        if project_dir and not cwd and context_id is not None:
            sql.execute(
                "UPDATE contexts SET cwd = ? WHERE id = ?",
                (project_dir, context_id),
            )
        return project_dir

    def apply_code_changes(self, context_id):
        """Reloads the changed modules, or offers to restart for *context_id*
        when files that aren't modules changed. Returns what it did."""
        import asyncio
        from PySide6.QtWidgets import QMessageBox
        from plugins.projects.utils.sync import (
            changed_files, is_project_module, resolve_module_type_name,
            snapshot_mtimes,
        )
        from utils.filesystem import get_application_path
        from utils.helpers import display_message_box

        main = self.system._main_gui
        main_pages = main.main_pages
        loaded = main_pages.loaded_mtimes
        mtimes = snapshot_mtimes()
        modified = changed_files(loaded, mtimes)
        if not modified and mtimes.keys() >= loaded.keys():
            return 'No changes'
        registered_files = {
            os.path.abspath(module.__file__)
            for module in main_pages.get_registered_modules()
            if is_project_module(module)
        }
        src_dir = os.path.join(get_application_path(), 'src')
        new_modules = {
            fp for fp in modified - loaded.keys()
            if resolve_module_type_name(os.path.relpath(fp, src_dir))
        }
        if modified - registered_files - new_modules:
            def offer_restart():
                retval = display_message_box(
                    icon=QMessageBox.Question,
                    title='Restart required',
                    text='Files that are not modules were modified. '
                         'Restart the application to apply them?',
                    buttons=QMessageBox.Yes | QMessageBox.No,
                )
                if retval == QMessageBox.Yes:
                    asyncio.ensure_future(
                        main.restart_when_idle(int(context_id)))

            # Not from inside this task: a nested event loop here stalls the others
            asyncio.get_running_loop().call_soon(offer_restart)
            return 'Restart offered'
        main_pages.reload_modules()
        return 'Reloaded modules'

    @llm_tool(
        name='add_task',
        description='Add a task to a project, or a sub-task under parent_id. Returns its id',
        params={
            'project_id': 'Id of the project',
            'name': 'Name of the task',
            'description': 'The task text: what to do, in enough detail to work on it',
            'parent_id': 'Id of the task to add it under, as a sub-task',
        },
    )
    async def add_task(self, project_id: int, name: str, description: str, parent_id: int = None):
        """Add a task of the kind `PROJECT:<id>`, listed in the project's
        Tasks tab."""
        if not description.strip():
            raise ValueError('description is required, write what the task is')
        if not sql.get_scalar("SELECT id FROM projects WHERE id = ?", (project_id,)):
            raise ValueError(f'No project with id {project_id}')
        tasks = self.system.tasks
        kind = f'PROJECT:{project_id}'
        if parent_id is not None:
            parent_kind = sql.get_scalar("SELECT kind FROM tasks WHERE id = ?", (parent_id,))
            if parent_kind != kind:
                raise ValueError(f'No task with id {parent_id} in project {project_id}')
            return await tasks.add_item(name, description, parent_id=parent_id)
        task_id = tasks.add(name, kind=kind)
        if task_id is None:
            raise ValueError(f'Could not add {name!r}')
        await tasks.update_item(task_id, description=description)
        return json.dumps({'id': task_id})
