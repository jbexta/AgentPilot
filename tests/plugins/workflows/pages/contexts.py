import json
import time

import pyautogui
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from gui.tests import _load_mirror
from utils import sql

h = _load_mirror('plugins.workflows.pages.__init__')
USER = {'config': {'_TYPE': 'user', 'name': 'You'}}
CHATS = {  # name: (config, member summary)
    'ZZ_ctx_agent': ({'members': [USER, {'config': {
        '_TYPE': 'agent', 'name': 'Zed'}}]}, 'Zed'),
    'ZZ_ctx_unnamed': ({'members': [USER, {'config': {
        '_TYPE': 'agent'}}]}, 'Assistant'),
    'ZZ_ctx_many': ({'members': [USER] + [
        {'config': {'_TYPE': 'agent', 'name': n}} for n in 'AB']}, '3 members'),
    'ZZ_ctx_solo': ({'_TYPE': 'agent', 'name': 'Solo'}, 'Solo'),
    'ZZ_ctx_workflow': ({'_TYPE': 'workflow'}, '1 member'),
}


def test_chats_list(main, ui):
    page = h.open_page(main, ui, 'contexts')
    try:
        _clean_up(main, ui, page)
        for name, (config, _) in CHATS.items():
            _insert(name, 'CHAT', config)
        _insert('ZZ_ctx_block', 'BLOCK')
        project_id, project_name = sql.get_results(
            "SELECT id, name FROM projects LIMIT 1", return_type='tuple')
        _insert('ZZ_ctx_project', f'PROJECT:{project_id}')

        with ui.feature('Plugins/workflows/Pages/Chats/no initial selection'):
            ui.run_on_main(lambda: page.tree.setCurrentItem(None))
            _filter(page, ui, 'CHAT')
            assert ui.run_on_main(page.get_selected_item_id) is None, (
                "Loading the chats selected one")

        with ui.feature('Plugins/workflows/Pages/Chats'):
            sql.execute(
                "INSERT INTO contexts_messages (context_id, member_id, role, msg) "
                "VALUES (?, '1', 'user', 'zz')", (_id('ZZ_ctx_solo'),))
            _filter(page, ui, 'CHAT')
            names = [n for n in ui.tree_names(page.tree) if n.startswith('ZZ_')]
            assert names[0] == 'ZZ_ctx_solo', (
                "The chat with the newest message isn't first")
            assert ui.run_on_main(lambda: page.tree.itemWidget(
                page.tree.items_mapping[_id('ZZ_ctx_solo')], 4)) is not None, (
                "A chat row has no chat button")

        with ui.feature('Plugins/workflows/Pages/Chats/member summary'):
            shown = ui.run_on_main(lambda: {
                name: page.tree.items_mapping[_id(name)].text(2)
                for name in CHATS if _id(name) in page.tree.items_mapping})
            expected = {name: summary for name, (_, summary) in CHATS.items()}
            assert shown == expected, f"Member summaries are {shown}"

        with ui.feature('Plugins/workflows/Pages/Chats/kind filters'):
            _filter(page, ui, 'BLOCK')
            names = ui.tree_names(page.tree)
            assert 'ZZ_ctx_block' in names and 'ZZ_ctx_agent' not in names, (
                "The Block filter didn't show only block chats")
            _filter(page, ui, 'CHAT')
            names = ui.tree_names(page.tree)
            assert 'ZZ_ctx_agent' in names and 'ZZ_ctx_block' not in names, (
                "The Chat filter didn't show only chats")

        with ui.feature('Plugins/workflows/Pages/Chats/project chats grouped'):
            _filter(page, ui, 'PROJECT')
            assert ui.run_on_main(lambda: (
                page.tree.items_mapping[_id('ZZ_ctx_project')].parent().text(0)
            )) == project_name, "A project chat isn't under its project"
            _filter(page, ui, 'CHAT')

        with ui.feature('Plugins/workflows/Pages/Chats/search'):
            h.search(page, ui, 'ZZ_ctx_ag')
            ui.wait_until(lambda: [n for n in ui.tree_names(page.tree)
                                   if n.startswith('ZZ_')] == ['ZZ_ctx_agent'],
                          message="Searching a name didn't find only it")
            h.search(page, ui, 'Zed')
            ui.wait_until(lambda: 'ZZ_ctx_agent' in ui.tree_names(page.tree)
                          and 'ZZ_ctx_many' not in ui.tree_names(page.tree),
                          message="Searching a member's name didn't find it")
            h.clear_search(page, ui)
            ui.wait_until(lambda: 'ZZ_ctx_many' in ui.tree_names(page.tree),
                          message="Closing the search didn't show every chat")
    finally:
        _clean_up(main, ui, page)


def test_chats_open_and_delete(main, ui):
    page = h.open_page(main, ui, 'contexts')
    chat = main.main_pages.pages['chat']
    try:
        _clean_up(main, ui, page)
        for name, (config, _) in CHATS.items():
            _insert(name, 'CHAT', config)
        _filter(page, ui, 'CHAT')

        with ui.feature('Plugins/workflows/Pages/Chats/open chat/chat button'):
            h.select(page, ui, 'ZZ_ctx_many')
            button = ui.run_on_main(lambda: page.tree.itemWidget(
                page.tree.items_mapping[_id('ZZ_ctx_agent')], 4))
            ui.click_widget(button)
            ui.wait_until(chat.isVisible, message="The Chat page didn't open")
            ui.wait_until(lambda: chat.workflow.context_id == _id('ZZ_ctx_agent'),
                          message="The chat button didn't open its row's chat")

        with ui.feature('Plugins/workflows/Pages/Chats/open chat/double-click'):
            h.open_page(main, ui, 'contexts')
            ui.click_tree_item_cell(page.tree, 'ZZ_ctx_solo', 0, double=True)
            ui.wait_until(chat.isVisible, message="The Chat page didn't open")
            ui.wait_until(lambda: chat.workflow.context_id == _id('ZZ_ctx_solo'),
                          message="Double-clicking didn't open the chat")

        with ui.feature('Plugins/workflows/Pages/Chats/delete chat/cancel'):
            h.open_page(main, ui, 'contexts')
            h.select(page, ui, 'ZZ_ctx_workflow')
            ui.click_widget(page.tree_buttons.inner_widget.btn_delete)
            box = ui.wait_for_modal(QMessageBox)
            assert 'permanently delete this chat' in ui.run_on_main(box.text)
            ui.confirm(QMessageBox.No)
            assert _id('ZZ_ctx_workflow'), "Cancelling deleted the chat"

        with ui.feature('Plugins/workflows/Pages/Chats/delete chat/confirm'):
            ui.click_widget(page.tree_buttons.inner_widget.btn_delete)
            ui.confirm(QMessageBox.Yes)
            ui.wait_until(lambda: _id('ZZ_ctx_workflow') is None,
                          message="Confirming didn't delete the chat")
            ui.wait_until(
                lambda: 'ZZ_ctx_workflow' not in ui.tree_names(page.tree),
                message="The deleted chat is still listed")
    finally:
        _clean_up(main, ui, page)


def test_chats_load_more(main, ui):
    page = h.open_page(main, ui, 'contexts')
    try:
        _clean_up(main, ui, page)
        sql.execute_many([
            ("INSERT INTO contexts (name, kind, config, pinned) "
             "VALUES (?, 'CHAT', '{}', 1)", (f'ZZ_ctx_bulk_{i}',))
            for i in range(120)])
        with ui.feature('Plugins/workflows/Pages/Chats/load more on scroll'):
            _filter(page, ui, 'CHAT')
            assert _row_count(ui, page) == 100, "The first load isn't 100 chats"
            ui.hover_widget(page.tree)
            for _ in range(30):
                pyautogui.scroll(-10)
                time.sleep(0.2)
                if _row_count(ui, page) > 100:
                    break
            assert _row_count(ui, page) > 100, (
                "Scrolling to the bottom didn't load more chats")
    finally:
        _clean_up(main, ui, page)


def _filter(page, ui, kind):
    """Click a kind filter button, which reloads the chats."""
    ui.click_widget(page.filter_widget.kind_buttons[kind])
    ui.wait_until(lambda: page.filter_widget.get_kind() == kind,
                  message=f"The {kind} filter isn't checked")


def _row_count(ui, page):
    """The number of chat rows, leaving out folders."""
    return ui.run_on_main(lambda: sum(
        isinstance(i.data(0, Qt.UserRole), dict) for i in page.tree.findItems(
            '', Qt.MatchContains | Qt.MatchRecursive)))


def _insert(name, kind, config=None):
    sql.execute("INSERT INTO contexts (name, kind, config, pinned) "
                "VALUES (?, ?, ?, 1)", (name, kind, json.dumps(config or {})))


def _id(name):
    return sql.get_scalar(
        "SELECT id FROM contexts WHERE name = ? AND parent_id IS NULL", (name,))


def _clean_up(main, ui, page):
    ui.dismiss_modals()
    h.clear_search(page, ui)
    ids = sql.get_results("SELECT id FROM contexts WHERE name LIKE 'ZZ_ctx%'",
                          return_type='list')
    chat = main.main_pages.pages['chat']
    if ui.run_on_main(lambda: chat.workflow.context_id) in ids:
        ui.run_on_main(chat.new_context)
    sql.execute("""
        DELETE FROM contexts_messages WHERE context_id IN (
            SELECT id FROM contexts WHERE name LIKE 'ZZ_ctx%')""")
    sql.execute("DELETE FROM contexts WHERE name LIKE 'ZZ_ctx%'")
    ui.run_on_main(page.load)
