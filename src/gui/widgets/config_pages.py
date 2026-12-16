import json

from PySide6.QtWidgets import *
from PySide6.QtGui import QFont, Qt
from typing_extensions import override

from utils.helpers import block_signals, set_module_type, tr

from gui import system
from gui.gui_utils.custom_menu import CustomMenu
from gui.gui_utils.helpers import delete_after_dialogs, find_attribute, find_main
from gui.gui_utils.icon_button import IconButton
from gui.gui_utils.layouts import CVBoxLayout, CHBoxLayout
from gui.gui_utils.toggle_icon_button import ToggleIconButton
from utils import sql

from gui.widgets.config_collection import ConfigCollection


@set_module_type('Widgets')
class ConfigPages(ConfigCollection):
    can_add_pages = False
    param_schema = [
        {
            'text': 'Right to Left',
            'key': 'w_right_to_left',
            'type': bool,
            'default': False,
        },
        {
            'text': 'Bottom to Top',
            'key': 'w_bottom_to_top',
            'type': bool,
            'default': False,
        }
    ]

    def __init__(
        self,
        parent,
        align_left=False,
        right_to_left=False,
        bottom_to_top=False,
        button_kwargs=None,
        default_page=None,
    ):
        super().__init__(parent=parent)
        self.layout = CVBoxLayout(self)
        self.content = QStackedWidget(self)
        self.default_page = default_page
        self.align_left = align_left
        self.right_to_left = right_to_left
        self.bottom_to_top = bottom_to_top
        self.button_kwargs = button_kwargs
        self.content.currentChanged.connect(self.on_current_changed)
        self.unbuilt_pages = set()
        self.settings_sidebar = None
        # self.settings_sidebar = self.ConfigSidebarWidget(parent=self)
        # self.settings_sidebar.setContentsMargins(4,0,0,4)

    @override
    def build_schema(self):
        """Build the widgets of all pages from `self.pages`"""
        # # self.blockSignals(True)
        # page_selections = get_selected_pages(self)

        # Clear the main layout to prevent stacking
        # clear_layout(self.layout)

        # # remove settings sidebar
        # if getattr(self, 'settings_sidebar', None):
        #     self.layout.removeWidget(self.settings_sidebar)
        #     self.settings_sidebar.deleteLater()

        # if getattr(self, 'content_container', None):
        #     self.layout.removeWidget(self.content_container)
        #     self.content_container.deleteLater()
        #     self.content_container = None

        with block_signals(self.content, recurse_children=False):  # todo
            current = self.content.currentWidget()
            if current not in self.pages.values():
                replacement = next((p for p in self.pages.values() if type(p).__name__ == type(current).__name__), None)
                if replacement:
                    self.content.insertWidget(self.content.indexOf(current), replacement)
                    self.unbuilt_pages.add(replacement)
                    self.content.setCurrentWidget(replacement)

            # remove all widgets from the content stack
            for i in reversed(range(self.content.count())):
                remove_widget = self.content.widget(i)
                if remove_widget not in self.pages.values():
                    self.content.removeWidget(remove_widget)
                    self.unbuilt_pages.discard(remove_widget)
                    delete_after_dialogs(remove_widget)

            for i, (page_name, page) in enumerate(self.pages.items()):
                widget = self.content.widget(i)
                if widget != page:
                    self.content.insertWidget(i, page)
                    self.unbuilt_pages.add(page)

            # if self.default_page:
            #     default_page = self.pages.get(self.default_page)
            #     page_index = self.content.indexOf(default_page)
            #     self.content.setCurrentIndex(page_index)

        if self.settings_sidebar is None:
            self.settings_sidebar = self.ConfigSidebarWidget(parent=self)
            self.settings_sidebar.setContentsMargins(4,0,0,4)

            self.content_container = QWidget(self)
            layout = CHBoxLayout(self.content_container)
            if not self.right_to_left:
                layout.addWidget(self.settings_sidebar)
                layout.addWidget(self.content)
            else:
                layout.addWidget(self.content)
                layout.addWidget(self.settings_sidebar)

            self.layout.addWidget(self.content_container)

            if self.default_page:
                self.content.setCurrentWidget(self.pages.get(self.default_page))

        else:
            self.settings_sidebar.load()

        # self.settings_sidebar.load()

        # if page_selections:
        #     set_selected_pages(self, page_selections)
        # #     pass

        # if hasattr(self, 'after_init'):
        if hasattr(self, 'after_init'):
            self.after_init()
    
    def build_if_unbuilt(self, page):
        """Pages are built when they are first shown."""
        if page in self.unbuilt_pages:
            self.unbuilt_pages.remove(page)
            if hasattr(page, 'build_schema'):
                page.build_schema()

    @override
    def load(self):
        self.build_if_unbuilt(self.content.currentWidget())
        super().load()

    def get(self, page_name, default=None):
        """Get a page by its name."""
        return self.pages.get(page_name, default)

    def load_page(self, page_name):
        """Load a specific page by its name."""
        page = self.get(page_name)
        if page:
            if hasattr(page, 'load'):
                page.load()

    def goto_page(self, page_name):
        is_current = self.content.currentWidget() == self.pages[page_name]
        if is_current:
            return
        click_button = self.settings_sidebar.page_buttons.get(page_name)
        if click_button:
            click_button.click()

    def on_current_changed(self, _):
        self.load()
        self.update_breadcrumbs()
        self.update_page_map()
        self.update_attention()

    @override
    def set_page_attention(self, page_name, state):
        if self.settings_sidebar is None:
            return
        button = self.settings_sidebar.page_buttons.get(page_name)
        if isinstance(button, IconButton):
            button.notification_dot = state
            button.update()

    class ConfigSidebarWidget(QWidget):
        def __init__(self, parent):
            super().__init__(parent=parent)

            self.parent = parent
            self.main = find_main()
            self.setAttribute(Qt.WA_StyledBackground, True)
            self.setProperty("class", "sidebar")

            self.button_kwargs = dict(parent.button_kwargs or {})
            self.button_type = self.button_kwargs.pop('button_type', 'text')
            self.icon_size = self.button_kwargs.pop('icon_size', 25)
            self.page_buttons = {}

            self.layout = CVBoxLayout(self)
            self.layout.setContentsMargins(10, 0, 10, 0)
            self.button_group = QButtonGroup(self)
            self.button_group.buttonClicked.connect(self.on_button_clicked)

            self.new_page_btn = IconButton(parent=self, hover_icon_path=':/resources/icon-new-large.png',
                                           size=self.icon_size)
            self.new_page_btn.setMinimumWidth(25)
            self.new_page_btn.setVisible(parent.can_add_pages)
            self.new_page_btn.clicked.connect(parent.add_page)
            if self.button_type == 'text':
                self.new_page_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                self.new_page_btn.setFixedHeight(self.icon_size)
            else:
                self.new_page_btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Expanding)
            self.layout.addWidget(self.new_page_btn)
            self.layout.insertStretch(0 if parent.bottom_to_top else -1, 1)
            self.load()

        def load(self):
            pages = self.parent.pages
            keys = list(reversed(pages) if self.parent.bottom_to_top else pages)
            changed = keys != list(self.page_buttons)
            if changed:
                for key in self.page_buttons.keys() - pages.keys():
                    btn = self.page_buttons.pop(key)
                    self.button_group.removeButton(btn)
                    self.layout.removeWidget(btn)
                    btn.hide()
                    btn.deleteLater()

            offset = 2 if self.parent.bottom_to_top else 0
            icons = self.button_type == 'icon'
            for index, key in enumerate(keys):
                page = pages[key]
                label = getattr(page, 'display_name', key)
                btn = self.page_buttons.get(key)
                if btn is None:
                    if icons:
                        btn = ToggleIconButton(
                            parent=self,
                            icon_path=getattr(page, 'icon_path', ':/resources/icon-pages-large.png'),
                            size=self.icon_size,
                            tooltip=tr(label),
                            icon_path_checked=getattr(page, 'icon_path_checked', None),
                            target_when_checked=getattr(page, 'target_when_checked', None),
                            show_checked_background=getattr(page, 'show_checked_background', True),
                            checkable=True,
                        )
                        btn.setFixedSize(self.icon_size, self.icon_size)
                    else:
                        btn = self.Settings_SideBar_Button(parent=self, text=label, **self.button_kwargs)
                    self.page_buttons[key] = btn
                    self.button_group.addButton(btn, index)
                    btn.setContextMenuPolicy(Qt.CustomContextMenu)
                    btn.customContextMenuRequested.connect(lambda pos, key=key: self.show_context_menu(key))
                else:
                    if icons:
                        btn.setToolTip(tr(label))
                    else:
                        btn.setText(tr(label))
                    if not changed:
                        continue
                    self.button_group.setId(btn, index)

                # Keep the add button and stretch at the outside edge.
                slot = index + offset
                item = self.layout.itemAt(slot)
                if item is None or item.widget() is not btn:
                    self.layout.insertWidget(slot, btn)

            if changed:
                self.page_buttons = {key: self.page_buttons[key] for key in keys}

        def show_context_menu(self, page_key):
            button = self.page_buttons[page_key]
            is_pinnable = getattr(self.parent.pages[page_key], 'page_type', 'any') == 'any'
            pages_data = system.manager.modules.get_modules_in_folder('Pages', fetch_keys=('name', 'baked'))
            is_non_baked = any(name == page_key and baked == 0 for name, baked in pages_data)

            CustomMenu().show_popup_menu(parent=self, schema=[
                {
                    'text': 'Unpin',
                    'target': lambda: self.unpin_page(page_key),
                    'visibility_predicate': is_pinnable and isinstance(button, IconButton),
                },
                {
                    'text': 'Pin',
                    'target': lambda: self.pin_page(page_key),
                    'visibility_predicate': is_pinnable and isinstance(button, self.Settings_SideBar_Button),
                },
                {
                    'text': 'Delete',
                    'target': lambda: self.parent.delete_page(page_key),
                    'visibility_predicate': is_non_baked or find_attribute(self.parent, 'user_editing', False),
                },
            ])

        def toggle_page_pin(self, page_name, pinned):
            pinned_pages = sql.get_scalar("SELECT `value` FROM settings WHERE `field` = 'pinned_pages';")
            pinned_pages = set(json.loads(pinned_pages) if pinned_pages else [])

            if pinned:
                pinned_pages.add(page_name)
            elif page_name in pinned_pages:
                pinned_pages.remove(page_name)
            sql.execute("""UPDATE settings SET value = json(?) WHERE `field` = 'pinned_pages';""",
                        (json.dumps(list(pinned_pages)),))

            system.manager.config.load()
            app_config = system.manager.config
            self.main.main_pages.pages['settings'].load_config(app_config)
            # self.load()  # load this sidebar

        def pin_page(self, page_name):
            """Always called from page_settings.sidebar_menu"""
            self.toggle_page_pin(page_name, pinned=True)

            current_page = self.parent.content.currentWidget()
            pinning_page = self.parent.pages[page_name]
            is_current = current_page == pinning_page

            self.main.main_pages.build_schema()
            self.main.main_pages.pages['settings'].build_schema()

            if is_current:
                self.main.main_pages.goto_page(page_name)

        def unpin_page(self, page_name):
            """Always called from main_pages.sidebar_menu"""
            self.toggle_page_pin(page_name, pinned=False)

            current_page = self.parent.content.currentWidget()
            unpinning_page = self.parent.pages[page_name]
            is_current = current_page == unpinning_page

            # # if current page is the one being unpinned, switch to the system page, then switch to the unpinned page
            self.main.main_pages.build_schema()
            self.main.main_pages.pages['settings'].build_schema()

            if is_current:
                self.parent.goto_page('settings')
                self.main.main_pages.pages['settings'].goto_page(page_name)

        def on_button_clicked(self, button):
            button_index = self.button_group.id(button)
            current_index = self.parent.content.currentIndex()
            if self.parent.bottom_to_top:
                button_index = len(self.page_buttons) - 1 - button_index

            if button_index == current_index:
                page_object = self.parent.content.widget(button_index)
                checked_target = getattr(page_object, 'target_when_checked', None)
                if callable(checked_target):
                    checked_target()
            else:
                self.parent.content.setCurrentIndex(button_index)

            self.parent.update_page_map()
            
        class Settings_SideBar_Button(QPushButton):
            def __init__(self, parent, text='', text_size=13, align_left=False):
                super().__init__()
                self.setText(tr(text))
                self.setCheckable(True)
                self.setFlat(True)
                self.font = QFont()
                self.font.setPointSize(text_size)
                self.setFont(self.font)
                if align_left:
                    self.setProperty('class', 'align-left')

            def refresh_icon(self):
                pass  # todo clean