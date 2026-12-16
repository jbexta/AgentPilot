import json

from PySide6.QtWidgets import QMessageBox

from gui import system
from utils import sql
from utils.helpers import display_message
from gui.widgets.config_db_tree import ConfigDBTree
from plugins.workflows.widgets.workflow_settings import WorkflowSettings


class Page_Contacts(ConfigDBTree):
    display_name = 'Contacts'
    icon_path = ":/resources/icon-user.png"
    page_type = 'main'

    def __init__(self, parent):
        super().__init__(
            parent=parent,
            manager='contacts',
            query="""
                SELECT
                    name,
                    id,
                    config,
                    uuid,
                    folder_id
                FROM entities
                WHERE kind = :kind
                ORDER BY pinned DESC, ordr, name COLLATE NOCASE""",
            schema=[
                {
                    'text': 'Name',
                    'key': 'name',
                    'type': str,
                    'stretch': True,
                    'image_key': 'config',
                },
                {
                    'text': 'id',
                    'key': 'id',
                    'type': int,
                    'visible': False,
                },
                {
                    'text': 'config',
                    'type': str,
                    'visible': False,
                },
                {
                    'text': 'uuid',
                    'key': 'uuid',
                    'type': str,
                    'visible': False,
                },
            ],
            layout_type='horizontal',
            config_widget=self.Contact_Config_Widget(parent=self),
            tree_header_hidden=True,
            readonly=True,
            searchable=True,
            kind='CONTACT',
            folder_key='contacts',
            extra_buttons=[
                {
                    'text': 'Call',
                    'icon_path': ':/resources/icon-call.png',
                    'target': self.call_contact,
                },
            ],
        )
        self.splitter.setSizes([400, 1000])

    def context_menu_items(self):
        return [
            {'type': 'separator'},
            {'text': 'Call', 'target': self.call_contact},
        ]

    def selected_contact(self):
        """Returns (name, phone_number) of the selected contact, or None."""
        item_id = self.tree.get_selected_item_id()
        if item_id is None:
            return None
        name, config = sql.get_results(
            "SELECT name, config FROM entities WHERE id = ?", (item_id,), return_type='tuple')
        config = json.loads(config)
        members = config.get('members', [])
        member_config = members[0].get('config', {}) if members else config
        return name, member_config.get('phone_number', '')

    @staticmethod
    def telephony():
        telephony = getattr(system.manager, 'telephony', None)
        if telephony is None:
            display_message('The telephony plugin is not loaded.', icon=QMessageBox.Warning)
        return telephony

    def call_contact(self):
        contact = self.selected_contact()
        if not contact:
            return
        name, phone_number = contact
        if not phone_number:
            display_message(f'{name} has no phone number', icon=QMessageBox.Warning)
            return
        telephony = self.telephony()
        if telephony is not None:
            telephony.start_call(phone_number)

    class Contact_Config_Widget(WorkflowSettings):
        def __init__(self, parent):
            super().__init__(
                parent=parent,
                kind='CONTACT',
            )
