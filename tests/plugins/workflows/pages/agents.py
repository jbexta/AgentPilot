import json

from PySide6.QtCore import Qt

from gui.tests import _load_mirror
from utils import sql

h = _load_mirror('plugins.workflows.pages.__init__')
AGENT = 'ZZ_agent'
COPY = 'ZZ_agent_copy'
RENAMED = 'ZZ_agent_renamed'
FOLDER = 'ZZ_agent_folder'


def test_agents_rows(main, ui):
    page = h.open_page(main, ui, 'agents')

    with ui.feature('Plugins/workflows/Pages/Agents'):
        h.select(page, ui, 'Builder')
        ui.wait_until(page.config_widget.isVisible,
                      message="The agent's workflow editor isn't shown")
        assert not ui.run_on_main(lambda: page.tree.currentItem().flags()
                                  & Qt.ItemIsEditable), (
            "Agent rows can be edited in place")

    with ui.feature('Plugins/workflows/Pages/Agents/avatars'):
        assert not ui.run_on_main(
            lambda: page.tree.items_mapping[_agent_id('Builder')].icon(0).isNull()
        ), "The Builder row has no avatar"

    with ui.feature('Plugins/workflows/Pages/Agents/chat on double-click'):
        uuid = sql.get_scalar(
            "SELECT uuid FROM entities WHERE id = ?", (_agent_id('Builder'),))
        chat = main.main_pages.pages['chat']
        ui.click_tree_item_cell(page.tree, 'Builder', 0, double=True)
        ui.wait_until(chat.isVisible, message="The Chat page didn't open")
        ui.wait_until(
            lambda: f'entities.{uuid}' in json.dumps(chat.workflow.config),
            message="The chat isn't with Builder")
        assert ui.run_on_main(lambda: chat.workflow.context_id) is None, (
            "The new chat was saved before it was used")


def test_agents_context_menu(main, ui):
    page = h.open_page(main, ui, 'agents')
    try:
        _clean_up(ui, page)
        h.add_item(page, ui, AGENT)
        ui.wait_until(lambda: AGENT in ui.tree_names(page.tree),
                      message="Add didn't add the agent")

        with ui.feature('Plugins/workflows/Pages/Agents/duplicate'):
            h.context_action(page, ui, AGENT, 'Duplicate')
            h.answer_prompt(ui, COPY)
            ui.wait_until(lambda: _agent_id(COPY),
                          message="Duplicate didn't add the copy")
            assert _config(COPY) == _config(AGENT), "The copy's config differs"

        with ui.feature('Plugins/workflows/Pages/Agents/rename'):
            h.context_action(page, ui, COPY, 'Rename')
            h.answer_prompt(ui, RENAMED, replace=True)
            ui.wait_until(lambda: _agent_id(RENAMED),
                          message="Rename didn't rename the agent")
            assert _config(RENAMED).get('name') == RENAMED, (
                "Rename didn't rename the agent in its config")
            ui.wait_until(lambda: RENAMED in ui.tree_names(page.tree),
                          message="The renamed row isn't shown")

        with ui.feature('Plugins/workflows/Pages/Agents/pin'):
            h.context_action(page, ui, RENAMED, 'Pin')
            ui.wait_until(lambda: _pinned(RENAMED) == 1,
                          message="Pin didn't pin the agent")
            ui.wait_until(lambda: _is_before(page, RENAMED, AGENT),
                          message="The pinned agent didn't move up")
            h.context_action(page, ui, RENAMED, 'Unpin')
            ui.wait_until(lambda: _pinned(RENAMED) == 0,
                          message="Unpin didn't unpin the agent")
            ui.wait_until(lambda: _is_before(page, AGENT, RENAMED),
                          message="The unpinned agent didn't move back")

        with ui.feature('Plugins/workflows/Pages/Agents/search'):
            h.search(page, ui, 'zz_agent')
            ui.wait_until(
                lambda: 'Builder' not in h.visible_names(ui, page.tree),
                message="Search didn't hide Builder")
            names = [n for n in h.visible_names(ui, page.tree)
                     if n.startswith('ZZ_agent')]
            assert sorted(names) == sorted([AGENT, RENAMED]), names
            h.clear_search(page, ui)
            ui.wait_until(
                lambda: 'Builder' in h.visible_names(ui, page.tree),
                message="Closing the search didn't show every agent")
    finally:
        _clean_up(ui, page)


def test_agents_folder_settings(main, ui):
    page = h.open_page(main, ui, 'agents')
    try:
        _clean_up(ui, page)
        with ui.feature('Plugins/workflows/Pages/Agents/folder settings'):
            ui.click_widget(page.tree_buttons.inner_widget.btn_new_folder)
            h.answer_prompt(ui, FOLDER)
            ui.wait_until(lambda: FOLDER in ui.tree_names(page.tree),
                          message="New Folder didn't add the folder")
            h.select(page, ui, FOLDER)
            ui.wait_until(lambda: page.folder_config_widget.isVisible()
                          and not page.config_widget.isVisible(),
                          message="The folder's settings aren't shown")
            h.type_into(ui, page.folder_config_widget.name_wgt, FOLDER + '2')
            ui.wait_until(lambda: _folder_id(FOLDER + '2'), timeout=5,
                          message="Renaming in the settings didn't save")
    finally:
        _clean_up(ui, page)


def _clean_up(ui, page):
    ui.dismiss_modals()
    h.clear_search(page, ui)
    sql.execute("DELETE FROM entities WHERE name LIKE 'ZZ_agent%'")
    sql.execute("DELETE FROM folders WHERE name LIKE ? AND type = 'agents'",
                (FOLDER + '%',))
    ui.run_on_main(page.load)


def _is_before(page, first, second):
    """Whether the top-level row ``first`` is above ``second``."""
    root = page.tree.invisibleRootItem()
    names = [root.child(i).text(0) for i in range(root.childCount())
             if isinstance(root.child(i).data(0, Qt.UserRole), dict)]
    return (first in names and second in names
            and names.index(first) < names.index(second))


def _agent_id(name):
    return sql.get_scalar(
        "SELECT id FROM entities WHERE name = ? AND kind = 'AGENT'", (name,))


def _config(name):
    return sql.get_scalar(
        "SELECT config FROM entities WHERE name = ? AND kind = 'AGENT'",
        (name,), load_json=True)


def _pinned(name):
    return sql.get_scalar(
        "SELECT pinned FROM entities WHERE name = ? AND kind = 'AGENT'",
        (name,))


def _folder_id(name):
    return sql.get_scalar(
        "SELECT id FROM folders WHERE name = ? AND type = 'agents'", (name,))
