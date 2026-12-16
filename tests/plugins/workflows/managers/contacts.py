import json

from gui import system
from utils import sql

TEST_CONTACT = 'ZZ_test_contact'


def test_contacts(main, ui):
    contacts = system.manager.contacts
    try:
        with ui.feature('Plugins/workflows/Managers/contacts/add()'):
            contact_id = json.loads(
                ui.run_on_main(lambda: contacts.add_item(TEST_CONTACT)))['id']
            kind, config = sql.get_results(
                "SELECT kind, config FROM entities WHERE id = ?",
                (contact_id,), return_type='tuple')
            config = json.loads(config)
            assert kind == 'CONTACT', f"Contact stored as {kind!r}"
            assert (config['_TYPE'], config['name']) == (
                'contact', TEST_CONTACT), f"Wrong contact config: {config}"

        with ui.feature(
                'Plugins/workflows/Managers/contacts/scoped to contacts'):
            agent_id = sql.execute(
                "INSERT INTO entities (name, kind, config) "
                "VALUES (?, 'AGENT', '{}')", (TEST_CONTACT,))
            listed = json.loads(ui.run_on_main(
                lambda: contacts.list_items(search=TEST_CONTACT)))
            assert [i['id'] for i in listed] == [contact_id], (
                f"Contacts listed an agent: {listed}")
            try:
                ui.run_on_main(lambda: contacts.get_item(agent_id))
            except ValueError:
                pass
            else:
                raise AssertionError("get_item returned an agent")

        with ui.feature('Plugins/workflows/Managers/contacts'):
            uuid = sql.get_scalar("SELECT uuid FROM entities WHERE id = ?",
                                  (contact_id,))
            assert contacts[uuid]['name'] == TEST_CONTACT, (
                f"The contact's workflow wasn't loaded: {contacts.get(uuid)}")
            item = json.loads(ui.run_on_main(lambda: contacts.update_item(
                contact_id, config='{"zz_flag": 1}')))
            assert item['config'] == {'_TYPE': 'contact',
                                      'name': TEST_CONTACT, 'zz_flag': 1}, (
                f"Updating lost the workflow config: {item}")
            ui.run_on_main(lambda: contacts.delete_item(contact_id))
            listed = json.loads(ui.run_on_main(
                lambda: contacts.list_items(search=TEST_CONTACT)))
            assert listed == [], f"The deleted contact is listed: {listed}"
    finally:
        sql.execute("DELETE FROM entities WHERE name = ?", (TEST_CONTACT,))
        ui.run_on_main(contacts.load)
