from PySide6.QtCore import QTimer
from PySide6.QtGui import QFont, QKeySequence, QShortcut, Qt
from PySide6.QtWidgets import QDialog, QLabel, QMenu, QPlainTextEdit, QVBoxLayout, QWidget

from gui.gui_utils.layouts import CHBoxLayout
from gui.gui_utils.helpers import find_main, get_selected_pages, set_selected_pages
from gui.gui_utils.icon_button import IconButton


def selected_page_names(widget):
    sel_pages = get_selected_pages(widget, incl_objects=True, stop_at_tree=True)
    return [getattr(p, 'display_name', p_name) for p_name, p in sel_pages.values() if p is not None]


def nav_history():
    main = find_main()
    history = getattr(main, 'nav_history', None)
    if type(history) is not NavHistory:  # missing, or from before a module reload
        main.nav_history = NavHistory(main)
        if history:
            main.nav_history.__dict__.update(history.__dict__)
    return main.nav_history


class NavHistory:
    """Back/forward history of the main window's page path."""
    max_entries = 100

    def __init__(self, main):
        self.main = main
        self.entries = []  # (page path, label)
        self.index = -1
        self.navigating = False

    def record(self, path):
        if self.entries and self.entries[self.index][0] == path:
            return
        entry = (path, '   >   '.join(selected_page_names(self.main.main_pages)))
        if self.navigating:
            self.entries[self.index] = entry
            return
        del self.entries[self.index + 1:]
        self.entries.append(entry)
        del self.entries[:-self.max_entries]
        self.index = len(self.entries) - 1
        self.refresh_breadcrumb()

    def can_go(self, step):
        return 0 <= self.index + step < len(self.entries)

    def go(self, step):
        if self.can_go(step):
            self.go_to(self.index + step)

    def go_to(self, index):
        self.index = index
        self.navigating = True
        set_selected_pages(self.main.main_pages, self.entries[index][0])
        QTimer.singleShot(0, lambda: setattr(self, 'navigating', False))  # after the deferred page map updates
        self.refresh_breadcrumb()

    def refresh_breadcrumb(self):
        page = self.main.main_pages.content.currentWidget()
        breadcrumb_widget = getattr(page, 'breadcrumb_widget', None)
        if breadcrumb_widget:
            breadcrumb_widget.update_nav_buttons()


class BreadcrumbWidget(QWidget):
    def __init__(self, parent, root_title=None):
        super().__init__(parent=parent)

        self.setFixedHeight(45)
        self.parent = parent
        self.root_title = root_title

        self.title_layout = CHBoxLayout(self)
        self.title_layout.setSpacing(20)
        self.title_layout.setContentsMargins(20, 0, 10, 0)

        nav_layout = CHBoxLayout()
        nav_layout.setSpacing(2)
        self.back_btn = self.NavButton(self, step=-1, icon_path=':/resources/icon-arrow-left.png')
        self.forward_btn = self.NavButton(self, step=1, icon_path=':/resources/icon-arrow-right.png')
        nav_layout.addWidget(self.back_btn)
        nav_layout.addWidget(self.forward_btn)
        self.title_layout.addLayout(nav_layout)

        QShortcut(QKeySequence.Back, self, lambda: nav_history().go(-1))
        QShortcut(QKeySequence.Forward, self, lambda: nav_history().go(1))

        self.label = QLabel(root_title)
        self.font = QFont()
        self.font.setPointSize(15)
        self.label.setFont(self.font)

        self.title_layout.addWidget(self.label)

        # self.edit_btn = IconButton(
        #     parent=self,
        #     icon_path=':/resources/icon-edit.png',
        #     tooltip='Edit this page'
        # )
        # self.edit_btn.setFixedSize(25, 25)
        # self.edit_btn.clicked.connect(self.edit_page)
        # self.edit_btn.hide()
        #
        # self.finish_btn = IconButton(
        #     parent=self,
        #     icon_path=':/resources/icon-tick.svg',
        #     tooltip='Finish editing'
        # )
        # self.finish_btn.setFixedSize(25, 25)
        # self.finish_btn.clicked.connect(self.finish_edit)
        # self.finish_btn.hide()

        self.viz_btn = IconButton(
            parent=self,
            icon_path=':/resources/icon-eye.png',
            tooltip='Show agent visualisation'
        )  # temp: preview agent visualisation
        self.viz_btn.setFixedSize(25, 25)
        self.viz_btn.setProperty('borderless', True)
        self.viz_btn.clicked.connect(self.show_page_visualisation)
        self.viz_btn.hide()

        # self.title_layout.addWidget(self.edit_btn)
        self.title_layout.addWidget(self.viz_btn)
        # self.title_layout.addWidget(self.finish_btn)

    def load(self):
        page_names = [self.root_title] + selected_page_names(self.parent)
        breadcrumb_text = '   >   '.join(page_names)
        if breadcrumb_text:
            self.label.setText(breadcrumb_text)
        self.update_nav_buttons()

    def update_nav_buttons(self):
        self.back_btn.update_state()
        self.forward_btn.update_state()

    class NavButton(IconButton):
        def __init__(self, parent, step, icon_path):
            super().__init__(parent=parent, icon_path=icon_path, size=25, target=lambda: nav_history().go(step))
            self.setFixedSize(25, 25)
            self.setProperty('borderless', True)
            self.step = step
            self.setContextMenuPolicy(Qt.CustomContextMenu)
            self.customContextMenuRequested.connect(self.show_history_menu)

        def update_state(self):
            history = nav_history()
            can_go = history.can_go(self.step)
            self.setEnabled(can_go)
            direction = 'Back' if self.step < 0 else 'Forward'
            self.setToolTip(f'{direction}: {history.entries[history.index + self.step][1]}\nRight-click to show history' if can_go else direction)

        def show_history_menu(self, pos):
            history = nav_history()
            end = -1 if self.step < 0 else len(history.entries)
            menu = QMenu(self)
            for index in range(history.index + self.step, end, self.step)[:15]:
                menu.addAction(history.entries[index][1]).triggered.connect(lambda _=False, i=index: history.go_to(i))
            menu.exec(self.mapToGlobal(pos))

    # def edit_page(self):  # todo
    #     main = find_main()
    #     page_widget = self.parent
    #     module_name = None
    #     for name, page in main.main_pages.pages.items():
    #         if page is page_widget:
    #             module_name = name
    #             break
    #     if not module_name:
    #         return
    #
    #     if hasattr(page_widget, 'toggle_widget_edit'):
    #         page_widget.toggle_widget_edit(True)
    #
    #     from gui.pages.modules import PageEditor
    #     if getattr(main, 'module_popup', None):
    #         main.module_popup.close()
    #         main.module_popup = None
    #     main.module_popup = PageEditor(main, module_name)
    #     main.module_popup.load()
    #     main.module_popup.show()
    #     self.edit_btn.hide()
    #     self.finish_btn.show()
    #
    # def finish_edit(self):
    #     page_widget = self.parent
    #     if hasattr(page_widget, 'toggle_widget_edit'):
    #         page_widget.toggle_widget_edit(False)
    #
    #     main = find_main()
    #     if getattr(main, 'module_popup', None):
    #         main.module_popup.close()
    #         main.module_popup = None
    #
    #     self.finish_btn.hide()
    #     self.edit_btn.show()

    def enterEvent(self, event):
        # user_editing = find_attribute(self.parent, 'user_editing', False)
        # if user_editing:
        #     self.finish_btn.show()
        #     return
        #
        # allow_db = sql.get_scalar("""
        #     SELECT json_extract(value, '$."system.allow_importing_db_modules"')
        #     FROM settings WHERE field = 'app_config'
        # """)
        # module_id = find_attribute(self.parent, 'module_id')
        # can_edit = module_id is not None and allow_db
        # if can_edit:
        #     self.edit_btn.show()
        #     self.finish_btn.hide()
        self.viz_btn.show()

    def leaveEvent(self, event):
        # self.edit_btn.hide()
        self.viz_btn.hide()

    def show_page_visualisation(self):  # temp: preview agent visualisation
        dialog = QDialog(self)
        dialog.setWindowFlags(
            Qt.Window
            | Qt.WindowTitleHint
            | Qt.WindowSystemMenuHint
            | Qt.WindowCloseButtonHint
            | Qt.WindowStaysOnTopHint
        )
        dialog.setWindowTitle('Agent visualisation')
        layout = QVBoxLayout(dialog)
        text_box = QPlainTextEdit(dialog)
        text_box.setReadOnly(True)
        text_box.setPlainText(find_main().main_pages.get_agent_visualisation([]))
        layout.addWidget(text_box)
        dialog.resize(600, 500)
        dialog.exec()
