
import asyncio
import gc
import importlib
import inspect
import io
import json
import logging
import os
import shutil
import sys
import threading
import time
import traceback
import warnings

import qasync
from PySide6.QtWidgets import *
from PySide6.QtCore import QEvent, QThreadPool, QTimer
from PySide6.QtGui import QColor, QIcon, QPixmap, QTextCursor, Qt
from typing_extensions import override


from utils.sql_upgrade import upgrade_script
from utils.helpers import display_message_box, display_message, exec_non_modal, llm_tool, load_language
from utils import process
from utils import console_log
from utils import module_mirror
from plugins.workflows.utils.workflows import get_avatar_paths_from_config
from gui.edit_context import EditContextFilter
from gui.gui_utils import style
from gui.widgets.config_pages import ConfigPages
from gui.gui_utils.helpers import (
    clear_layout, colorize_pixmap, delete_after_dialogs, retranslate, safe_single_shot, set_selected_pages,
)
from gui.gui_utils.custom_menu import CustomMenu
from gui.gui_utils.icon_button import IconButton
from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout
from gui.gui_utils.new_item_dialog import NewNamedItemDialog
from gui.gui_utils.frameless_resize_mixin import FramelessResizeMixin
from gui.gui_utils.notifications import NotificationManager

from gui import system

logger = logging.getLogger(__name__)

os.environ["QT_OPENGL"] = "software"

loop = None


class SystemManager:
    def __init__(self):
        self._main_gui = None

        from core.managers.modules import ModuleManager
        self.modules = ModuleManager(system=self)
        # Managers will be populated here
        # self.apis = APIManager
        # self.agents = AgentManager
        # ....
    
    def reload_managers(self):
        """Create missing managers and rebuild those whose module was
        reloaded, letting a rebuilt one `take_over()` its old instance.
        Returns the managers it created or rebuilt."""
        from core.managers.modules import ModuleManager
        if type(self.modules) is not ModuleManager:
            signals = self.modules.signals
            self.modules = ModuleManager(system=self)
            self.modules.signals = signals
        self.modules.load()
        custom_managers = self.modules.get_modules_in_folder(
            module_type='Managers',
            fetch_keys=('name', 'class',)
        )
        built = []
        for name, mgr in custom_managers:
            old = self.__dict__.get(name)
            if not mgr or name == 'modules' or type(old) is mgr:
                continue
            new = mgr(self)
            if old is not None and hasattr(old, 'signals'):
                new.signals = old.signals  # keeps the widgets connected to it
            if old is not None and hasattr(new, 'take_over'):
                new.take_over(old)
            setattr(self, name, new)
            built.append(new)
        return built

    def load(self):
        self.reload_managers()

        for name, mgr in self.__dict__.items():
            if name.startswith('_') or name == 'modules':
                continue
            logger.info('Loading manager: %s', name)
            mgr.load()

    def load_manager(self, manager_name):
        mgr = getattr(self, manager_name, None)
        if mgr:
            mgr.load()

    def restart(self):
        """Quit the app and relaunch it in a fresh process."""
        from utils.process import restart_app
        restart_app()


class TOSDialog(QDialog):
    def __init__(self):
        super().__init__()

        self.setWindowTitle("Terms of Use")
        self.setWindowIcon(QIcon(':/resources/icon.png'))
        self.setMinimumSize(300, 350)
        self.resize(300, 350)

        self.setWindowFlags(
            Qt.Window
            | Qt.WindowTitleHint
            | Qt.WindowSystemMenuHint
            | Qt.WindowCloseButtonHint
            | Qt.WindowStaysOnTopHint
        )

        layout = QVBoxLayout(self)

        self.tos_label = QTextEdit("""
The material embodied in this software is provided to you "as-is" and without warranty of any kind, express, implied or otherwise, including without limitation, any warranty of fitness for a particular purpose. 
In no event shall Agent Pilot or it's creators be liable to you or anyone else for any direct, special, incidental, indirect or consequential damages of any kind, or any damages whatsoever, including but not limited to, loss of profit, loss of use, savings or revenue, or the claims of third parties, whether or not Agent Pilot creators have been advised of the possibility of such loss, however caused and on any theory of liability, arising out of or in connection with the possession, use or performance of this software.
"""
                                )
        self.tos_label.setReadOnly(True)
        self.tos_label.setFrameStyle(QFrame.NoFrame)

        layout.addWidget(self.tos_label)

        h_layout = QHBoxLayout()
        h_layout.addStretch(1)

        self.decline_button = QPushButton("Decline")
        self.decline_button.setFixedWidth(100)
        self.decline_button.clicked.connect(self.reject)
        h_layout.addWidget(self.decline_button)

        self.agree_button = QPushButton("Agree")
        self.agree_button.setFixedWidth(100)
        self.agree_button.clicked.connect(self.accept)
        h_layout.addWidget(self.agree_button)

        layout.addLayout(h_layout)


class WelcomeDialog(QDialog):
    def __init__(self):
        super().__init__()
        from utils import sql
        from plugins.workflows.members.base import acp_members

        self.setObjectName('formDialog')
        self.setProperty('class', 'welcome-dialog')
        self.setWindowTitle('Welcome')
        self.setWindowIcon(QIcon(':/resources/icon.png'))
        self.setFixedWidth(560)
        self.setWindowFlags(
            Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

        logo = QLabel()
        logo.setPixmap(QPixmap(':/resources/icon.png').scaled(
            44, 44, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        title = QLabel('Welcome to Agent Pilot')
        title.setObjectName('dialogTitle')
        detail = QLabel('Install an agent harness or add an API key to get started.')
        detail.setObjectName('dialogDetail')
        detail.setWordWrap(True)
        title_layout = CVBoxLayout()
        title_layout.setSpacing(2)
        title_layout.addWidget(title)
        title_layout.addWidget(detail)
        close_btn = IconButton(
            parent=self, icon_path=':/resources/close.png',
            size=18, target=self.reject)
        close_btn.setProperty('class', 'plain-button')
        header = CHBoxLayout()
        header.setSpacing(14)
        header.addWidget(logo)
        header.addLayout(title_layout, 1)
        header.addWidget(close_btn, 0, Qt.AlignTop)

        self.harness_btn = self.mode_button('Harnesses', ':/resources/icon-agent.png')
        self.keys_btn = self.mode_button('API Keys', ':/resources/icon-eye-cross.png')
        self.harness_btn.setChecked(True)
        mode_group = QButtonGroup(self)
        mode_group.addButton(self.harness_btn)
        mode_group.addButton(self.keys_btn)
        mode_group.buttonClicked.connect(lambda _: self.refresh())
        mode_row = CHBoxLayout()
        mode_row.setSpacing(8)
        mode_row.addWidget(self.harness_btn)
        mode_row.addWidget(self.keys_btn)

        self.harness_page = QWidget()
        harness_layout = CVBoxLayout(self.harness_page)
        harness_layout.setSpacing(8)
        self.harness_group = QButtonGroup(self)
        home = os.path.expanduser('~')
        for cls in acp_members().values():
            path = shutil.which((cls.command or (cls.agent_name.lower(),))[0])
            if path and path.startswith(home + os.sep):
                path = '~' + path[len(home):]
            hint = cls.install_hint
            status_lbl = QLabel('Installed' if path else 'Not Found')
            status_lbl.setObjectName('dialogSuccess' if path else 'dialogError')
            detail_lbl = QLabel(path or (hint.split('`')[1] if '`' in hint else hint))
            detail_lbl.setObjectName('dialogDetail')
            row_btn = self.mode_button()
            row_btn.setEnabled(bool(path))
            row_btn.setChecked(bool(path) and not self.harness_group.checkedButton())
            self.harness_group.addButton(row_btn)
            row = CHBoxLayout(row_btn)
            row.setContentsMargins(15, 11, 15, 11)
            row.setSpacing(12)
            row.addWidget(QLabel(cls.agent_name))
            row.addWidget(status_lbl)
            row.addWidget(detail_lbl, 1)
            default_lbl = QLabel('Set as default')
            default_lbl.setObjectName('welcomeDefault')
            row.addWidget(default_lbl)
            default_lbl.setVisible(row_btn.isChecked())
            row_btn.toggled.connect(default_lbl.setVisible)
            row_btn.setMinimumHeight(row.sizeHint().height())
            harness_layout.addWidget(row_btn)

        self.api_combo = QComboBox()
        self.api_combo.setFixedWidth(150)
        apis = sql.get_results(
            "SELECT id, name, api_key FROM apis ORDER BY api_key = '', name")
        for api_id, name, api_key in apis:
            self.api_combo.addItem(name + (' ✓' if api_key else ''), api_id)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.Password)
        self.key_edit.setPlaceholderText('API key')
        self.key_edit.textChanged.connect(
            lambda text: self.save_btn.setEnabled(bool(text.strip())))
        self.key_edit.returnPressed.connect(self.save_key)
        self.save_btn = QPushButton('Save')
        self.save_btn.setProperty('class', 'dialog-button')
        self.save_btn.setAutoDefault(False)
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self.save_key)
        key_row = CHBoxLayout()
        key_row.setSpacing(8)
        key_row.addWidget(self.api_combo)
        key_row.addWidget(self.key_edit, 1)
        key_row.addWidget(self.save_btn)
        self.status_lbl = QLabel()
        self.status_lbl.setObjectName('dialogDetail')
        self.status_lbl.hide()
        self.keys_page = QWidget()
        keys_layout = CVBoxLayout(self.keys_page)
        keys_layout.addLayout(key_row)
        keys_layout.addSpacing(6)
        keys_layout.addWidget(self.status_lbl)

        self.continue_btn = QPushButton('Continue')
        self.continue_btn.setProperty('class', 'dialog-button')
        self.continue_btn.setProperty('primary', True)
        self.continue_btn.setAutoDefault(False)
        self.continue_btn.clicked.connect(self.accept)
        button_row = CHBoxLayout()
        button_row.addStretch(1)
        button_row.addWidget(self.continue_btn)

        card = QFrame()
        card.setObjectName('welcomeCard')
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(30)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 160))
        card.setGraphicsEffect(shadow)
        card_layout = CVBoxLayout(card)
        card_layout.setContentsMargins(28, 24, 28, 24)
        card_layout.addLayout(header)
        card_layout.addSpacing(22)
        card_layout.addLayout(mode_row)
        card_layout.addSpacing(18)
        card_layout.addWidget(self.harness_page)
        card_layout.addWidget(self.keys_page)
        card_layout.addSpacing(22)
        card_layout.addLayout(button_row)

        self.layout = CVBoxLayout(self)
        self.layout.setContentsMargins(20, 20, 20, 20)
        self.layout.addWidget(card)

        self.refresh()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.windowHandle().startSystemMove()

    def mode_button(self, text='', icon_path=None):
        btn = QPushButton(text)
        btn.setProperty('class', 'new-project-mode')
        if icon_path:
            btn.setIcon(QIcon(colorize_pixmap(QPixmap(icon_path))))
        btn.setCheckable(True)
        btn.setCursor(Qt.PointingHandCursor)
        return btn

    def refresh(self):
        keys = self.keys_btn.isChecked()
        self.harness_page.setVisible(not keys)
        self.keys_page.setVisible(keys)
        if keys:
            self.key_edit.setFocus()
        self.layout.activate()
        self.adjustSize()

    def save_key(self):
        key = self.key_edit.text().strip()
        if not key:
            return
        try:
            system.manager.apis.save_credential(self.api_combo.currentData(), 'api_key', key)
        except Exception:
            self.status_lbl.setText('Check the OS keyring or enter a $VARIABLE reference.')
            self.status_lbl.show()
            return
        system.manager.apis.load()
        system.manager.models.load()
        system.manager.providers.load()
        name = self.api_combo.currentText().removesuffix(' ✓')
        self.api_combo.setItemText(
            self.api_combo.currentIndex(), f'{name} ✓')
        self.key_edit.clear()
        self.status_lbl.setText(f'Saved the {name} key.')
        self.status_lbl.show()


class TitleButtonBar(CustomMenu):
    def __init__(self, parent):
        super().__init__(parent=parent)
        self.icon_size = 12
        self.schema = [
            {
                'text': 'Minimize',
                'icon_path': ':/resources/icon-minimize.png',
                'target': self.minimizeApp,
            },
            {
                'text': 'Maximize',
                'icon_path': ':/resources/icon-maximize.png',
                'target': self.maximizeApp,
            },
            {
                'text': 'Close',
                'icon_path': ':/resources/close.png',
                'target': self.closeApp,
            },
        ]
        self.create_toolbar()

    def minimizeApp(self):
        self.window().showMinimized()

    def maximizeApp(self):
        if self.window().isMaximized():
            self.window().showNormal()
        else:
            self.window().showMaximized()

    def closeApp(self):
        self.window().close()


class MainPages(ConfigPages):
    _ap_llm_tool_root = True
    can_add_pages = True

    def __init__(self, parent):
        super().__init__(
            parent=parent,
            default_page='chat',
            right_to_left=True,
            bottom_to_top=True,
            button_kwargs=dict(
                button_type='icon',
                icon_size=50
            ),
        )
        self.parent = parent
        self.main = parent
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        from plugins.projects.utils.sync import snapshot_mtimes
        self.loaded_mtimes = snapshot_mtimes()

        self.build_schema()

    def on_current_changed(self, index):
        super().on_current_changed(index)
        central = self.main.central
        central.setProperty(
            'chat', self.content.currentWidget() is self.pages.get('chat'))
        central.style().unpolish(central)
        central.style().polish(central)

    @llm_tool(
        description='View the app UI as text, with the tools of each widget',
        params={},
    )
    def view_ui(self, refs):
        return self.get_agent_visualisation(refs)

    @llm_tool(
        description='Quit the app and relaunch it in a fresh process, then '
                    'continue this chat. Only use it when you still have work '
                    'to do after the restart, e.g. testing your changes. '
                    'Otherwise just finish responding: changed modules are '
                    'reloaded, or a restart offered, when you finish.',
    )
    def restart_app(self):
        self.main.save_page_editor()
        process.restart_app()

    @llm_tool(
        description="Read the end of the app's console log (prints, logs and tracebacks)",
        params={'lines': 'Number of lines from the end to return'},
    )
    def read_console(self, lines: int = 200):
        return console_log.tail(lines)

    @llm_tool(
        description='Show the current stack of every thread and pending '
                    'asyncio task in the app, e.g. to find what a hang or a '
                    'stalled run is waiting on',
        params={},
    )
    def dump_stacks(self):
        thread_names = {thread.ident: thread.name for thread in threading.enumerate()}
        sections = [
            f'Thread {thread_names.get(ident, ident)}:\n' + ''.join(traceback.format_stack(frame))
            for ident, frame in sys._current_frames().items()
        ]
        for task in asyncio.all_tasks():
            output = io.StringIO()
            task.print_stack(file=output)
            sections.append(output.getvalue())
        return '\n'.join(sections)

    @llm_tool(
        name='reload_modules',
        description='Reload all modules and rebuild the GUI in place, then '
                    'continue this chat. Use only when you still have work '
                    'to do after the reload, eg. testing your changes.\n'
                    'Call it on its own, not together with other tool calls',
    )
    def reload_modules_and_resume(self):
        asyncio.ensure_future(self.main.reload_and_resume())

    def get_registered_modules(self):
        return {
            inspect.getmodule(obj)
            for controller in system.manager.modules.type_controllers.values()
            for _, obj in controller.get_modules(fetch_keys=('name', 'class'))
        }

    # @llm_tool(description='Reload all modules and rebuild the GUI in place')
    def reload_modules(self):
        from gui.gui_utils.helpers import get_selected_pages
        from plugins.projects.utils.sync import (
            changed_files, is_project_module, reload_stale, snapshot_mtimes,
        )
        # from plugins.projects.utils.sync import get_modified_module_files, sync_file_to_db
        # modified_files = get_modified_module_files()
        # if not modified_files:
        #     return
        # for file_path in modified_files:
        #     sync_file_to_db(file_path)
        from utils import sql
        mtimes = snapshot_mtimes()
        # A frozen build's deleted mirror files are restored, not their modules deleted
        deleted = set() if module_mirror.is_active() else self.loaded_mtimes.keys() - mtimes.keys()
        for controller in system.manager.modules.type_controllers.values():
            for name, entry in list(controller.items()):
                module = inspect.getmodule(entry[4])
                path = getattr(module, '__file__', None)
                if path and os.path.abspath(path) in deleted:
                    del controller[name]
                    sys.modules.pop(module.__name__)
                    sql.execute("DELETE FROM modules WHERE id = ?", (entry[0],))
        registered_modules = self.get_registered_modules()
        changed = changed_files(self.loaded_mtimes, mtimes)
        if module_mirror.is_active():
            module_mirror.load_changed_modules(changed)
        reloaded = reload_stale(
            filter(is_project_module, registered_modules), changed)
        self.loaded_mtimes = mtimes
        importlib.invalidate_caches()
        for manager in system.manager.reload_managers():
            manager.load()
        selections = get_selected_pages(self)
        self.build_schema(reloaded)
        if 'settings' in self.pages:
            self.pages['settings'].build_schema(reloaded)
        set_selected_pages(self, selections)
        self.load()

        start = time.perf_counter()
        self.main.apply_stylesheet()
        print(f'TIMING reload apply_stylesheet: {time.perf_counter() - start:.3f}s', file=sys.stderr)

        popup = self.main.module_popup
        if popup and popup.isVisible():
            popup_selections = get_selected_pages(popup.project_widget)
            scroll_bar = popup.tasks_tree.config_widget.message_collection.scroll_area.verticalScrollBar()
            from_bottom = scroll_bar.maximum() - scroll_bar.value()
            self.main.module_popup = None
            self.main.open_page_editor()
            set_selected_pages(self.main.module_popup.project_widget, popup_selections)
            self.main.module_popup.tasks_tree.config_widget.restore_scroll_pos = from_bottom
            self.main.module_popup.setGeometry(popup.geometry())
            popup.close()
            delete_after_dialogs(popup)

    @override
    def build_schema(self, reloaded=()):
        from utils import sql
        pinned_pages: list = sql.get_scalar(
            "SELECT `value` FROM settings WHERE `field` = 'pinned_pages';",
            load_json=True
        )
        page_definitions = system.manager.modules.get_modules_in_folder(
            module_type='Pages',
            fetch_keys=('id', 'name', 'class',),
        )
        page_definitions = [  # filter out pages that are not main or pinned
            (module_id, module_name, page_class)
            for module_id, module_name, page_class in page_definitions
            if getattr(page_class, 'page_type', 'any') == 'main'
            or (getattr(page_class, 'page_type', 'any') == 'any' and module_name in pinned_pages)
        ]
        preferred_order = ['chat', 'contexts', 'agents', 'blocks', 'tools', 'projects', 'files', 'tasks']
        locked_below = ['settings']
        locked_above = ['chat', 'contexts', 'agents', 'blocks', 'tools', 'projects', 'files', 'tasks']
        order_column = 1
        if preferred_order:
            order_idx = {name: i for i, name in enumerate(preferred_order)}
            page_definitions.sort(key=lambda x: order_idx.get(x[order_column], len(preferred_order)))
        
        # sort so locked_below are at the bottom
        page_definitions.sort(key=lambda x: x[1] in locked_below)

        new_pages = {}
        for page_name in locked_above:
            if page_name in self.pages and page_name in [page[1] for page in page_definitions]:
                new_pages[page_name] = self.pages[page_name]
        for module_id, module_name, page_class in page_definitions:
            try:
                existing_page = self.pages.get(module_name, None)
                if existing_page and type(existing_page) is page_class and not any(
                    type(w).__module__ in reloaded
                    for w in existing_page.findChildren(QWidget)
                ):
                    new_pages[module_name] = existing_page
                    continue

                page = page_class(parent=self)
                setattr(page, 'module_id', module_id)
                if existing_page and getattr(existing_page, 'user_editing', False):
                    setattr(page, 'user_editing', True)

                if hasattr(page, 'add_breadcrumb_widget') and getattr(page, 'show_breadcrumbs', True):
                    page.add_breadcrumb_widget()

                new_pages[module_name] = page

            except Exception as e:
                from gui.gui_utils.helpers import record_page_load_error
                record_page_load_error(module_name)
                display_message(f"Error loading page '{module_name}': {e}", 'Error', QMessageBox.Warning)

        for page_name in locked_below:
            if page_name in self.pages and page_name in [page[1] for page in page_definitions]:
                new_pages[page_name] = self.pages[page_name]

        self.pages = new_pages

        super().build_schema()

        self.settings_sidebar.setFixedWidth(70)

    def add_page(self):
        dialog = NewNamedItemDialog(
            self, 'New Page', 'Create a new page',
            description_placeholder='What should the page do? An agent '
                                    'will build it in the page editor',
        )
        if exec_non_modal(dialog) != QDialog.Accepted:
            return
        text, description = dialog.name, dialog.description

        system.manager.modules.add(name=text, module_type='Pages')
    
        self.build_schema()
        # main.page_settings.build_schema()
        self.settings_sidebar.toggle_page_pin(text, True)
        page_btn = self.settings_sidebar.page_buttons.get(text, None)
        if page_btn:
            page_btn.click()
            self.edit_page(text)
        if description:
            self.main.ask_page_editor(
                f'Build the new page "{text}": {description}')


class Main(FramelessResizeMixin, QMainWindow):

    def __init__(self):
        super().__init__()

        self.edit_context = EditContextFilter(self)
        QApplication.instance().installEventFilter(self.edit_context)

        self.init_frameless_resize(margin=10)

        self.setWindowTitle('AgentPilot')
        self.setWindowIcon(QIcon(':/resources/icon.png'))

        # self.main = self  # workaround for bubbling up

        self.threadpool = QThreadPool()

        self.central = QWidget()
        self.central.setProperty("class", "central")
        self.setCentralWidget(self.central)
        self.layout = QVBoxLayout(self.central)

        self.setMouseTracking(True)
        self.setAcceptDrops(True)

        self.title_bar = TitleButtonBar(parent=self)
        self.history_menu_btn = QPushButton('⋮', self)
        self.history_menu_btn.setFixedSize(24, 24)
        self.history_menu_btn.setFlat(True)
        self.history_menu_btn.setToolTip('Menu')
        self.history_menu = QMenu(self)
        self.history_menu.addAction('Edit').setEnabled(False)
        self.history_menu_btn.clicked.connect(self.show_history_menu)
        self.module_popup = None

        # Initialize the notification manager
        self.notification_manager = NotificationManager(self)
        self.notification_manager.show()
        self.install_error_hooks()

        auto_trigger = None
        if os.environ.get('AP_RUN_TESTS'):
            self._switch_to_dummy_db(filename='test_data.db')
            auto_trigger = self.run_tests
        elif os.environ.get('AP_RUN_DEMO'):
            self._switch_to_dummy_db(filename='demo_data.db')
            auto_trigger = self.run_demo

        # BaseManager constructors can create tables. Install the fixture and
        # complete upgrades before opening a manager on a first launch.
        self.check_db()
        system.manager = SystemManager()
        system.manager._main_gui = self
        if auto_trigger is not None:
            self._reset_dummy_db()
        self.init_app()

        # from core.actions import base as undo_history
        # undo_history.load()

        # self.undo_shortcut = QShortcut(QKeySequence.StandardKey.Undo, self)
        # self.undo_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        # self.undo_shortcut.activated.connect(lambda: self.on_undo_shortcut(redo=False))
        # self.redo_shortcut = QShortcut(QKeySequence('Ctrl+Shift+Z'), self)
        # self.redo_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        # self.redo_shortcut.activated.connect(lambda: self.on_undo_shortcut(redo=True))

        if auto_trigger is not None:
            # init_app() must run and confirm TOS accepted before running test or demo
            def start_run():
                try:
                    auto_trigger()
                except Exception:
                    logger.exception('Could not start disposable run')
                    QApplication.instance().exit(1)
            QTimer.singleShot(1500, start_run)

        # Create tray icon (required for notifications)
        self.tray = QSystemTrayIcon()
        self.tray.setIcon(QIcon(':/resources/icon.png'))
        self.tray.show()

        safe_single_shot(2000, system.manager.daemons.start_all_daemons)
        safe_single_shot(0, self.resume_running_chats)
        if console_log.crash_log_path and auto_trigger is None:
            safe_single_shot(0, self.offer_crash_investigation)

    def install_error_hooks(self):
        """Show every uncaught exception as an error notification, whichever thread or task raised it."""
        loop = asyncio.get_event_loop()

        def show(exc):
            try:
                self.notification_manager.show_error(exc)
            except Exception:
                traceback.print_exc()

        def show_error(exc):
            if isinstance(exc, Exception) and not loop.is_closed():
                loop.call_soon_threadsafe(show, exc)

        sys.excepthook = lambda t, e, tb, hook=sys.excepthook: (hook(t, e, tb), show_error(e))
        threading.excepthook = lambda args, hook=threading.excepthook: (hook(args), show_error(args.exc_value))
        loop.set_exception_handler(
            lambda loop, context: (loop.default_exception_handler(context), show_error(context.get('exception'))))

    def offer_crash_investigation(self):
        answer = display_message_box(
            icon=QMessageBox.Warning,
            title='Crash detected',
            text='The app crashed the last time it ran. Do you want an agent to investigate why?',
            buttons=QMessageBox.Yes | QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.ask_page_editor(
            f'The app crashed the last time it ran. Its console log, ending '
            f'with the crash dump, is at {console_log.crash_log_path}. '
            f'Investigate why it crashed.'
        )

    def paste_edit_context(self, message):
        """Leave the clicked widget's context in the application chat draft."""
        if not self.module_popup or not self.module_popup.isVisible():
            self.open_page_editor()
        editor = self.module_popup
        if editor.isMinimized():
            editor.showNormal()
        editor.raise_()
        editor.activateWindow()
        chats = editor.tasks_tree
        chats.parent.goto_page('Chat')
        box = chats.config_widget.input_widget.message_text
        if not chats.get_selected_item_id() or not box.isVisible():
            chats.add_item()
        cursor = box.textCursor()
        cursor.movePosition(QTextCursor.End)
        prefix = '' if cursor.atBlockStart() else '\n\n'
        cursor.insertText(prefix + message + '\n\n')
        box.setTextCursor(cursor)
        box.setFocus()

    def ask_page_editor(self, message):
        """Send `message` to a new chat in the page editor."""
        self.open_page_editor()
        tasks_tree = self.module_popup.tasks_tree
        tasks_tree.add_item()
        chat_widget = tasks_tree.config_widget
        chat_widget.input_widget.message_text.setPlainText(message)
        chat_widget.on_send_message()

    def running_chats(self):
        """Ids of the running chats and tasks, the runs that can be resumed.
        A `STUDIO` run delivers its result to its caller, so it can't be."""
        from utils import sql
        return [
            context_id for context_id in system.manager.runs.runs
            if sql.get_scalar("SELECT kind FROM contexts WHERE id = ?", (context_id,)) != 'STUDIO'
        ]

    def save_running_chats(self):
        from utils import sql
        runs = system.manager.runs
        queued = {cid: q for cid in runs.held.keys() | runs.runs.keys() if (q := sum(runs.queued(cid), []))}
        for field, value in (('running_chats', self.running_chats()), ('queued_messages', queued)):
            sql.execute("DELETE FROM settings WHERE field = ?", (field,))
            sql.execute("INSERT INTO settings (field, value) VALUES (?, ?)", (field, json.dumps(value)))

    def resume_running_chats(self):
        from utils import sql
        context_ids = sql.get_scalar(
            "SELECT value FROM settings WHERE field = 'running_chats'",
            load_json=True,
        ) or []
        queued = sql.get_scalar(
            "SELECT value FROM settings WHERE field = 'queued_messages'",
            load_json=True,
        ) or {}
        sql.execute("DELETE FROM settings WHERE field IN ('running_chats', 'queued_messages')")
        for context_id, held in queued.items():
            system.manager.runs.held[int(context_id)] = held
            system.manager.runs.signals.item_updated.emit(int(context_id))
        if not system.manager.config.get('system.resume_chats_on_startup', True):
            return
        for context_id in context_ids:
            asyncio.ensure_future(self.resume_chat(
                context_id, 'The app was restarted.',
            ))

    async def reload_and_resume(self):
        """Stop the running chats, reload all modules, then resume the chats
        on the reloaded code. Chats in a live voice session keep running, so
        the call isn't ended."""
        runs = system.manager.runs
        context_ids = [
            context_id for context_id in self.running_chats()
            if not system.manager.live.open_clients(runs.runs[context_id].workflow)
        ]
        await self.stop_chats(context_ids)
        self.main_pages.reload_modules()
        for context_id in context_ids:
            asyncio.ensure_future(self.resume_chat(
                context_id, 'Modules were reloaded. Continue where you left off.',
            ))

    async def stop_chats(self, context_ids):
        """Stop the chats so their turns end cleanly, keeping their held
        messages for when they're resumed."""
        runs = system.manager.runs
        for context_id in context_ids:
            runs.stop(context_id, keep_held=True)
        while any(runs.is_running(context_id) for context_id in context_ids):
            await asyncio.sleep(0.1)

    async def restart_when_idle(self, context_id):
        """Restart once the chat has finished, so it isn't resumed after the
        restart."""
        while system.manager.runs.is_running(context_id):
            await asyncio.sleep(0.1)
        self.main_pages.restart_app()

    async def resume_chat(self, context_id, message):
        """Continue a chat's run with a message from its first member, as
        `send_message` does."""
        from utils import sql
        from plugins.workflows.members.workflow import Workflow
        kind =sql.get_scalar("SELECT kind FROM contexts WHERE id = ?", (context_id,))
        if kind is None:
            return
        workflow = Workflow(main=self, context_id=context_id, kind=kind)
        member_id = next(iter(workflow.members))
        workflow.save_message('system', message, member_id=member_id)
        widget = system.manager.runs.get_display(context_id)
        if widget and widget.workflow.context_id == context_id:
            widget.message_collection.refresh(block_autorun=True)
        await system.manager.runs.start(workflow, member_id)

    def save_page_editor(self):
        from utils import sql
        from gui.gui_utils.helpers import get_selected_pages
        popup = self.module_popup
        is_open = popup and popup.isVisible()
        geometry = popup.geometry().getRect() if is_open else None
        sql.execute("UPDATE settings SET value = json(?) WHERE field = 'page_editor'", (json.dumps(geometry),))
        pages = get_selected_pages(popup.project_widget) if is_open else {}
        sql.execute("DELETE FROM settings WHERE field = 'page_editor_pages'")
        sql.execute(
            "INSERT INTO settings (field, value) VALUES ('page_editor_pages', ?)",
            (json.dumps(pages),),
        )

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.ThemeChange:
            # Qt rebuilds its per-class fonts from the platform theme, and GTK gives item views a monospace font
            QTimer.singleShot(0, lambda: QApplication.setFont(QApplication.font(), 'QAbstractItemView'))

    def closeEvent(self, event):
        # from core.actions import base as undo_history
        # undo_history.flush()
        self.save_page_editor()
        super().closeEvent(event)
        # The tray icon is a visible top-level window, so Qt doesn't consider
        # this the last window and won't quit on its own — without this the
        # process keeps running invisibly after the window is closed.
        QApplication.quit()

    async def stop_daemons(self, grace=0.5, timeout=5.0):
        """Stop all daemons and wait for them to release any open files.

        Daemons that hold file handles need to unwind before the process
        exits, otherwise the file is left unclosed and can be corrupted.
        Daemons still running after `grace` seconds (typically asleep between
        polls) are cancelled, so their cleanup runs without waiting out the
        sleep.
        """
        daemons = getattr(system.manager, 'daemons', None)
        if daemons is None or not daemons.running_daemons:
            return

        daemons.stop_all_daemons()

        async def wait(seconds):
            deadline = time.time() + seconds
            while daemons.running_daemons and time.time() < deadline:
                await asyncio.sleep(0.01)

        await wait(grace)
        daemons.cancel_all_daemons()
        await wait(timeout)

        still_running = list(daemons.running_daemons)
        if still_running:
            print(f'Daemons did not stop within {timeout}s: {still_running}')

    # def on_undo_shortcut(self, redo=False):
    #     # Text editing widgets keep their own character-level undo stack, defer to it while focused
    #     # (except our Text field widgets, whose edits are recorded in the app history instead)
    #     focused = QApplication.focusWidget()
    #     # if getattr(focused, '_ap_no_native_undo', False):
    #     #     focused = None
    #     if isinstance(focused, QLineEdit):
    #         if (focused.isRedoAvailable() if redo else focused.isUndoAvailable()):
    #             focused.redo() if redo else focused.undo()
    #             return
    #     elif isinstance(focused, (QPlainTextEdit, QTextEdit)):
    #         doc = focused.document()
    #         if (doc.isRedoAvailable() if redo else doc.isUndoAvailable()):
    #             focused.redo() if redo else focused.undo()
    #             return

    #     # Widgets with their own local undo history (e.g. studios) take precedence while focused
    #     widget = QApplication.focusWidget()
    #     while widget is not None:
    #         local_history = getattr(widget, 'undo_history', None)
    #         if local_history is not None:
    #             local_history.redo() if redo else local_history.undo()
    #             return
    #         widget = widget.parentWidget()

    #     # from core.actions import base as undo_history
    #     # undo_history.redo() if redo else undo_history.undo()

    def init_app(self):
        clear_layout(self.layout)

        self.patch_db()

        self.check_tos()

        from utils.reset import ensure_system_folders
        ensure_system_folders()

        system.manager.load()
        load_language(system.manager.config.get('system.language', 'English'))

        from utils import sql
        if not getattr(sys, 'frozen', False) or sql.disposable_secrets is not None:
            from utils.reset import bootstrap_app
            bootstrap_app()

        style.get_stylesheet()  # init stylesheet

        self.test_running = False

        always_on_top = system.manager.config.get('system.always_on_top', True)
        current_flags = self.windowFlags()
        new_flags = current_flags
        if always_on_top:
            new_flags |= Qt.WindowStaysOnTopHint
        else:
            new_flags &= ~Qt.WindowStaysOnTopHint
        self.setWindowFlags(new_flags)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowFlags(self.windowFlags() | Qt.FramelessWindowHint)

        self.main_pages = MainPages(self)

        self.layout.addWidget(self.main_pages)

        # self.side_bubbles = self.SideBubbles(self)
        # is_in_ide = 'AP_DEV_MODE' in os.environ
        # dev_mode_state = True if is_in_ide else None
        # self.main_menu.pages['Settings'].pages['System'].widgets[1].toggle_dev_mode(dev_mode_state)

        from utils import sql
        window_size = sql.get_scalar("SELECT value FROM settings WHERE `field` = 'window_size'", load_json=True)
        if not window_size:
            window_size = {}
        self.resize(window_size.get('width', 720), window_size.get('height', 900))

        # self.main_menu.settings_sidebar.btn_new_context.setFocus()
        self.apply_stylesheet()
        self.apply_margin()

        self.check_welcome()

        app_config = system.manager.config
        self.main_pages.pages['settings'].load_config(app_config)

        screen_geometry = QApplication.primaryScreen().availableGeometry()
        new_x = screen_geometry.x() + screen_geometry.width() - self.width()
        new_y = screen_geometry.y() + screen_geometry.height() - self.height()
        self.move(new_x, new_y)

        self.notification_manager.update_position()

        self.main_pages.build_schema()
        page_path = sql.get_scalar("SELECT value FROM settings WHERE `field` = 'page_path'", load_json=True)
        start_page = self.main_pages.content.currentWidget()
        if page_path:
            set_selected_pages(self.main_pages, page_path)
        if self.main_pages.content.currentWidget() is start_page:
            self.main_pages.load()
        retranslate(system.manager.config.get('system.language', 'English'))
        safe_single_shot(0, self.restore_page_editor)
        if module_mirror.is_active():
            safe_single_shot(0, lambda: module_mirror.check(self, startup=True))
            QApplication.instance().applicationStateChanged.connect(
                lambda state: state == Qt.ApplicationActive and module_mirror.on_focus(self))

    @property  # todo remove
    def page_chat(self):
        return self.main_pages.get('chat')

    def check_tos(self):
        from utils import sql
        is_accepted = sql.get_scalar("SELECT value FROM settings WHERE `field` = 'accepted_tos'")
        if is_accepted == '1':
            return

        dialog = TOSDialog()
        if dialog.exec() == QDialog.Accepted:
            sql.execute("UPDATE settings SET value = '1' WHERE `field` = 'accepted_tos'")
            return
        else:
            sys.exit(int(bool(os.environ.get('AP_RUN_TESTS'))))

    def check_welcome(self):
        from utils import sql
        if sql.disposable_secrets is not None:
            return
        if sql.get_scalar("SELECT COUNT(*) FROM settings WHERE `field` = 'completed_welcome'"):
            return
        if WelcomeDialog().exec() != QDialog.Accepted:
            sys.exit(int(bool(os.environ.get('AP_RUN_TESTS'))))
        sql.execute("INSERT INTO settings (field, value) VALUES ('completed_welcome', '1')")

    def check_db(self):
        from utils import sql
        # Check if the database is up-to-date
        try:
            upgrade_db = sql.check_database_upgrade()
            if upgrade_db:
                # ask confirmation first
                if QMessageBox.question(None, "Database outdated",
                                        "Do you want to upgrade the database to the newer version?",
                                        QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
                    # exit the app
                    sys.exit(int(bool(os.environ.get('AP_RUN_TESTS'))))

                db_version = upgrade_db
                upgrade_script.upgrade(current_version=db_version)

        except Exception as e:
            if os.environ.get('AP_RUN_TESTS'):
                raise
            display_message_box(icon=QMessageBox.Critical, title="Error", text=str(e), buttons=QMessageBox.Ok)
            sys.exit(1)

    def patch_db(self):
        from utils import sql
        from utils.sql import (
            UUID_DEFAULT, drop_column_in_tables, ensure_column_in_tables,
        )
        for column_name in ('cwd', 'worktree'):
            ensure_column_in_tables(
                tables=['contexts'],
                column_name=column_name,
                column_type='TEXT',
                default_value="NULL",
            )
        ensure_column_in_tables(
            tables=['environments'],
            column_name='uuid',
            column_type='TEXT',
            default_value=UUID_DEFAULT,
            unique=True,
        )
        tasks_unix_missing = sql.get_scalar(
            "SELECT COUNT(*) FROM pragma_table_info('tasks') WHERE name = 'unix'") == 0
        ensure_column_in_tables(
            tables=['tasks'],
            column_name='unix',
            column_type='INTEGER',
            default_value="(CAST(strftime('%s', 'now') AS INTEGER))",
        )
        if tasks_unix_missing:
            sql.execute("""
                WITH RECURSIVE chats(task_id, context_id) AS (
                    SELECT CAST(substr(kind, 6) AS INTEGER), id FROM contexts WHERE kind LIKE 'TASK:%'
                    UNION ALL
                    SELECT chats.task_id, c.id FROM contexts c JOIN chats ON c.parent_id = chats.context_id
                ), first_msg AS MATERIALIZED (
                    SELECT task_id, MIN(m.unix) AS unix
                    FROM chats JOIN contexts_messages m ON m.context_id = chats.context_id
                    GROUP BY task_id
                )
                UPDATE tasks SET unix = COALESCE((
                    SELECT unix FROM first_msg WHERE task_id <= tasks.id ORDER BY task_id DESC LIMIT 1
                ), 0)""")
        sql.execute("""
            UPDATE tasks SET kind = replace(replace(kind, ':Todo', ''), ':Issues', '')
            WHERE kind LIKE 'PROJECT:%:Todo' OR kind LIKE 'PROJECT:%:Issues'""")
        sql.execute("""
            UPDATE folders SET type = replace(replace(type, ':todo:task', ':tasks_scheduled'), ':issues:task', ':tasks_scheduled')
            WHERE type LIKE 'project:%:todo:task' OR type LIKE 'project:%:issues:task'""")
        sql.execute("DELETE FROM settings WHERE field = 'enhancement_blocks'")
        drop_column_in_tables(['folders', 'modules'], 'locked')
        from utils import module_cipher
        module_cipher.encrypt_new_tables()

    # def show_side_bubbles(self):
    #     self.side_bubbles.show()
    #     # move to top left of the main window
    #     self.side_bubbles.move(self.x() - self.side_bubbles.width(), self.y())

    # def hide_side_bubbles(self):
    #     print("hide side bubbles")
    #     self.side_bubbles.hide()

    # class SideBubbles(QWidget):
    #     def __init__(self, main):
    #         super().__init__(parent=None)
    #         self.main = main
    #         self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint)
    #         self.setAttribute(Qt.WA_TranslucentBackground)
    #         self.setFixedWidth(50)

    #         # allow mouseMoveEvent
    #         self.setMouseTracking(True)

    #         # show 3 circles 50x50 px vertically
    #         self.layout = CVBoxLayout(self)

    #         self.load()

    #     def load(self):
    #         from utils import sql
    #         recent_chats = sql.get_results("""
    #             SELECT config
    #             FROM contexts
    #             WHERE kind = 'CHAT'
    #             ORDER BY id DESC
    #             LIMIT 3
    #         """, return_type='list')

    #         for config in recent_chats:
    #             row_layout = QHBoxLayout()
    #             config = json.loads(config)
    #             member_paths = get_avatar_paths_from_config(config)
    #             # member_pixmap = path_to_pixmap(member_paths, diameter=50)
    #             label = IconButton(  #) QLabel()
    #                 parent=self,
    #                 icon_path=member_paths,  # default icon
    #                 size=50,
    #                 opacity=0.75,
    #                 icon_size_percent=0.5,
    #             )

    #             # # when label is hovered, show a 1px border
    #             # # set transparent background
    #             # label.setStyleSheet("background-color: transparent;")
    #             # # set border radius to 25px
    #             #border-radius: 25px; border: 1px solid transparent; background-color: transparent;
    #             # label.setStyleSheet("""
    #             #     background-color: transparent;
    #             #     border-radius: 25px;
    #             #     border: 1px solid transparent;
    #             #     padding: 5px;
    #             # """)
    #             # set hovered background color to #ffffff20
    #             # label.setProperty("class", "bubble")
    #             # label.setPixmap(member_pixmap)
    #             row_layout.addWidget(label)
    #             self.layout.addLayout(row_layout)

    #     def mouseMoveEvent(self, event):
    #         # If the mouse is more than 50px away from any edge of side bubbles, hide it
    #         left_distance = event.globalX() - self.x()
    #         right_distance = self.x() + self.width() - event.globalX()
    #         top_distance = event.globalY() - self.y()
    #         bottom_distance = self.y() + self.height() - event.globalY()
    #         if left_distance < -50 or right_distance < -50 or \
    #            top_distance < -50 or bottom_distance < -50:
    #             self.hide()

    def position_title_bar(self):
        x = self.width() - self.title_bar.sizeHint().width()
        self.title_bar.move(x, 0)
        self.title_bar.raise_()
        self.history_menu_btn.move(
            self.width() - self.history_menu_btn.width() - 4,
            self.title_bar.sizeHint().height())
        self.history_menu_btn.raise_()

    def show_history_menu(self):
        button = self.history_menu_btn
        self.history_menu.popup(button.mapToGlobal(button.rect().bottomLeft()))

    def open_page_editor(self):
        from gui.pages.modules import PageEditor
        self.module_popup = self.module_popup or PageEditor(self)
        self.apply_margin()
        self.module_popup.load()
        self.module_popup.show()

    def restore_page_editor(self):
        from utils import sql
        geometry = sql.get_scalar("SELECT value FROM settings WHERE `field` = 'page_editor'", load_json=True)
        if geometry:
            self.open_page_editor()
            self.module_popup.setGeometry(*geometry)
            pages = sql.get_scalar("SELECT value FROM settings WHERE `field` = 'page_editor_pages'", load_json=True)
            if pages:
                set_selected_pages(self.module_popup.project_widget, pages)

    def apply_stylesheet(self):
        old_text_color = getattr(self, '_cached_text_color', None)
        new_stylesheet = style.get_stylesheet()
        if getattr(self, '_cached_stylesheet', None) != new_stylesheet:
            self._cached_stylesheet = new_stylesheet
            QApplication.setOverrideCursor(Qt.WaitCursor)
            app = QApplication.instance()
            print(f'TIMING widgets: {len(self.findChildren(QWidget))}, all: {len(app.allWidgets())}, sheet chars: {len(new_stylesheet)}')
            t = time.perf_counter()
            app.setPalette(style.get_palette() if style.is_native_style() else app.style().standardPalette())
            print(f'TIMING setPalette: {time.perf_counter() - t:.3f}s')
            t = time.perf_counter()
            # Replacing a stylesheet repolishes each widget once per ancestor,
            # setting one on a clear app polishes each widget once.
            app.setStyleSheet('')
            app.setStyleSheet(new_stylesheet)
            print(f'TIMING setStyleSheet: {time.perf_counter() - t:.3f}s')
            QApplication.restoreOverrideCursor()
        new_text_color = style.TEXT_COLOR
        self._cached_text_color = new_text_color
        text_color_changed = old_text_color != new_text_color

        if text_color_changed:
            for widget in QApplication.allWidgets():
                if isinstance(widget, IconButton):
                    widget.setIconPixmap()
                elif hasattr(widget, 'apply_stylesheet') and widget is not self:
                    widget.apply_stylesheet()

        text_color = system.manager.config.get('display.text_color', '#c4c4c4')        # if self.page_chat:
        #     self.page_chat.top_bar.title_label.setStyleSheet(f"QLineEdit {{ color: {apply_alpha_to_hex(text_color, 0.90)}; background-color: transparent; }}"
        #                                        f"QLineEdit:hover {{ color: {text_color}; }}")

    def apply_margin(self):
        margin = system.manager.config.get('display.window_margin', 6)
        self.layout.setContentsMargins(margin, margin, margin, margin)
        if self.module_popup:
            self.module_popup.apply_margin(margin)

    def toggle_always_on_top(self):
        always_on_top = system.manager.config.get('system.always_on_top', True)

        current_flags = self.windowFlags()
        new_flags = current_flags

        # Set or unset the always-on-top flag depending on the setting
        if always_on_top:
            new_flags |= Qt.WindowStaysOnTopHint
        else:
            new_flags &= ~Qt.WindowStaysOnTopHint

        # Hide the window before applying new flags
        self.hide()
        self.setWindowFlags(new_flags)

        # Ensuring window borders and transparency
        self.setAttribute(Qt.WA_TranslucentBackground)  # Maintain transparency
        self.setWindowFlags(self.windowFlags() | Qt.FramelessWindowHint)  # Keep it frameless
        self.show()

    def mouseReleaseEvent(self, event):
        if self._resizing:
            # save window state to database
            window_size = {
                'width': self.width(),
                'height': self.height(),
            }
            from utils import sql
            sql.execute("""
                UPDATE settings
                SET value = json(?)
                WHERE field = 'window_size'""", (json.dumps(window_size),))
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.test_running = False
        super().keyPressEvent(event)

    def _move_window(self, global_pos):
        super()._move_window(global_pos)
        self.notification_manager.update_position()

    def _switch_to_dummy_db(self, filename='demo_data.db'):
        """Start from the shipped fixture, never a snapshot of private data."""
        import shutil
        import tempfile
        from utils import sql
        from core.connectors.sqlite import close_connection

        from core.managers.secrets import use_disposable_keyring
        use_disposable_keyring()
        self._real_db_path = os.environ.get('AP_FIXTURE_SOURCE_DB') or sql.get_db_path()
        blank = os.path.join(os.path.dirname(self._real_db_path), 'blank.db')
        self._dummy_needs_models = not os.path.isfile(blank)
        self._dummy_dir = tempfile.TemporaryDirectory(prefix='agentpilot-')
        self._dummy_db_path = os.path.join(self._dummy_dir.name, filename)
        # Close cached SQLite handles before TemporaryDirectory cleanup on exit.
        import atexit
        atexit.register(close_connection, self._dummy_db_path)
        import sqlite3
        from contextlib import closing
        from pathlib import Path
        accepted = '0'
        if os.path.isfile(blank):
            shutil.copyfile(blank, self._dummy_db_path)
        if os.path.isfile(self._real_db_path):
            uri = Path(self._real_db_path).resolve().as_uri() + '?mode=ro'
            with closing(sqlite3.connect(uri, uri=True)) as source:
                row = source.execute("SELECT value FROM settings WHERE field='accepted_tos'").fetchone()
                accepted = row[0] if row else '0'
                if not os.path.isfile(blank):
                    with closing(sqlite3.connect(self._dummy_db_path)) as target, target:
                        for statement, in source.execute(
                            "SELECT sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                        ):
                            target.execute(statement)
                        target.executemany("INSERT INTO settings(field, value) VALUES (?, ?)",
                            source.execute("SELECT field, CASE WHEN field='app_version' THEN value ELSE '' END "
                                           "FROM settings WHERE field IN ('app_version','app_config','accepted_tos',"
                                           "'my_uuid','pinned_pages','window_size','page_path','page_editor')"))
        elif not os.path.isfile(blank):
            raise FileNotFoundError('A blank database or an existing schema is required')
        sql.disposable_secrets = {}
        sql.set_db_filepath(self._dummy_db_path)
        sql.execute("UPDATE settings SET value=? WHERE field='accepted_tos'", (accepted or '0',))

    def _reset_dummy_db(self):
        from utils.reset import reset_application
        from core.connectors.sqlite import close_connection
        try:
            reset_application(force=True, reset_models_=self._dummy_needs_models,
                              reset_tos=False, bootstrap=False)
        except BaseException:
            close_connection(self._dummy_db_path)
            self._dummy_dir.cleanup()
            raise

    def _launch_dummy_run(self, mode):
        import subprocess
        from utils import sql
        env = process.get_relaunch_env()
        env[mode] = '1'
        env['AP_FIXTURE_SOURCE_DB'] = sql.get_db_path()
        subprocess.Popen(process.get_relaunch_command(), env=env)

    def run_demo(self):
        """Run the demo in its own disposable process."""
        from utils import sql

        if sql.disposable_secrets is None:
            self._launch_dummy_run('AP_RUN_DEMO')
            return

        from gui.demo import DemoRunnable, DemoOverlay
        existing_overlay = getattr(self, '_demo_overlay', None)
        if existing_overlay is not None:
            existing_overlay.close()
        self._demo_overlay = DemoOverlay(
            self, on_stop=self.stop_demo,
            on_finished=self._finish_dummy_run,
        )
        self._demo_overlay.show()
        self._demo_runnable = DemoRunnable(self, overlay=self._demo_overlay)
        self.threadpool.start(self._demo_runnable)

    def stop_demo(self):
        """Signal the running demo to cancel."""
        if hasattr(self, '_demo_runnable'):
            self._demo_runnable.cancel()

    def run_tests(self):
        """Run the suite in its own disposable process."""
        from utils import sql

        if sql.disposable_secrets is None:
            self._launch_dummy_run('AP_RUN_TESTS')
            return

        self._last_test_failures = 1
        self.test_running = True

        # Optional filter via `--only name1 name2 ...`. When given, only
        # those suites (e.g. `fields`, `main_test`) and pages are tested.
        only = None
        if '--only' in sys.argv:
            idx = sys.argv.index('--only')
            only = [a for a in sys.argv[idx + 1:] if not a.startswith('-')]

        from gui.demo import DemoOverlay, cancel_run
        from gui.tests import TestRunnable
        self._test_overlay = DemoOverlay(
            self, on_stop=cancel_run,
            on_finished=self._finish_dummy_run,
            title='AgentPilot Tests',
        )
        self._test_overlay.show()
        self._test_runnable = TestRunnable(
            self, overlay=self._test_overlay, only=only
        )
        self.threadpool.start(self._test_runnable)

    def _finish_dummy_run(self):
        """Exit the disposable process after the worker has finished."""

        if os.environ.get('AP_RUN_TESTS'):
            import threading
            exit_code = 0 if getattr(self, '_last_test_failures', 1) == 0 else 1
            # A modal left open by a failed test must not keep the app up.
            for getter in (QApplication.activePopupWidget, QApplication.activeModalWidget):
                while (widget := getter()) is not None:
                    widget.close()
                    if getter() is widget:
                        break
            # Last resort if shutdown hangs (stuck task or thread).
            watchdog = threading.Timer(30, os._exit, args=(1,))
            watchdog.daemon = True
            watchdog.start()
            QApplication.instance().exit(exit_code)
            return

        if os.environ.get('AP_RUN_DEMO'):
            QApplication.instance().exit(int(getattr(self, '_demo_failed', True)))
            return

    def resizeEvent(self, event):
        self.notification_manager.update_position()
        self.position_title_bar()
        super().resizeEvent(event)

    def dragEnterEvent(self, event):
        # Check if the event contains file paths to accept it
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        # Check if the event contains file paths to accept it
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        # Get the list of URLs from the event
        urls = event.mimeData().urls()

        # Extract local paths from the URLs
        paths = [url.toLocalFile() for url in urls]
        self.page_chat.attachment_bar.add_attachments(paths=paths)
        event.acceptProposedAction()


_next_full_gc = 0.0


def collect_garbage():
    """Run the cyclic GC on the main thread when its thresholds are reached,
    so Qt objects in cycles are never freed from a worker thread. Full
    collections are spaced to take at most ~2% of the time."""
    global _next_full_gc
    counts, thresholds = gc.get_count(), gc.get_threshold()
    if counts[2] > thresholds[2] and time.monotonic() >= _next_full_gc:
        start = time.monotonic()
        gc.collect(2)
        end = time.monotonic()
        _next_full_gc = end + 50 * (end - start)
    elif counts[1] > thresholds[1]:
        gc.collect(1)
    elif counts[0] > thresholds[0]:
        gc.collect(0)


def launch():
    try:
        QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        os.environ['QTWEBENGINE_CHROMIUM_FLAGS'] = ' '.join([
            os.environ.get('QTWEBENGINE_CHROMIUM_FLAGS', ''),
            '--use-gl=angle --use-angle=swiftshader',
            '--enable-unsafe-swiftshader --ignore-gpu-blocklist',
            '--disable-gpu-compositing',
        ])
        # os.environ.setdefault('QSG_RHI_BACKEND', 'opengl')
        
        app = QApplication(sys.argv)
        app.setAttribute(Qt.AA_EnableHighDpiScaling)
        app.setStyle("Fusion")
        # An explicit font stops Qt re-reading it from the desktop theme on a
        # theme change, which swaps it without updating existing widgets.
        app.setFont(app.font())

        # Test runs use their own test_data.db, so they can run alongside the app.
        if not (os.environ.get('AP_RUN_TESTS') or os.environ.get('AP_RUN_DEMO')) and process.find_other_instances():
            msg = QMessageBox(
                QMessageBox.Warning,
                'Already running',
                'Another instance of the app is already running.',
                QMessageBox.Ok,
            )
            kill_button = msg.addButton('Kill all', QMessageBox.DestructiveRole)
            msg.setWindowFlags(msg.windowFlags() | Qt.WindowStaysOnTopHint)
            msg.exec()
            if msg.clickedButton() is not kill_button:
                return
            if not process.kill_other_instances():
                display_message_box(
                    icon=QMessageBox.Critical,
                    title='Already running',
                    text='Could not stop the other instance.',
                )
                return

        # from core.actions import base as undo_history
        # app.aboutToQuit.connect(undo_history.flush)

        global loop
        loop = qasync.QEventLoop(app)
        asyncio.set_event_loop(loop)

        warnings.simplefilter('default', ResourceWarning)
        gc.disable()
        gc_timer = QTimer(app)
        gc_timer.timeout.connect(collect_garbage)
        gc_timer.start(500)

        window = Main()
        window.show()

        with loop:
            loop.run_forever()
            window.save_running_chats()
            loop.run_until_complete(asyncio.wait(
                [asyncio.ensure_future(window.stop_chats(window.running_chats()))],
                timeout=5,
            ))
            loop.run_until_complete(window.stop_daemons())
            if process._restarting:
                process._spawn()
            # Closing the loop waits on every executor thread (e.g. a
            # `to_thread` call that never returns), so bound the shutdown.
            import threading
            watchdog = threading.Timer(10, os._exit, args=(1,))
            watchdog.daemon = True
            watchdog.start()
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            app.aboutToQuit.disconnect()
            if pending:
                _, stuck = loop.run_until_complete(asyncio.wait(pending, timeout=5))
                for task in stuck:
                    logger.warning('Task ignored shutdown: %r', task)
                if stuck:
                    os._exit(1)

        app.shutdown()

        if os.environ.get('AP_RUN_TESTS'):
            sys.exit(int(bool(getattr(window, '_last_test_failures', 1))))
        if os.environ.get('AP_RUN_DEMO'):
            sys.exit(int(getattr(window, '_demo_failed', True)))

    except Exception as e:
        if os.environ.get('AP_RUN_TESTS') or os.environ.get('AP_RUN_DEMO') or 'AP_DEV_MODE' in os.environ:
            # When debugging in IDE, re-raise
            raise e
        display_message_box(
            icon=QMessageBox.Critical,
            title='Error',
            text=str(e)
        )
