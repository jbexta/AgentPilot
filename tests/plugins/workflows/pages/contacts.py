from PySide6.QtCore import Qt

from gui import system
from gui.tests import _load_mirror
from plugins.workflows.widgets.contact_settings import ContactSettings
from utils import sql

h = _load_mirror('plugins.workflows.pages.__init__')
CONTACT = 'ZZ_contact'
NO_PHONE = 'ZZ_contact_nophone'
FOLDER = 'ZZ_contact_folder'
NUMBER = '+447700900123'


def test_contacts_call(main, ui):
    page = h.open_page(main, ui, 'contacts')
    telephony = _FakeTelephony()
    had_telephony = hasattr(system.manager, 'telephony')
    old_telephony = getattr(system.manager, 'telephony', None)
    system.manager.telephony = telephony
    try:
        clean_up(ui, page)
        with ui.feature('Plugins/workflows/Pages/Contacts'):
            add_contact(page, ui, CONTACT)
            assert not ui.run_on_main(lambda: page.tree.currentItem().flags()
                                      & Qt.ItemIsEditable), (
                "Contact rows can be edited in place")
        type_detail(ui, page, 'phone_number', NUMBER)
        ui.wait_until(lambda: member_config(CONTACT).get('phone_number')
                      == NUMBER, timeout=5, message="The number didn't save")

        with ui.feature('Plugins/workflows/Pages/Contacts/call/button'):
            ui.click_widget(page.tree_buttons.inner_widget.btn_call)
            ui.wait_until(lambda: telephony.calls == [NUMBER],
                          message="Call didn't call the contact's number")

        with ui.feature('Plugins/workflows/Pages/Contacts/call/context menu'):
            h.context_action(page, ui, CONTACT, 'Call')
            ui.wait_until(lambda: telephony.calls == [NUMBER, NUMBER],
                          message="Call in the menu didn't call the number")

        with ui.feature('Plugins/workflows/Pages/Contacts/call/no phone number'):
            add_contact(page, ui, NO_PHONE)
            h.clear_notifications(main, ui)
            ui.click_widget(page.tree_buttons.inner_widget.btn_call)
            h.wait_notified(main, ui, f'{NO_PHONE} has no phone number')
            assert len(telephony.calls) == 2, "A contact without a number was called"

        with ui.feature('Plugins/workflows/Pages/Contacts/call/telephony not loaded'):
            h.select(page, ui, CONTACT)
            h.clear_notifications(main, ui)
            system.manager.telephony = None
            try:
                ui.click_widget(page.tree_buttons.inner_widget.btn_call)
                h.wait_notified(main, ui, 'The telephony plugin is not loaded.')
            finally:
                system.manager.telephony = telephony
            assert len(telephony.calls) == 2

        with ui.feature('Plugins/workflows/Pages/Contacts/call/nothing selected'):
            ui.click_widget(page.tree_buttons.inner_widget.btn_new_folder)
            h.answer_prompt(ui, FOLDER)
            ui.wait_until(lambda: FOLDER in ui.tree_names(page.tree),
                          message="New Folder didn't add the folder")
            h.select(page, ui, FOLDER)
            h.clear_notifications(main, ui)
            ui.click_widget(page.tree_buttons.inner_widget.btn_call)
            assert len(telephony.calls) == 2, "Calling a folder placed a call"
            assert not ui.run_on_main(
                lambda: main.notification_manager.notifications), (
                "Calling a folder showed a notification")
    finally:
        if had_telephony:
            system.manager.telephony = old_telephony
        else:
            del system.manager.telephony
        clean_up(ui, page)


class _FakeTelephony:
    def __init__(self):
        self.calls = []

    def start_call(self, to_number, *args, **kwargs):
        self.calls.append(to_number)


def add_contact(page, ui, name):
    h.add_item(page, ui, name)
    ui.wait_until(lambda: (page.get_selected_item_id() is not None
                           and page.get_selected_item_id() == _contact_id(name)),
                  message=f"Add didn't add and select {name!r}")
    return ui.wait_until(lambda: contact_settings(page),
                         message="The contact's settings aren't shown")


def contact_settings(page):
    """The shown ContactSettings of the selected contact, else None."""
    return next((w for w in page.findChildren(ContactSettings)
                 if w.isVisible()), None)


def type_detail(ui, page, key, text):
    settings = ui.wait_until(lambda: contact_settings(page),
                             message="The contact's settings aren't shown")
    h.type_into(ui, getattr(settings, f'{key}_wgt'), text)


def member_config(name):
    """The contact's member config, where its details are kept."""
    config = sql.get_scalar(
        "SELECT config FROM entities WHERE name = ? AND kind = 'CONTACT'",
        (name,), load_json=True) or {}
    members = config.get('members', [])
    return members[0].get('config', {}) if members else config


def clean_up(ui, page):
    ui.dismiss_modals()
    sql.execute("DELETE FROM entities WHERE name LIKE 'ZZ_contact%'")
    sql.execute("DELETE FROM folders WHERE name = ? AND type = 'contacts'",
                (FOLDER,))
    ui.run_on_main(page.load)


def _contact_id(name):
    return sql.get_scalar(
        "SELECT id FROM entities WHERE name = ? AND kind = 'CONTACT'", (name,))
