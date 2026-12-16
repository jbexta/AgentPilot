"""Helpers shared by the tests of the workflows plugin's pages, loaded with
``gui.tests._load_mirror('plugins.workflows.pages.__init__')``."""
import pyautogui
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QInputDialog, QMenu

from gui.demo import open_dialog
from utils import sql


def open_page(main, ui, name):
    """Click through to the page ``name``, a main page or a settings one."""
    pages = main.main_pages
    if name not in pages.pages:
        settings = pages.pages['settings']
        if ui.run_on_main(lambda: pages.content.currentWidget() is not settings):
            ui.click_widget(pages.settings_sidebar.page_buttons['settings'])
        ui.wait_until(lambda: settings.isVisible() and name in settings.pages,
                      message="The Settings page didn't open")
        pages = settings
    page = pages.pages[name]
    if ui.run_on_main(lambda: pages.content.currentWidget() is not page):
        ui.click_widget(pages.settings_sidebar.page_buttons[name])
    ui.wait_until(page.isVisible, message=f"The {name} page didn't open")
    return page


def answer_prompt(ui, text, replace=False):
    """Type ``text`` into the open name prompt and press Enter."""
    ui.wait_for_modal(QInputDialog)
    if replace:
        ui.hotkey('ctrl', 'a')
    ui.type_text(text)
    ui.press('enter')


def cancel_prompt(ui):
    ui.wait_for_modal(QInputDialog)
    ui.press('esc')
    ui.wait_until(lambda: not isinstance(open_dialog(), QInputDialog),
                  message="The prompt didn't close")


def add_item(tree, ui, name):
    """Click the tree's Add button and answer its name prompt."""
    ui.click_widget(tree.tree_buttons.inner_widget.btn_add)
    answer_prompt(ui, name)


def select(tree, ui, name):
    ui.click_tree_item_cell(tree.tree, name, 0)
    ui.wait_until(lambda: (tree.tree.currentItem() is not None
                           and tree.tree.currentItem().text(0) == name),
                  message=f"Clicking {name!r} didn't select it")


def open_context_menu(tree, ui, name):
    """Right-click the row ``name`` and return its context menu."""
    select(tree, ui, name)
    pyautogui.rightClick()

    def menu():
        popup = QApplication.activePopupWidget()
        return popup if isinstance(popup, QMenu) else None
    return ui.wait_until(menu, message="No context menu opened")


def menu_labels(ui, menu):
    return ui.run_on_main(lambda: [
        a.text() for a in menu.actions() if a.isVisible() and a.text()])


def context_action(tree, ui, name, action):
    """Choose ``action`` from the context menu of the row ``name``."""
    open_context_menu(tree, ui, name)
    ui.choose_menu_action(action)


def visible_names(ui, tree):
    """Names of the rows of ``tree`` not hidden by a filter."""
    def _impl():
        items = tree.findItems('', Qt.MatchContains | Qt.MatchRecursive)

        def shown(item):
            while item is not None:
                if item.isHidden():
                    return False
                item = item.parent()
            return True
        return [i.text(0) for i in items if shown(i)]
    return ui.run_on_main(_impl)


def search(tree, ui, text):
    """Show the tree's search box and type ``text`` into it."""
    btn = tree.tree_buttons.inner_widget.btn_search
    if not ui.run_on_main(btn.isChecked):
        ui.click_widget(btn)
    ui.wait_until(tree.search_box.isVisible, message="No search box shown")
    ui.click_widget(tree.search_box)
    ui.hotkey('ctrl', 'a')
    ui.type_text(text)


def clear_search(tree, ui):
    btn = tree.tree_buttons.inner_widget.btn_search
    if ui.run_on_main(tree.search_box.text):
        ui.run_on_main(tree.search_box.clear)
    if ui.run_on_main(btn.isChecked):
        ui.click_widget(btn)


def clear_notifications(main, ui):
    manager = main.notification_manager
    ui.run_on_main(lambda: [manager.remove_notification(n)
                            for n in list(manager.notifications)])


def wait_notified(main, ui, text, timeout=5):
    """Wait for a notification containing ``text``."""
    manager = main.notification_manager
    ui.wait_until(lambda: any(text in n.label.text()
                              for n in manager.notifications),
                  timeout=timeout, message=f"No {text!r} notification")


def pick_combo(ui, combo, text):
    """Open a combo field's popup and click the item ``text``."""
    ui.click_widget(combo)
    popup = ui.wait_until(
        lambda: combo._filter_popup if combo._filter_popup is not None
        and combo._filter_popup.isVisible() else None,
        message="The combo's popup didn't open")

    def coords():
        view = popup.list_view
        model = view.model()
        index = next((model.index(r, 0) for r in range(model.rowCount())
                      if model.index(r, 0).data() == text), None)
        assert index is not None, f"No {text!r} in the combo"
        view.scrollTo(index)
        point = view.viewport().mapToGlobal(view.visualRect(index).center())
        return point.x(), point.y()
    ui.click_coords(*ui.run_on_main(coords))
    ui.wait_until(lambda: combo.currentText() == text,
                  message=f"Picking {text!r} didn't select it")


def type_into(ui, field, text):
    """Replace the text of a Text field by typing ``text``."""
    ui.click_widget(field.widget)
    ui.hotkey('ctrl', 'a')
    if text:
        ui.type_text(text)
    else:
        ui.press('backspace')


def row_id(table, name):
    return sql.get_scalar(f"SELECT id FROM `{table}` WHERE name = ?", (name,))
