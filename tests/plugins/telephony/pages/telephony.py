import json
import time

from gui import system
from gui.tests import _load_mirror
from utils import sql

PAGE = 'Plugins/telephony/Telephony page'
_tel = _load_mirror('plugins.telephony.managers.telephony')
_pages = _load_mirror('plugins.workflows.pages.__init__')


def _app_config():
    return json.loads(sql.get_scalar(
        "SELECT value FROM settings WHERE field = 'app_config'"))


def _saved(key):
    return _app_config().get(f'telephony.{key}')


def _items(combo):
    return [combo.itemText(i) for i in range(combo.count())]


def _pick(ui, combo, value):
    """Pick the item with data ``value`` from a combo field's popup."""
    ui.click_widget(combo)
    ui.wait_until(lambda: combo._filter_popup.isVisible(),
                  message="The combo's popup didn't open")

    def row_coords():
        view = combo._filter_popup.list_view
        row = combo.findData(value)
        center = view.visualRect(view.model().index(row, 0)).center()
        point = view.viewport().mapToGlobal(center)
        return point.x(), point.y()
    ui.click_coords(*ui.run_on_main(row_coords))


def _retype(ui, widget, text):
    ui.click_widget(widget)
    ui.hotkey('ctrl', 'a')
    ui.type_text(text)


def test_telephony_page(main, ui):
    mgr = _tel._mgr()
    original = sql.get_scalar(
        "SELECT value FROM settings WHERE field = 'app_config'")
    page = _pages.open_page(main, ui, 'telephony')
    fields, rules = page.widgets
    calls = []
    caller_ids = {'numbers': []}

    async def fake_caller_ids():
        return list(caller_ids['numbers'])

    original_items = fields.from_number_wgt.items
    try:
        with _tel._patched(
                mgr, caller_ids=fake_caller_ids,
                apply_allowed_countries=_tel._recorder(calls, 'countries'),
                setup_telnyx=_tel._recorder(calls, 'telnyx'),
                setup_twilio=_tel._recorder(calls, 'twilio'),
                public_url=_tel.URL):
            _check_page(ui, page, fields, rules, calls, caller_ids)
    finally:
        ui.dismiss_modals()
        fields.from_number_wgt.items = original_items
        sql.execute("UPDATE settings SET value = ? WHERE field = 'app_config'",
                    (original,))
        sql.execute("DELETE FROM entities WHERE name GLOB 'ZZ_tel*'")
        settings = main.main_pages.pages['settings']
        ui.run_on_main(system.manager.config.load)
        ui.run_on_main(lambda: (settings.load_config(), settings.load()))


def _check_page(ui, page, fields, rules, calls, caller_ids):
    CALL_OPENER = type(_tel._mgr()).call.__globals__['CALL_OPENER']

    with ui.feature(PAGE):
        assert ui.run_on_main(lambda: (
            fields.conf_namespace, rules.conf_namespace)) == (
            'telephony', 'telephony.rules')

    with ui.feature(f'{PAGE}/defaults'):
        assert ui.run_on_main(lambda: (
            fields.provider_wgt.get_value(),
            fields.call_opener_wgt.get_value(),
            fields.allowed_countries_wgt.get_value(),
            fields.port_wgt.get_value(),
            fields.auto_accept_after_wgt.get_value(),
        )) == ('', CALL_OPENER, 'GB', 8765, 0)

    with ui.feature(f'{PAGE}/saves settings'):
        _retype(ui, fields.openai_project_id_wgt, 'proj_zz_page')
        ui.wait_until(lambda: _saved('openai_project_id') == 'proj_zz_page',
                      message="The OpenAI project ID wasn't saved")
        _retype(ui, fields.auto_accept_after_wgt, '5')
        ui.wait_until(lambda: _saved('auto_accept_after') == 5,
                      message="Auto-accept after wasn't saved")
        assert system.manager.config.get(
            'telephony.openai_project_id') == 'proj_zz_page', (
            "The app config wasn't reloaded")

    with ui.feature(f'{PAGE}/agent choices'):
        for name, config in (
                ('ZZ_tel_live', {'_TYPE': 'live_agent'}),
                ('ZZ_tel_nested', {'_TYPE': 'workflow', 'members': [
                    {'config': {'_TYPE': 'user'}},
                    {'config': {'_TYPE': 'live_agent'}}]}),
                ('ZZ_tel_plain', {'_TYPE': 'agent'})):
            sql.execute("INSERT INTO entities (name, kind, config) "
                        "VALUES (?, 'AGENT', ?)", (name, json.dumps(config)))
        for combo in (fields.call_agent_wgt, fields.answer_agent_wgt):
            ui.run_on_main(combo.load)
            names = ui.run_on_main(lambda c=combo: _items(c))
            assert {'ZZ_tel_live', 'ZZ_tel_nested', 'Live (Guest)'} <= set(
                names), names
            assert 'ZZ_tel_plain' not in names, (
                "An agent without a live agent member is offered")
        live = sql.get_scalar(
            "SELECT uuid FROM entities WHERE name = 'ZZ_tel_live'")
        _pick(ui, fields.call_agent_wgt, live)
        ui.wait_until(lambda: _saved('call_agent') == live,
                      message="Call with agent wasn't saved as its uuid")

    with ui.feature(f'{PAGE}/From number choices'):
        before = ui.run_on_main(lambda: _items(fields.from_number_wgt))
        ui.run_on_main(fields.load)
        time.sleep(0.5)
        assert ui.run_on_main(lambda: _items(fields.from_number_wgt)) == (
            before), "Without caller IDs the saved number wasn't kept"
        numbers = ['+440000000011', '+440000000022']
        caller_ids['numbers'] = numbers
        ui.run_on_main(fields.load)
        ui.wait_until(lambda: _items(fields.from_number_wgt) == numbers,
                      message="The provider's caller IDs aren't listed")
        _pick(ui, fields.from_number_wgt, numbers[1])
        ui.wait_until(lambda: _saved('from_number') == numbers[1],
                      message="The From number wasn't saved")

    with ui.feature(f'{PAGE}/public URL'):
        ui.wait_until(lambda: fields.public_url_wgt.get_value() == _tel.URL,
                      message="The tunnel URL isn't shown")
        assert ui.run_on_main(fields.public_url_wgt.widget.isReadOnly), (
            "The public URL can be edited")

    with ui.feature(f'{PAGE}/allowed countries applied'):
        _retype(ui, fields.allowed_countries_wgt, 'GB, US')
        assert not [c for c in calls if c[0] == 'countries'], (
            "The countries were applied while typing")
        ui.wait_until(lambda: [c for c in calls if c[0] == 'countries'],
                      timeout=5, message="The countries weren't applied")
        time.sleep(2)
        assert [c[0] for c in calls].count('countries') == 1, calls
        assert _saved('allowed_countries') == 'GB, US'

    with ui.feature(f'{PAGE}/setup buttons'):
        for button, name in ((fields.set_up_telnyx_wgt, 'telnyx'),
                             (fields.set_up_twilio_wgt, 'twilio')):
            ui.click_widget(button)
            ui.wait_until(lambda n=name: (n,) in calls,
                          message=f"Set up {name} didn't run its setup")

    def saved_rules():
        return _saved('rules.data') or []

    with ui.feature(f'{PAGE}/Rules/add'):
        count = len(saved_rules())
        ui.click_widget(rules.tree_buttons.inner_widget.btn_add)
        ui.wait_until(lambda: len(saved_rules()) == count + 1,
                      message="Add didn't save a rule")
        rule = saved_rules()[-1]
        assert (rule['direction'], rule['contacts'] or []) == (
            'Incoming', []), rule

    with ui.feature(f'{PAGE}/Rules'):
        item = ui.run_on_main(
            lambda: rules.tree.topLevelItem(rules.tree.topLevelItemCount() - 1))
        direction = ui.run_on_main(lambda: rules.tree.itemWidget(item, 0))
        _pick(ui, direction, 'Outgoing')
        ui.wait_until(lambda: saved_rules()[-1]['direction'] == 'Outgoing',
                      message="The rule's direction wasn't saved")
        assert _tel._mgr().setting('rules.data')[-1]['direction'] == (
            'Outgoing'), "The manager doesn't see the saved rule"

    with ui.feature(f'{PAGE}/Rules/delete'):
        count = len(saved_rules())
        ui.run_on_main(lambda: rules.tree.setCurrentItem(item))
        ui.click_widget(rules.tree_buttons.inner_widget.btn_delete)
        ui.wait_until(lambda: len(saved_rules()) == count - 1,
                      message="Delete didn't remove the rule")
