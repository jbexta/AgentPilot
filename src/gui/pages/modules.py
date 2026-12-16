import sys

from PySide6.QtGui import Qt, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget, QMessageBox, QSizePolicy, QTreeWidgetItemIterator, QStyle, QStyleOption

from gui import system
from gui.widgets.config_widget import ConfigWidget
from gui.widgets.config_db_tree import ConfigDBTree
from gui.widgets.config_fields import ConfigFields
from gui.widgets.config_joined import ConfigJoined
from gui.gui_utils.helpers import (
    find_main, safe_single_shot, save_table_config, set_style_property,
)
from gui.gui_utils.layouts import CVBoxLayout
from gui.gui_utils.style import is_native_style
from gui.gui_utils.icon_button import IconButton
from gui.gui_utils.frameless_resize_mixin import FramelessResizeMixin
from utils import sql
from utils.helpers import display_message, set_module_type


@set_module_type(module_type='Pages')
class Page_Module_Settings(ConfigDBTree):
    display_name = 'Modules'
    icon_path = ":/resources/icon-jigsaw.png"
    page_type = 'hidden'  # either 'settings', 'main', or 'any' ('any' means it can be pinned between main and settings)

    def __init__(self, parent):
        super().__init__(
            parent=parent,
            table_name='modules',
            manager='modules',
            query="""
                SELECT
                    name,
                    id,
                    baked,
                    -- COALESCE(json_extract(config, '$.enabled'), 1),
                    folder_id
                FROM modules
                ORDER BY pinned DESC, ordr, name COLLATE NOCASE""",
            schema=[
                {
                    'text': 'Modules',
                    'key': 'name',
                    'type': str,
                    'stretch': True,
                },
                {
                    'key': 'id',
                    'type': int,
                    'visible': False,
                },
                {
                    'key': 'baked',
                    'type': int,
                    'visible': False,
                },
            ],
            # extra_data=lambda: self.extra_data(),
            add_item_options={'title': 'Add module', 'prompt': 'Enter a name for the module:'},
            del_item_options={'title': 'Delete module', 'prompt': 'Are you sure you want to delete this module?'},
            folder_key='modules',
            readonly=False,
            layout_type='horizontal',
            tree_header_hidden=True,
            config_widget=Module_Config_Widget(parent=self),
            folder_config_widget=self.Folder_Config_Widget(parent=self),
            searchable=True,
            default_item_icon=':/resources/icon-jigsaw-solid.png',
        )
        self.splitter.setSizes([400, 1000])
    
    def load(self, **kwargs):
        super().load(**kwargs)
        disabled_ids = sql.get_results(
            "SELECT id FROM modules WHERE COALESCE(json_extract(config, '$.enabled'), 1) = 0",
            return_type='list'
        )
        readonly_ids = sql.get_results(
            "SELECT id FROM modules WHERE baked = 1",
            return_type='list'
        ) if getattr(sys, 'frozen', False) else []
        self.tree._disabled_ids = readonly_ids  # painted dimmed

        iterator = QTreeWidgetItemIterator(self.tree)
        while item := iterator.value():
            item_data = item.data(0, Qt.UserRole)
            if isinstance(item_data, dict) and item_data.get('id') in disabled_ids:
                font = item.font(0)
                font.setStrikeOut(True)
                item.setFont(0, font)
            iterator += 1

    def unbake_item(self):
        item_id = self.get_selected_item_id()
        if not item_id:
            return
        sql.execute('UPDATE modules SET baked = 0 WHERE id = ?', (item_id,))
        save_table_config('modules', item_id, sql.get_scalar(
            'SELECT config FROM modules WHERE id = ?', (item_id,)))
        self.load()

    def set_item_name(self, item_id, name):
        old_name = sql.get_scalar('SELECT name FROM modules WHERE id = ?', (item_id,))
        old_path = get_module_abs_path(item_id)
        super().set_item_name(item_id, name)
        new_path = get_module_abs_path(item_id)
        if new_path == old_path or not new_path.is_file():
            return

        old_path.unlink(missing_ok=True)
        # Otherwise reload_modules sees the old file deleted and deletes this row
        for controller in system.manager.modules.type_controllers.values():
            if controller.get(old_name, (None,))[0] == item_id:
                del controller[old_name]

    def bake_item(self, force=False, item_id=None):
        item_id = item_id or self.get_selected_item_id()
        if not item_id or getattr(sys, 'frozen', False):
            return

        file_path = get_module_abs_path(item_id)
        if file_path is None:
            return

        if file_path.exists() and not force:
            retval = QMessageBox.question(
                self,
                "File Exists",
                f"The file {file_path} already exists. Do you want to overwrite it?",
                QMessageBox.Yes | QMessageBox.No
            )
            if retval != QMessageBox.Yes:
                return

        from gui.gui_utils.helpers import bake_table_item
        try:
            target = bake_table_item('modules', item_id)
            if target is None:
                display_message(
                    message=f"Could not bake module — missing controller or folder.",
                    icon=QMessageBox.Warning,
                )
                return
            if not force:
                display_message(
                    message=f"Successfully baked module to {target}",
                    icon=QMessageBox.Information,
                )
        except Exception as e:
            display_message(
                message=f"Error baking module: {e}",
                icon=QMessageBox.Critical,
            )
    
    def context_menu_items(self):
        item_id = self.get_selected_item_id()
        if not item_id:
            return []
        enabled = sql.get_scalar(
            "SELECT COALESCE(json_extract(config, '$.enabled'), 1) FROM modules WHERE id = ?",
            (item_id,)
        )
        return [
            {'type': 'separator'},
            {
                'text': 'Enable' if not enabled else 'Disable',
                'target': lambda: self.toggle_module_enabled(item_id, enabled),
            },
        ]

    def toggle_module_enabled(self, module_id, currently_enabled):
        new_val = 0 if currently_enabled else 1
        sql.execute("""
            UPDATE modules SET config = json_set(config, '$.enabled', ?)
            WHERE id = ?
        """, (new_val, module_id))
        system.manager.load()
        main = find_main()
        main.main_pages.build_schema()
        if 'settings' in main.main_pages.pages:
            main.main_pages.pages['settings'].build_schema()

    def on_item_selected(self):
        super().on_item_selected()

        item_id = self.get_selected_item_id()
        if not item_id:
            return
        
        folder_id = sql.get_scalar('SELECT folder_id FROM modules WHERE id = ?', (item_id,))
        if not folder_id:
            return
        folder_name = sql.get_scalar('SELECT name FROM folders WHERE id = ?', (folder_id,))
        if not folder_name:
            return
        controller = self.manager.type_controllers.get(folder_name.lower().replace(' ', '_'))
        if not controller:
            return
        
class Module_Config_Widget(ConfigJoined):
    def __init__(self, parent):
        super().__init__(parent=parent)
        self.propagate_config = True
        self.widgets = [
            self.Module_Config_Fields(parent=self),
        ]

    class Module_Config_Fields(ConfigFields):
        def __init__(self, parent):
            super().__init__(parent=parent)
            # # self.IS_DEV_MODE = True
            # self.main = find_main()
            self.status = 'unloaded'  # 'loaded', 'unloaded', 'modified', 'error', 'externally modified'
            self.schema = [
                {
                    'text': 'Avatar',
                    'key': 'icon_path',
                    'type': 'image',
                    'diameter': 30,
                    'circular': False,
                    'border': False,
                    'default': ':/resources/icon-jigsaw-solid.png',
                    'label_position': None,
                    'row_key': 0,
                },
                {
                    'text': 'Name',
                    'type': str,
                    'default': 'Unnamed module',
                    'stretch_x': True,
                    'text_size': 14,
                    # 'text_alignment': Qt.AlignCenter,
                    'label_position': None,
                    'transparent': True,
                    'row_key': 0,
                },
                {
                    'text': 'Enabled',
                    'type': bool,
                    'default': True,
                    'row_key': 1,
                },
                {
                    'text': 'Load && run',
                    'key': 'load_button',
                    'type': 'button',
                    'tooltip': 'Re-import the module and execute it',
                    'target': self.reimport,
                    'label_position': None,
                    'row_key': 1,
                },
                {
                    'text': 'Unload',
                    'key': 'unload_button',
                    'type': 'button',
                    'tooltip': 'Unload the module',
                    'target': self.unload,
                    'label_position': None,
                    'row_key': 1,
                },
                {
                    'text': 'Data',
                    'type': str,
                    'default': '',
                    'num_lines': 2,
                    'stretch_x': True,
                    'stretch_y': True,
                    'highlighter': 'python',
                    'fold_mode': 'python',
                    'monospaced': True,
                    'gen_block_folder_name': 'page_module',
                    'label_position': None,
                },
            ]

        def after_init(self):
            self.lbl_status = QLabel(self)
            self.lbl_status.setProperty("class", 'dynamic_color')
            self.lbl_status.setMaximumWidth(250)

        def resizeEvent(self, event):
            super().resizeEvent(event)
            self.lbl_status.move(self.width() - self.lbl_status.width() - 6, 30)

        def get_item_id(self):
            return self.parent.parent.get_selected_item_id()
        
        def load(self):
            super().load()

            module_id = self.get_item_id()
            is_baked = sql.get_scalar('SELECT baked FROM modules WHERE id = ?', (module_id,)) == 1
            readonly = is_baked and getattr(sys, 'frozen', False)
            self.name_wgt.setReadOnly(readonly)
            self.data_wgt.setReadOnly(readonly)

            # module_metadata = system.manager.modules.get_cell(module_id, 'metadata')
            module_metadata = sql.get_scalar('SELECT metadata FROM modules WHERE id = ?', (module_id,), load_json=True)
            if not module_metadata:
                self.set_status('Unloaded')
                return

            module_hash = module_metadata.get('hash')
            is_loaded = False  # module_id in system.manager.modules.loaded_module_hashes
            if is_baked:
                self.set_status('Baked')
                
            elif is_loaded:
                loaded_hash = system.manager.modules.loaded_module_hashes[module_id]
                is_modified = module_hash != loaded_hash
                if is_modified:
                    self.set_status('Modified')
                else:
                    self.set_status('Loaded')
            else:
                self.set_status('Unloaded')

        def update_config(self):
            was_enabled = self.config.get('enabled', True)
            super().update_config()
            if self.config['enabled'] != was_enabled:
                safe_single_shot(0, find_main().main_pages.reload_modules)

        def set_status(self, status, text=None):
            if text is None:
                text = status
            can_reimport = status in ['Modified', 'Unloaded']
            self.load_button_wgt.setVisible(can_reimport)
            self.unload_button_wgt.setVisible(status == 'Loaded')
            self.lbl_status.setText(text)
            self.lbl_status.adjustSize()
            self.lbl_status.move(self.width() - self.lbl_status.width() - 6, 30)
            set_style_property(self.lbl_status, 'status', status)

        def reimport(self):
            module_id = self.get_item_id()
            if not module_id:
                return

            try:
                row = sql.get_results(
                    "SELECT m.id, m.uuid, m.name, m.config, m.metadata, "
                    "(SELECT fp.name FROM folders fp WHERE fp.id = m.folder_id) AS folder_path "
                    "FROM modules m WHERE m.id = ?",
                    (module_id,)
                )
                if not row:
                    self.set_status('Error', 'Module not found in database')
                    return
                row = row[0]
                module_name = row[2]
                folder_name = row[5]
                if not folder_name:
                    self.set_status('Error', 'Module folder not found')
                    return
                controller = system.manager.modules.type_controllers.get(folder_name.lower().replace(' ', '_'))
                if not controller:
                    self.set_status('Error', f'No controller for type: {folder_name}')
                    return
                module_path = controller.get_module_path(module_name)
                controller.load_db_module(module_path, row)
                self.set_status('Loaded')
                if folder_name.lower() == 'pages':
                    main = find_main()
                    main.main_pages.build_schema()
            except Exception as e:
                self.set_status('Error', f"Error: {str(e)}")

        def unload(self):
            module_id = self.get_item_id()
            if not module_id:
                return

            module_name = sql.get_scalar(
                "SELECT name FROM modules WHERE id = ?", (module_id,)
            )
            folder_id = sql.get_scalar(
                "SELECT folder_id FROM modules WHERE id = ?", (module_id,)
            )
            folder_name = sql.get_scalar(
                "SELECT name FROM folders WHERE id = ?", (folder_id,)
            ) if folder_id else None

            if folder_name and module_name:
                controller = system.manager.modules.type_controllers.get(folder_name.lower().replace(' ', '_'))
                if controller:
                    import sys as _sys
                    module_path = controller.get_module_path(module_name)
                    if module_path in _sys.modules:
                        del _sys.modules[module_path]
                    if module_name in controller:
                        del controller[module_name]

            self.set_status('Unloaded')
            if folder_name and folder_name.lower() == 'pages':
                main = find_main()
                main.main_pages.build_schema()


def get_module_file_path(module_id, module_name=None):
    """Resolve a module ID to a relative file path.

    Parameters
    ----------
    module_id : int
        Database ID of the module.
    module_name : str, optional
        Module name override. Queried from DB if not provided.

    Returns
    -------
    pathlib.Path or None
        Relative path like ``src/gui/pages/foo.py``, or ``None``
        if the module cannot be resolved.
    """
    from pathlib import Path

    module_config = sql.get_scalar(
        'SELECT config FROM modules WHERE id = ?',
        (module_id,), load_json=True,
    )
    folder_id = sql.get_scalar(
        'SELECT folder_id FROM modules WHERE id = ?',
        (module_id,),
    )
    if module_name is None:
        module_name = sql.get_scalar(
            'SELECT name FROM modules WHERE id = ?',
            (module_id,),
        )

    if not module_config or not module_name:
        return None

    folder_name = None
    if folder_id:
        folder_name = sql.get_scalar(
            'SELECT name FROM folders WHERE id = ?',
            (folder_id,),
        )
    if not folder_name:
        print(f'Folder name not found for module {module_name} in folder {folder_id}')
        return None

    type_controller = system.manager.modules.type_controllers.get(
        folder_name.lower().replace(' ', '_'),
    )
    load_to_path = getattr(type_controller, 'load_to_path', None)
    if not load_to_path:
        print(f'Load to path not found for module {module_name} in folder {folder_name}')
        return None

    # If this module was discovered under ``src/plugins/...`` at startup,
    # route the write back to its original plugin directory rather than the
    # core ``load_to_path``. ``load_source_modules`` stores the parent
    # package dotted path (e.g. ``plugins.my_plugin.providers``) in the
    # in-memory-only 11th slot of the controller's per-module tuple, which
    # reconstructs both supported plugin layouts verbatim.
    entry = type_controller.get(module_name) if type_controller else None
    plugin_package = entry[10] if isinstance(entry, tuple) and len(entry) > 10 else None
    if plugin_package:
        return Path('src') / plugin_package.replace('.', '/') / f"{module_name.lower()}.py"

    base_path = f"src/{load_to_path.replace('.', '/')}"

    return Path(base_path) / f"{module_name.lower()}.py"


def get_module_abs_path(module_id, module_name=None):
    """Resolve a module ID to an absolute file path.

    Combines :func:`get_module_file_path` with the Application
    project's ``working_dir``.

    Returns
    -------
    pathlib.Path or None
    """
    from pathlib import Path
    from utils.filesystem import get_application_path

    rel_path = get_module_file_path(module_id, module_name=module_name)
    if rel_path is None:
        return None

    return Path(get_application_path()) / rel_path


class PageEditor(FramelessResizeMixin, ConfigWidget):
    def __init__(self, main, module_name=None):
        super().__init__(parent=main)
        from plugins.projects.gui.project_types.application import (
            ApplicationProject,
        )

        self.main = main
        self.module_name = module_name
        self.layout = CVBoxLayout(self)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setProperty('class', 'central')
        self.init_frameless_resize()
        self.setMinimumSize(300, 200)
        self.resize(500, self.main.height())
        self._snapped = True
        self._unsnapped_height = self.main.height()
        self._snap_threshold = 20

        # Title bar with close button
        self.titlebar = QWidget(parent=self)
        self.titlebar_layout = QHBoxLayout(self.titlebar)
        self.lbl_title = QLabel(parent=self.titlebar)
        self.lbl_title.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Preferred,
        )
        self.titlebar_layout.addWidget(self.lbl_title)
        self.btn_reload = IconButton(
            parent=self.titlebar,
            icon_path=':/resources/icon-refresh.png',
            text='Reload Modules',
            size=20,
            tooltip='Reload all modules',
        )
        self.btn_reload.clicked.connect(self.reload_modules)
        self.titlebar_layout.addWidget(self.btn_reload)
        self.btn_close = IconButton(
            parent=self,
            icon_path=':/resources/close.png',
            # icon_size_percent=0.5,
            size=20,
            icon_size_percent=0.65,
        )
        self.btn_close.setProperty('borderless', True)
        self.btn_close.clicked.connect(self.close)
        self.titlebar_layout.addSpacing(self.btn_close.width() + 10)
        self.layout.addWidget(self.titlebar)

        self.lbl_title.setText('Editing: Application')

        # Application project widget
        self.project_widget = ApplicationProject(parent=self)
        self.project_widget.build_schema()
        self.layout.addWidget(self.project_widget)

        # Hide the Project_Fields row (Path picker + project type)
        self.project_widget.widgets[0].hide()

        self.tasks_tree = self.project_widget.widgets[2].pages['Chat']
        input_widget = self.tasks_tree.config_widget.input_widget
        input_widget.toggle_project_button.show()
        input_widget.toggle_project_button.toggled.connect(
            self.toggle_project)

        self.btn_new_chat = IconButton(
            parent=self,
            icon_path=':/resources/icon-new.png',
            size=20,
            icon_size_percent=0.86,
            tooltip='New chat',
        )
        self.btn_new_chat.setProperty('borderless', True)
        self.btn_new_chat.clicked.connect(self.tasks_tree.add_item)
        self.btn_new_chat.hide()

        input_widget.toggle_project_button.setChecked(
            system.manager.config.get('ui.page_editor_chat_only', False))

    def toggle_project(self, hidden):
        system.manager.config['ui.page_editor_chat_only'] = hidden
        chat_widget = self.tasks_tree.config_widget
        self.titlebar.setVisible(not hidden)
        self.btn_new_chat.setVisible(hidden)
        self.project_widget.widgets[1].setVisible(not hidden)
        self.project_widget.widgets[2].content.tabBar().setVisible(not hidden)
        self.tasks_tree.tree_container.setVisible(not hidden)
        chat_widget.workflow_settings.setVisible(not hidden)
        chat_widget.show_member_bar = not hidden
        chat_widget.member_bar.load()
        if hidden:
            self.tasks_tree.collapsed_buttons.hide()
        else:
            self.tasks_tree.update_collapsed_buttons()

    def reload_modules(self):
        self.main.main_pages.reload_modules()

    def close(self):
        if hasattr(self, 'project_widget'):
            poll_timer = getattr(self.project_widget, '_poll_timer', None)
            if poll_timer:
                poll_timer.stop()
        self.hide()

    def _move_window(self, global_pos):
        if self._snapped:
            diff = global_pos.x() - self._mouse_global_pos.x()
            if abs(diff) < self._snap_threshold:
                return
            self._snapped = False
            self.resize(self.width(), self._unsnapped_height)

        super()._move_window(global_pos)

        right_edge = self.x() + self.width()
        main_left = self.main.x()
        if abs(right_edge - main_left) < self._snap_threshold:
            self._unsnapped_height = self.height()
            self._snapped = True
            self._snap_to_main()

    def _snap_to_main(self):
        self.move(self.main.x() - self.width(), self.main.y())
        self.resize(self.width(), self.main.height())

    def showEvent(self, event):
        self._snap_to_main()
        super().showEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        if is_native_style():
            painter.fillRect(self.rect(), self.palette().window())
            return
        option = QStyleOption()
        option.initFrom(self)
        self.style().drawPrimitive(QStyle.PE_Widget, option, painter, self)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.position_buttons()

    def apply_margin(self, margin):
        self.layout.setContentsMargins(margin, margin, margin, margin)
        self.position_buttons()

    def position_buttons(self):
        margins = self.layout.contentsMargins()
        y = 4 + margins.top()
        self.btn_close.move(
            self.width() - self.btn_close.width() - 11 - margins.right(), y)
        self.btn_close.raise_()
        self.btn_new_chat.move(
            self.btn_close.x() - self.btn_new_chat.width() - 4, y)
        self.btn_new_chat.raise_()

    def load(self):
        project_id = sql.get_scalar(
            "SELECT id FROM projects WHERE name = 'Agent Pilot'",
        )
        app_config = sql.get_scalar(
            "SELECT config FROM projects WHERE name = 'Agent Pilot'",
            load_json=True,
        )
        if not app_config:
            return
        self.project_widget.load_config(app_config)

        file_tree = self.project_widget.widgets[1].pages['Files']
        file_tree.load()

        # The bottom tabs resolve their project id via
        # find_ancestor_tree_item_id, which finds no tree in this popup,
        # so pin the id here, then load every tab.
        self.tree_item_id = project_id
        if project_id:
            bottom_tabs = self.project_widget.widgets[2]
            for page in bottom_tabs.pages.values():
                if hasattr(page, 'load'):
                    page.load()
            bottom_tabs.block_maps.load()

        controller = system.manager.modules.type_controllers.get('pages')
        if controller and controller.load_to_path and self.module_name:
            import os
            module_file = self.module_name.lower() + '.py'

            # Core path
            core_path = os.path.join(
                'src', controller.load_to_path.replace('.', os.sep), module_file,
            )
            if os.path.isfile(core_path):
                file_tree.navigate_to(os.path.abspath(core_path))
            else:
                # Plugin paths
                for fs_path, _dotted in controller.get_plugin_module_dirs():
                    candidate = os.path.join(fs_path, module_file)
                    if os.path.isfile(candidate):
                        file_tree.navigate_to(os.path.abspath(candidate))
                        break