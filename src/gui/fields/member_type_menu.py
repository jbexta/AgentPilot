import json
from functools import partial
from PySide6.QtWidgets import QMenu
from PySide6.QtGui import QAction, QFont
from PySide6.QtCore import Qt

from gui import system
from gui.gui_utils.icon_button import IconButton
from gui.fields.preset_menu import PresetMenu


class MemberTypeMenu(IconButton):  # todo dedupe
    option_schema = []

    def __init__(self, parent, **kwargs):
        super().__init__(
            parent=parent,
            icon_path=':/resources/icon-refresh.png',
            size=20,
        )
        self.setProperty('class', 'plain-button')
        self.is_member_header = getattr(parent, 'is_member_header', True)
        self.current_value = None

        self.menu = None

        # Hidden helper providing the 'Presets' submenu logic
        self.preset_menu = PresetMenu(parent=parent)
        self.preset_menu.hide()

        self.clicked.connect(self.show_menu)

    def select_item(self, value):
        """Handle menu item selection"""
        self.current_value = value
        self.update_config()

    def get_value(self):
        """Get the currently selected value"""
        return self.current_value

    def set_value(self, value):
        self.current_value = value

    def set_member_type(self, value):
        current_name = self.parent.config.get('name', 'Agent')
        get_default = lambda v: getattr(system.manager.modules.get_module_class('Members', v), 'default_name', v.replace('_', ' ').title())
        new_name = get_default(value) if get_default(self.current_value) == current_name else None

        self.current_value = value

        # rebuild the member
        is_in_mini_view = self.parent.parent.parent.__class__.__name__ != 'MemberProxy'
        if is_in_mini_view:
            if self.is_member_header:
                workflow_settings = self.parent.parent.parent.parent
                member_config_widget = self.parent.parent.parent
                member_id = getattr(member_config_widget.config_widget, 'member_id', None)
                if member_id and member_id in workflow_settings.members_in_view:
                    workflow_settings.members_in_view[member_id].linked_id = None
                    workflow_settings.members_in_view[member_id].member_config['_TYPE'] = value
                    if new_name:
                        workflow_settings.members_in_view[member_id].member_config['name'] = new_name
            else:  
                # is workflow header
                # _TYPE inserted here
                workflow_settings = self.parent.parent.parent
                # user_members = [m for m in workflow_settings.members_in_view.values() if m.member_config.get('_TYPE', 'agent') == 'user']
                # non_user_members = [m for m in workflow_settings.members_in_view.values() if not m.member_config.get('_TYPE', 'agent') == 'user']
                # ORDER BY loc_x
                user_members = sorted(workflow_settings.members_in_view.values(), key=lambda m: m.x())
                user_members = [m for m in user_members if m.member_config.get('_TYPE', 'agent') == 'user']
                non_user_members = sorted(workflow_settings.members_in_view.values(), key=lambda m: m.x())
                non_user_members = [m for m in non_user_members if m.member_config.get('_TYPE', 'agent') != 'user']

                if len(non_user_members) > 1:
                    return
                elif len(non_user_members) == 1:
                    member_id_to_update = non_user_members[0].id
                elif len(user_members) > 0:
                    member_id_to_update = user_members[-1].id
                else:
                    return

                # member_id_to_update = non_user_members[0].id # next((k for k, m in workflow_settings.members_in_view.items() if not m.member_config.get('_TYPE', 'agent') == 'user'), None)
                workflow_settings.members_in_view[member_id_to_update].linked_id = None
                workflow_settings.members_in_view[member_id_to_update].member_config['_TYPE'] = value
                if new_name:
                    workflow_settings.members_in_view[member_id_to_update].member_config['name'] = new_name
        else:  
            # is in member proxy
            member_proxy = self.parent.parent.parent
            draggable_member = member_proxy.parent
            workflow_settings = member_proxy.workflow_settings
            draggable_member.linked_id = None
            draggable_member.member_config['_TYPE'] = value
            if new_name:
                draggable_member.member_config['name'] = new_name

        workflow_settings.linked_id = None
        workflow_settings.update_config()
        workflow_settings.load()

    def add_contxt_menu_header(self, menu, title):  # todo dedupe
        section = QAction(title, self)
        section.setEnabled(False)
        font = QFont()
        font.setPointSize(8)
        section.setFont(font)
        menu.addAction(section)

    def update_config(self):
        """Implements same method as ConfigWidget, as a workaround to avoid inheriting from it"""
        if hasattr(self.parent, 'update_config'):
            self.parent.update_config()

        if hasattr(self, 'save_config'):
            self.save_config()

    def is_workflow_header(self):
        is_in_mini_view = self.parent.parent.parent.__class__.__name__ != 'MemberProxy'
        return is_in_mini_view and not self.is_member_header

    def set_empty_workflow(self):
        """Replace the whole workflow with an unlinked one holding only
        the user member."""
        workflow_settings = self.parent.parent.parent
        name = workflow_settings.get_config().get('name', 'Workflow')
        workflow_settings.load_config({
            '_TYPE': 'workflow',
            'name': name,
            'members': [
                {'id': '1', 'linked_id': None, 'loc_x': 20, 'loc_y': 64, 'config': {'_TYPE': 'user', 'name': 'You'}},
            ],
            'inputs': [],
        })
        self.current_value = 'workflow'
        workflow_settings.load()
        workflow_settings.update_config()

    def open_library(self):
        """Open the LibraryDialog to choose a saved item."""
        from gui.gui_utils.library_dialog import LibraryDialog
        member_modules = system.manager.modules.get_modules_in_folder(
            module_type='Members',
            fetch_keys=('name', 'kind_folder',)
        )
        kind = next(
            (kf for n, kf in member_modules
             if n == self.current_value),
            None,
        )
        dialog = LibraryDialog(
            parent=self,
            callback=self.on_library_selected,
            kind=kind,
            allow_references=True,
        )
        dialog.open()

    def on_library_selected(self, item, link=False):
        """Replace current member's config with selected library item."""
        from plugins.workflows.utils.workflows import (
            merge_config_into_workflow_config, resolve_linked_config,
        )

        item_data = item.data(0, Qt.UserRole)
        item_config = json.loads(item_data.get('config', '{}'))
        linked_id = (
            f"{item_data['table']}.{item_data['id']}" if link else None
        )

        draggable_member = None
        is_in_mini_view = (
            self.parent.parent.parent.__class__.__name__
            != 'MemberProxy'
        )
        if is_in_mini_view:
            if self.is_member_header:
                workflow_settings = self.parent.parent.parent.parent
                member_config_widget = self.parent.parent.parent
            else:
                workflow_settings = self.parent.parent.parent
                member_config_widget = workflow_settings.parent
                if (member_config_widget.__class__.__name__
                        == 'MemberConfigWidget'):
                    # Header of a nested workflow member
                    workflow_settings = member_config_widget.parent
                else:
                    # Workflow header — replace the entire workflow
                    new_config = merge_config_into_workflow_config(
                        item_config
                    )
                    if link:
                        new_config['linked_id'] = linked_id
                    workflow_settings.load_config(new_config)
                    self.current_value = item_config.get(
                        '_TYPE', self.current_value
                    )
                    workflow_settings.load()
                    workflow_settings.update_config()
                    return
            member_id = getattr(
                member_config_widget.config_widget,
                'member_id', None,
            )
            draggable_member = workflow_settings.members_in_view.get(
                member_id
            )
        else:
            member_proxy = self.parent.parent.parent
            draggable_member = member_proxy.parent
            workflow_settings = member_proxy.workflow_settings

        if draggable_member is not None:
            if link:
                item_config = (
                    resolve_linked_config(linked_id) or item_config
                )
            draggable_member.member_config = item_config
            draggable_member.linked_id = linked_id

        self.current_value = item_config.get(
            '_TYPE', self.current_value
        )
        workflow_settings.update_config()
        workflow_settings.load_config(workflow_settings.get_config())
        workflow_settings.load()

    def show_menu(self):
        """Show the dropdown menu"""
        if self.menu is None:
            self.menu = QMenu(self)
        # clear the menu
        self.menu.clear()

        self.menu.addAction('Choose from library', self.open_library)
        if self.is_workflow_header():
            self.menu.addAction('Empty workflow', self.set_empty_workflow)
        presets_menu = self.menu.addMenu('Presets')
        self.preset_menu.build_menu(presets_menu)
        self.menu.addSeparator()

        # populate the menu
        member_modules = system.manager.modules.get_modules_in_folder(
            module_type='Members',
            fetch_keys=('name', 'kind_folder', 'class',)
        )

        value_kind = next((kind_folder for name, kind_folder, module_class in member_modules if name == self.current_value), None)

        type_dict = {}
        for module_name, kind_folder, module_class in member_modules:
            if kind_folder not in type_dict:
                type_dict[kind_folder] = []
            type_dict[kind_folder].append((module_name, module_class))

        for module_kind, kind_modules in type_dict.items():
            if not module_kind:
                continue
            if value_kind:
                if value_kind != module_kind:
                    continue
            else:
                self.add_contxt_menu_header(self.menu, module_kind.capitalize())

            for module_name, module_class in kind_modules:
                if value_kind and module_name == self.current_value:
                    continue
                workflow_insert_mode = getattr(module_class, 'workflow_insert_mode', None)
                # if workflow_insert_mode == 'single':
                self.menu.addAction(module_name.capitalize(), partial(
                    self.set_member_type,
                    module_name
                ))
                # elif workflow_insert_mode == 'list':
                #     self.menu.addAction(module_name.capitalize(), partial(self.choose_member, 'AGENT'))
                # else:
                #     continue

        # set_kind = next((kind_folder for name, kind_folder in module_type_modules if name == value), None)

        # for module_name, module_class, baked, kind_folder in module_type_modules:

        button_rect = self.rect()
        menu_pos = self.mapToGlobal(button_rect.bottomLeft())
        self.menu.exec(menu_pos)