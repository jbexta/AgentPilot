import asyncio

from PySide6.QtCore import QTimer

from gui import system
from gui.widgets.config_fields import ConfigFields
from gui.widgets.config_joined import ConfigJoined
from gui.widgets.config_json_tree import ConfigJsonTree
from plugins.telephony.managers.telephony import CALL_OPENER
from utils.helpers import set_module_type

LIVE_AGENTS = """
    SELECT name, uuid
    FROM entities e
    WHERE kind = 'AGENT'
        AND (json_extract(e.config, '$._TYPE') = 'live_agent'
            OR EXISTS (
                SELECT 1 FROM json_each(json_extract(e.config, '$.members')) m
                WHERE json_extract(m.value, '$.config._TYPE') = 'live_agent'))
    ORDER BY name"""


@set_module_type('Pages')
class Page_Telephony_Settings(ConfigJoined):
    display_name = 'Telephony'
    icon_path = ':/resources/icon-call.png'
    page_type = 'settings'

    def __init__(self, parent):
        super().__init__(parent=parent)
        self.conf_namespace = 'telephony'
        self.propagate_config = True  # saves must bubble up to the settings root
        self.widgets = [
            self.Telephony_Fields(parent=self),
            self.Telephony_Rules(parent=self),
        ]
        self.add_stretch_to_end = True

    class Telephony_Fields(ConfigFields):
        def __init__(self, parent):
            super().__init__(parent=parent)
            self.conf_namespace = 'telephony'
            # the field saves on every keystroke: apply to Telnyx once typing has paused
            self._countries_timer = QTimer(self)
            self._countries_timer.setSingleShot(True)
            self._countries_timer.setInterval(1500)
            self._countries_timer.timeout.connect(
                lambda: asyncio.ensure_future(system.manager.telephony.apply_allowed_countries()))
            self.auto_label_width = True
            self.margin_left = 20
            self.schema = [
                {
                    'text': 'Provider',
                    'type': ('', 'telnyx', 'twilio'),
                    'default': '',
                    'tooltip': 'Credentials go on the APIs page: a "Telnyx" entry with its API key, '
                               'or a "Twilio" entry with the account SID as client key and the auth '
                               'token as API key. Leave blank to turn telephony off.',
                },
                {
                    'text': 'From number',
                    'type': 'combo',
                    'items': [system.manager.telephony.setting('from_number')],
                    'width': 200,
                    'default': '',
                    'tooltip': 'The number calls are placed from: one the provider account owns, or one '
                               'verified as caller ID with the setup button.',
                },
                {
                    'text': 'Call with agent',
                    'key': 'call_agent',
                    'type': 'combo',
                    'query': LIVE_AGENTS,
                    'fetch_keys': ('name', 'uuid'),
                    'width': 200,
                    'default': '',
                    'tooltip': 'The live agent that places outgoing calls no Outgoing rule covers.',
                },
                {
                    'text': 'Call opener',
                    'key': 'call_opener',
                    'type': str,
                    'width': 400,
                    'default': CALL_OPENER,
                    'tooltip': 'Told to the agent when it places a call. {to} and {purpose} are '
                               'filled in.',
                },
                {
                    'text': 'Answer with agent',
                    'key': 'answer_agent',
                    'type': 'combo',
                    'query': LIVE_AGENTS,
                    'fetch_keys': ('name', 'uuid'),
                    'width': 200,
                    'default': '',
                    'tooltip': 'The live agent that answers incoming calls no Incoming rule covers, '
                               'when you click Answer.',
                },
                {
                    'text': 'Auto-accept after',
                    'key': 'auto_accept_after',
                    'type': int,
                    'minimum': 0,
                    'maximum': 15,
                    'default': 0,
                    'tooltip': 'Calls an Incoming rule covers are answered automatically after this '
                               'many seconds, unless answered or rejected first.',
                },
                {
                    'text': 'OpenAI project ID',
                    'type': str,
                    'default': '',
                    'tooltip': 'Calls are bridged to sip:<project id>@sip.api.openai.com.',
                },
                {
                    'text': 'Allowed countries',
                    'type': str,
                    'default': 'GB',
                    'tooltip': 'Countries calls may be placed to, as comma-separated ISO codes such as '
                               'GB, US. Applied to the selected provider when changed, and by its '
                               'setup button.',
                },
                {
                    'text': 'Telnyx connection ID',
                    'type': str,
                    'default': '',
                    'tooltip': 'The Telnyx voice application calls are placed through. "Set up Telnyx" '
                               'creates it for you; its webhook URL is kept up to date automatically.',
                    'row_key': 'telnyx',
                },
                {
                    'text': 'Set up Telnyx',
                    'type': 'button',
                    'target': self.setup_telnyx,
                    'label_position': None,
                    'tooltip': 'Creates the voice application and outbound profile through the Telnyx '
                               'API, then verifies the From number as caller ID by SMS code.',
                    'row_key': 'telnyx',
                },
                {
                    'text': 'Set up Twilio',
                    'type': 'button',
                    'target': self.setup_twilio,
                    'label_position': None,
                    'tooltip': 'Enables the allowed countries and points the From number at the '
                               'webhook through the Twilio API, then verifies the From number as '
                               'caller ID with a call from Twilio if the account does not own it.',
                },
                {
                    'text': 'Public URL',
                    'type': str,
                    'default': '',
                    'readonly': True,
                    'tooltip': 'Filled in automatically: a Cloudflare quick tunnel is opened to the '
                               'listener whenever a provider is set, and OpenAI and the provider are '
                               'pointed at it.',
                },
                {
                    'text': 'Port',
                    'type': int,
                    'minimum': 1024,
                    'maximum': 65535,
                    'default': 8765,
                },
            ]

        def load(self):
            super().load()
            self.public_url_wgt.set_value(system.manager.telephony.public_url)
            asyncio.ensure_future(self.load_caller_ids())

        async def load_caller_ids(self):
            self.from_number_wgt.items = await system.manager.telephony.caller_ids() or self.from_number_wgt.items
            self.from_number_wgt.load()
            super().load()

        def update_config(self):
            before = self.config.get('telephony.allowed_countries')
            super().update_config()
            if self.config.get('telephony.allowed_countries') != before:
                self._countries_timer.start()

        def setup_telnyx(self):
            asyncio.ensure_future(system.manager.telephony.setup_telnyx())

        def setup_twilio(self):
            asyncio.ensure_future(system.manager.telephony.setup_twilio())

    class Telephony_Rules(ConfigJsonTree):
        """The first rule matching a call's direction and contact picks its live agent."""
        def __init__(self, parent):
            super().__init__(
                parent=parent,
                add_item_options={'title': 'NA', 'prompt': 'NA'},
                del_item_options={'title': 'NA', 'prompt': 'NA'},
            )
            self.conf_namespace = 'telephony.rules'
            self.schema = [
                {
                    'text': 'Direction',
                    'type': ('Incoming', 'Outgoing'),
                    'width': 100,
                    'default': 'Incoming',
                },
                {
                    'text': 'Contacts',
                    'type': 'multi_select',
                    'items': {'unsaved': 'Unsaved numbers'},
                    'query': "SELECT name, uuid FROM entities WHERE kind = 'CONTACT' ORDER BY name",
                    'stretch': True,
                    'default': [],
                },
                {
                    'text': 'Agent',
                    'type': 'combo',
                    'query': LIVE_AGENTS,
                    'fetch_keys': ('name', 'uuid'),
                    'width': 200,
                    'default': '',
                },
            ]
