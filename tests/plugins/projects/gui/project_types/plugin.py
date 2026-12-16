"""The Plugin projects under the Agent Pilot project."""
import os

from gui.tests import _load_mirror
from plugins.projects.gui.project_types.general import GeneralProject
from plugins.projects.gui.project_types.plugin import PluginProject
from utils import sql

pg = _load_mirror('plugins.projects.gui.pages.projects')


def _tab_names(tabs):
    return [tabs.content.tabText(i) for i in range(tabs.content.count())]


def test_plugin_project(main, ui):
    with ui.feature('Plugins/projects/Project types/Plugin'):
        page = pg._goto_projects(main, ui)
        app_id, app_dir = sql.get_results(
            "SELECT id, json_extract(config, '$.working_dir') FROM projects "
            "WHERE name = 'Agent Pilot'")[0]
        rows = sql.get_results(
            "SELECT id, json_extract(config, '$.working_dir'), "
            "json_extract(config, '$._PROJECT_TYPE') FROM projects "
            "WHERE parent_id = ? AND name = 'projects'", (app_id,))
        assert rows, "The projects plugin has no project"
        project_id, path, project_type = rows[0]
        assert project_type == 'plugin'
        assert path == os.path.join(app_dir, 'src', 'plugins', 'projects')
        try:
            ui.click_tree_item_cell(page.tree, 'projects', 0)
            ui.wait_until(
                lambda: page.get_selected_item_id() == project_id
                and type(page.config_widget) is PluginProject,
                message="The plugin project didn't open as a PluginProject")
            view = page.config_widget
            assert ui.run_on_main(
                lambda: page.tree.currentItem().parent().text(0)
            ) == 'Agent Pilot', "It isn't under the Agent Pilot project"
            assert isinstance(view, GeneralProject)
            assert ui.run_on_main(lambda: (
                view.get_config()['working_dir'],
                str(view.widgets[1].pages['Files'].root_directory),
                _tab_names(view.widgets[1]),
                _tab_names(view.widgets[2]),
            )) == (path, path, ['Files', 'Context'],
                   ['Chat', 'Tasks', 'Skills', 'Blocks'])
                   # ['Chat', 'Tasks', 'Skills', 'Blocks', 'Plans'])
        finally:
            ui.click_tree_item_cell(page.tree, 'Agent Pilot', 0)
