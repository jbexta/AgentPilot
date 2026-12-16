from gui.tests import _load_mirror

h = _load_mirror('plugins.workflows.pages.__init__')
contacts = _load_mirror('plugins.workflows.pages.contacts')
CONTACT = 'ZZ_contact_details'
EMAIL = 'zz@example.com'
NUMBER = '+447700900456'


def test_contact_details(main, ui):
    page = h.open_page(main, ui, 'contacts')
    try:
        contacts.clean_up(ui, page)
        settings = contacts.add_contact(page, ui, CONTACT)

        with ui.feature('Plugins/workflows/Pages/Contacts/contact details'):
            assert all(ui.run_on_main(lambda: [
                getattr(settings, f'{key}_wgt').isVisible()
                for key in ('type', 'company', 'phone_number', 'email')])), (
                "The contact's settings don't show every detail")

        with ui.feature('Plugins/workflows/Pages/Contacts/contact details/type options'):
            assert ui.run_on_main(lambda: (
                settings.type_wgt.currentText(),
                [settings.type_wgt.itemText(i)
                 for i in range(settings.type_wgt.count())],
            )) == ('Individual', ['Individual', 'Company'])
            h.pick_combo(ui, settings.type_wgt, 'Company')
            ui.wait_until(
                lambda: contacts.member_config(CONTACT).get('type') == 'Company',
                timeout=5, message="Choosing Company didn't save")

        with ui.feature('Plugins/workflows/Pages/Contacts/contact details/saved'):
            contacts.type_detail(ui, page, 'phone_number', NUMBER)
            contacts.type_detail(ui, page, 'email', EMAIL)
            ui.wait_until(
                lambda: (contacts.member_config(CONTACT).get('phone_number'),
                         contacts.member_config(CONTACT).get('email'))
                == (NUMBER, EMAIL),
                timeout=5, message="The phone number and email didn't save")
    finally:
        contacts.clean_up(ui, page)
