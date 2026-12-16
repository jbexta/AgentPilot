import asyncio
import json
import re
import uuid
from abc import abstractmethod

from openai import NotFoundError
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QInputDialog, QMessageBox

from gui import system
from utils import sql
from utils.helpers import BaseManager, display_message, llm_tool, set_module_type

SIP_HOST = 'sip.api.openai.com'
TOKEN_HEADER = 'X-AP-Token'  # correlates an outbound call we placed with OpenAI's incoming webhook
CALLER_HEADER = 'X-AP-Caller'  # an inbound call's number: the leg transferred to OpenAI comes from ours
CALL_OPENER = 'You placed this phone call to {to}. Its purpose: {purpose}'


def api_credentials(name):
    return next((v for k, v in system.manager.apis.items() if k.lower() == name.lower()), {})


class Carrier:
    """A carrier that can place calls and bridge them into OpenAI's SIP endpoint."""
    name = ''
    secrets = {}  # credentials key: (secret name, description)

    def __init__(self, manager):
        self.manager = manager

    def credentials(self):
        return {key: system.manager.secrets.get(name)
                for key, (name, _) in self.secrets.items()}

    @abstractmethod
    async def place_call(self, from_number, to_number, sip_uri, headers):
        """Dial the agent at ``sip_uri`` with the custom SIP ``headers`` first, so it is
        live before ``to_number`` rings. Returns the provider call id of the agent leg."""

    async def connect_contact(self, call_id, from_number, to_number):
        """Once the agent leg ``call_id`` answers, ring ``to_number`` and join it to that
        leg as soon as it answers. Returns the contact leg's call id. Providers that
        ring the contact themselves (from ``place_call``) leave this as is."""

    async def bridge(self, call_id, sip_uri, headers):
        """Transfer the inbound call ``call_id`` to ``sip_uri``."""

    @abstractmethod
    async def hangup(self, call_id):
        pass

    @abstractmethod
    async def caller_ids(self):
        """Phone numbers calls can be placed from."""

    def parse_webhook(self, headers, body):
        """Normalise a provider webhook into {'event', 'call_id', 'direction', 'from', 'to'} or None."""
        return None

    async def register_webhook(self, public_url):
        """Point the provider's call events at ``public_url`` (see the daemon's routes)."""

    async def ensure_allowed_countries(self, allowed_countries):
        """Permit outbound calls to ``allowed_countries`` (ISO codes)."""


@set_module_type(module_type='Managers')
class TelephonyManager(BaseManager):
    def __init__(self, system):
        super().__init__(system)
        self.providers = {}
        self.pending = {}   # token: {'agent_uuid': str, 'to': str}
        self.calls = {}     # provider call id: {'from', 'to', 'partner': call id}
        self.public_url = ''  # the current tunnel; changes whenever the daemon reopens it
        self.handled_sessions = set()  # OpenAI redelivers webhooks; act on each session once

    def take_over(self, old):
        """Keep the runtime state of the instance rebuilt from: the daemon's
        tunnel outlives a reload and only registers its URL once."""
        for attr in ('pending', 'calls', 'public_url', 'handled_sessions'):
            if hasattr(old, attr):
                setattr(self, attr, getattr(old, attr))

    def load(self):
        classes = system.manager.modules.get_modules_in_folder(
            module_type='Carriers', fetch_keys=('name', 'class'))
        self.providers = {name: cls(self) for name, cls in classes}
        secrets = system.manager.secrets
        for provider in self.providers.values():
            for name, description in provider.secrets.values():
                secrets.declare(name, description, 'telephony')
            secrets.migrate_api(
                provider.name,
                provider.secrets.get('client_key', (None,))[0],
                provider.secrets.get('api_key', (None,))[0])

    # ---- settings ----

    def setting(self, key, default=''):
        return system.manager.config.get(f'telephony.{key}', default)

    # Values the app manages itself (not settings-page fields) live in their own
    # settings row: the settings root rewrites app_config from its pages' fields,
    # which would drop anything else stored there.
    def state(self):
        row = sql.get_scalar("SELECT value FROM settings WHERE field = 'telephony_state'")
        return json.loads(row) if row else {}

    def save_state(self, **values):
        state = {**self.state(), **values}
        if sql.get_scalar("SELECT COUNT(*) FROM settings WHERE field = 'telephony_state'"):
            sql.execute("UPDATE settings SET value = ? WHERE field = 'telephony_state'", (json.dumps(state),))
        else:
            sql.execute("INSERT INTO settings (field, value) VALUES ('telephony_state', ?)", (json.dumps(state),))

    def provider(self):
        return self.providers.get(self.setting('provider'))

    def sip_uri(self):
        project_id = self.setting('openai_project_id')
        return f'sip:{project_id}@{SIP_HOST};transport=tls'

    def openai_client(self):
        from openai import AsyncOpenAI
        return AsyncOpenAI(api_key=api_credentials('openai').get('api_key'),
                           webhook_secret=self.state().get('openai_webhook_secret') or None)

    async def register_public_url(self, url):
        """The tunnel URL changes per launch: re-point OpenAI's and the provider's webhooks at it."""
        self.public_url = url
        client = self.openai_client()
        events = ['live.transport.incoming', 'realtime.call.incoming']
        endpoint_id = self.state().get('openai_webhook_id')
        try:
            if endpoint_id:
                try:
                    await client.webhooks.update(endpoint_id, url=f'{url}/openai', event_types=events)
                except NotFoundError:
                    endpoint_id = None
            if not endpoint_id:
                # earlier launches created endpoints whose ids were lost: replace them,
                # since the signing secret is only returned on creation
                listing = await client.webhooks.list()
                for stale in listing.data:
                    if stale.name == 'AgentPilot telephony':
                        await client.webhooks.delete(stale.id)
                endpoint = await client.webhooks.create(
                    name='AgentPilot telephony', url=f'{url}/openai', event_types=events)
                self.save_state(openai_webhook_id=endpoint.id, openai_webhook_secret=endpoint.signing_secret)
        except Exception as e:
            display_message(f'Could not register the OpenAI call webhook: {e}', icon=QMessageBox.Warning)
        provider = self.provider()
        if provider is not None:
            try:
                await provider.register_webhook(url)
                print(f'Telephony: {provider.name} webhook set to {url}')
            except Exception as e:
                display_message(f'Could not register the {provider.name} webhook: {e}', icon=QMessageBox.Warning)

    def allowed_countries(self):
        return [c.strip().upper() for c in self.setting('allowed_countries', 'GB').split(',') if c.strip()]

    async def apply_allowed_countries(self):
        """Called when the Allowed countries setting changes."""
        provider = self.provider()
        if provider is None or not provider.credentials().get('api_key'):
            return
        try:
            await provider.ensure_allowed_countries(self.allowed_countries())
        except Exception as e:
            display_message(f'Could not update the {provider.name} allowed countries: {e}',
                            icon=QMessageBox.Warning)

    def ask_number_to_verify(self):
        number, ok = QInputDialog.getText(None, 'Verify number', 'Number to verify as caller ID, '
                                          'in E.164 form:', text=self.setting('from_number'))
        return number.strip() if ok else ''

    async def setup_telnyx(self):
        """Create the Telnyx voice application and verify the from-number as caller ID,
        all through the API, so the portal is never needed."""
        telnyx = self.providers.get('telnyx')
        if telnyx is None or not telnyx.credentials().get('api_key'):
            display_message('Set TELNYX_API_KEY in Settings > Secrets first.',
                            icon=QMessageBox.Warning)
            return
        config = system.manager.config
        try:
            config['telephony.telnyx_connection_id'] = await telnyx.create_application(
                self.public_url, self.allowed_countries())
            number = self.ask_number_to_verify()
            if not number:
                display_message('Telnyx is set up.')
                return
            if number in await telnyx.caller_ids():
                display_message(f'Telnyx is set up and {number} is verified as caller ID.')
                return
            await telnyx.request_number_verification(number)
            code, ok = QInputDialog.getText(None, 'Verify number',
                                            f'Enter the code Telnyx sent by SMS to {number}:')
            if not ok or not code.strip():
                return
            await telnyx.submit_number_verification(number, code.strip())
            display_message(f'{number} is now verified as your caller ID.')
        except Exception as e:
            display_message(f'Telnyx setup failed: {e}', icon=QMessageBox.Critical)

    async def setup_twilio(self):
        """Enable the allowed countries, point the from-number at the webhook and
        verify it as caller ID, all through the API, so the console is never needed."""
        twilio = self.providers.get('twilio')
        if twilio is None or not twilio.credentials().get('api_key'):
            display_message('Set TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN in Settings > '
                            'Secrets first.', icon=QMessageBox.Warning)
            return
        try:
            await twilio.ensure_allowed_countries(self.allowed_countries())
            if self.public_url:
                await twilio.register_webhook(self.public_url)
            number = self.ask_number_to_verify()
            if not number:
                display_message('Twilio is set up.')
                return
            if number in await twilio.caller_ids():
                display_message(f'Twilio is set up and {number} can be used as caller ID.')
                return
            code = await twilio.request_number_verification(number)
            display_message(f'Twilio is calling {number}: answer and enter {code} on the keypad '
                            f'to verify it as your caller ID.')
        except Exception as e:
            display_message(f'Twilio setup failed: {e}', icon=QMessageBox.Critical)

    # ---- outbound ----

    async def caller_ids(self):
        provider = self.provider()
        if provider is None:
            return []
        try:
            return await provider.caller_ids()
        except Exception as e:
            display_message(f'Could not list the {provider.name} caller IDs: {e}', icon=QMessageBox.Warning)
            return []

    @llm_tool(
        name='call',
        description='Phone a contact or number. A live agent holds the call following `purpose`. '
                    'Returns the transcript per speaker, including the work of background agents the '
                    'call delegated to, once the call and that work have finished',
        params={
            'to': "A contact's name, or a phone number starting with +",
            'purpose': 'What the call is for, the agent is told this',
            'agent': 'Name of the live agent holding the call, defaults to Call with agent in Settings > Telephony',
        },
    )
    async def call(self, to: str, purpose: str, agent: str = ''):
        number = to
        if not to.startswith('+'):
            config = sql.get_scalar("SELECT config FROM entities WHERE kind = 'CONTACT' AND name = ?",
                                    (to,), load_json=True) or {}
            members = config.get('members', [])
            number = (members[0].get('config', {}) if members else config).get('phone_number')
        if not number:
            raise ValueError(f'No phone number for {to}')
        agent_uuid = agent and sql.get_scalar("SELECT uuid FROM entities WHERE kind = 'AGENT' AND name = ?", (agent,))
        if agent and not agent_uuid:
            raise ValueError(f'No agent named {agent}')
        opener = self.setting('call_opener', CALL_OPENER).replace('{to}', to).replace('{purpose}', purpose)
        done = self.start_call(number, agent_uuid, opener)
        workflow = done and await done
        if workflow is None:
            raise ValueError('The call failed')
        names = {member_id: m.config.get('name', 'Agent') for member_id, m in workflow.members.items()}
        lines = [f"{to if m.role == 'user' else names[m.member_id]}: {m.content}"
                 for m in workflow.message_history.messages if m.role in ('user', 'assistant')]
        for chat_id, name in sql.get_results(
                "SELECT id, name FROM contexts WHERE json_extract(metadata, '$.delegated_from') = ?",
                (workflow.context_id,)):
            lines.append(f'\n{name} worked in chat #{chat_id}:')
            lines += [f'{name}: {msg}' for msg in sql.get_results(
                "SELECT msg FROM contexts_messages WHERE context_id = ? AND role = 'assistant' ORDER BY id",
                (chat_id,), return_type='list')]
        return '\n'.join(lines)

    def start_call(self, to_number, agent_uuid=None, instructions=None):
        """Place a call to ``to_number`` from the From number, held by ``agent_uuid`` or the
        Call with agent in Settings > Telephony. Returns a future of the call's workflow, None on failure."""
        provider = self.provider()
        if provider is None:
            display_message('Telephony is not set up: choose a provider in Settings > Telephony.',
                            icon=QMessageBox.Warning)
            return
        if not self.public_url:
            display_message('The call webhook is not reachable yet: wait for the tunnel to come up '
                            '(the console reports it), then try again.', icon=QMessageBox.Warning)
            return
        from_number = self.setting('from_number')
        agent_uuid = (agent_uuid or self.rule_agent('Outgoing', self.contact(to_number)[0])
                      or self.setting('call_agent'))
        if not from_number or not agent_uuid:
            display_message('Choose a From number and a Call with agent in Settings > Telephony first.',
                            icon=QMessageBox.Warning)
            return
        done = asyncio.get_event_loop().create_future()
        asyncio.ensure_future(self._place_call(provider, from_number, to_number, agent_uuid, instructions, done))
        return done

    async def _place_call(self, provider, from_number, to_number, agent_uuid, instructions, done):
        token = uuid.uuid4().hex
        headers = {TOKEN_HEADER: token}
        call = {'from': from_number, 'to': to_number, 'done': done}
        self.pending[token] = {'agent_uuid': agent_uuid, 'instructions': instructions, 'to': to_number, 'call': call}
        try:
            call_id = await self._with_retry(lambda: provider.place_call(
                from_number=from_number,
                to_number=to_number,
                sip_uri=self.sip_uri(),
                headers=headers,
            ))
        except Exception as e:
            self.pending.pop(token, None)
            done.set_result(None)
            display_message(f'Call failed: {e}', icon=QMessageBox.Critical)
            return
        self.calls[call_id] = call
        print(f'Telephony: placed call {call_id} to {to_number} from {from_number}')
        display_message(f'Calling {to_number}...')

    @staticmethod
    async def _with_retry(make_request):
        """The VM's DNS drops out now and then: retry a connection failure once."""
        import aiohttp
        try:
            return await make_request()
        except aiohttp.ClientConnectorError:
            await asyncio.sleep(3)
            return await make_request()

    # ---- webhooks (called by the daemon) ----

    async def on_openai_incoming(self, session_id, sip_headers):
        """OpenAI has a pending SIP session: ours (outbound) or a caller (inbound)."""
        if session_id in self.handled_sessions:
            return
        self.handled_sessions.add(session_id)
        headers = {h['name'].lower(): h['value'] for h in sip_headers}
        token = headers.get(TOKEN_HEADER.lower())
        outbound = self.pending.pop(token, None) if token else None
        print(f'Telephony: OpenAI incoming session {session_id} token={token} outbound={bool(outbound)} '
              f'headers={[h["name"] for h in sip_headers]}')
        if outbound:
            done, workflow = outbound['call'].pop('done'), None
            try:
                workflow = await self.answer(session_id, outbound['agent_uuid'], outbound['instructions'],
                                             self.contact(outbound['to'])[1] or outbound['to'])
            finally:
                done.set_result(workflow)
            return
        caller = headers.get(CALLER_HEADER.lower()) or headers.get('from', 'unknown caller')
        self._ask_to_answer(session_id, caller)

    def _ask_to_answer(self, session_id, caller):
        contact_uuid, name = self.contact(caller)
        caller = name or caller
        rule_agent = self.rule_agent('Incoming', contact_uuid)
        box = QMessageBox()
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle('Incoming call')
        box.setText(f'Incoming call from {caller}')
        answer = box.addButton('Answer', QMessageBox.AcceptRole)
        box.addButton('Reject', QMessageBox.RejectRole)
        box.setWindowFlags(box.windowFlags() | Qt.WindowStaysOnTopHint)

        def on_click(button):
            if button is answer:
                asyncio.ensure_future(self.answer(
                    session_id, rule_agent or self.setting('answer_agent'),
                    f'You have just answered an incoming phone call from {caller}: '
                    f'they are on the line now. Greet them.', caller))
            else:
                asyncio.ensure_future(self.reject(session_id))

        box.buttonClicked.connect(on_click)
        box.show()
        if rule_agent:
            QTimer.singleShot(int(self.setting('auto_accept_after', 0)) * 1000, box,
                              lambda: box.isVisible() and answer.click())
        self._incoming_box = box  # keep a reference while it is open

    async def reject(self, session_id):
        await self.openai_client().live.sessions.reject(session_id)

    @staticmethod
    def contact(number):
        """The (uuid, name) of the contact with the phone number in ``number``, or (None, None)."""
        number = (re.search(r'\+?\d{6,}', number) or [number])[0]
        contacts = sql.get_results("""
            SELECT uuid, name, COALESCE(json_extract(config, '$.members[0].config.phone_number'),
                                  json_extract(config, '$.phone_number'), '')
            FROM entities WHERE kind = 'CONTACT'""")
        digits = lambda n: re.sub(r'\D', '', n)[-9:]
        return next(((uuid, name) for uuid, name, phone in contacts
                     if digits(phone) == digits(number)), (None, None))

    def rule_agent(self, direction, contact_uuid):
        """The agent of the first rule for ``direction`` covering the contact (None: an unsaved number)."""
        return next((rule.get('agent') for rule in self.setting('rules.data', None) or []
                     if rule.get('direction') == direction
                     and (contact_uuid or 'unsaved') in (rule.get('contacts') or [])), None)

    async def answer(self, session_id, agent_uuid, instructions=None, caller=None):
        """Accept the call with the live agent entity's config and run it as a background chat,
        naming the other party ``caller``. Returns its workflow once the call ends."""
        if not agent_uuid:
            display_message('No live agent set to answer calls in Settings > Telephony.',
                            icon=QMessageBox.Warning)
            await self.reject(session_id)
            return
        from plugins.workflows.members.workflow import Workflow
        from plugins.workflows.utils.workflows import merge_config_into_workflow_config
        config = sql.get_scalar("SELECT config FROM entities WHERE uuid = ?", (agent_uuid,), load_json=True)
        config = merge_config_into_workflow_config(config, entity_id=agent_uuid, entity_table='entities')
        workflow = Workflow(main=system.manager._main_gui, config=config, kind='CHAT')
        agent = next((m for m in workflow.members.values()
                      if m.config.get('_TYPE') == 'live_agent'), None)
        if agent is None:
            display_message('The chosen agent has no Live Agent member.', icon=QMessageBox.Warning)
            await self.reject(session_id)
            return
        params = await agent.session_params()
        from plugins.workflows.utils.live import LiveSession
        session = LiveSession(**params)
        try:
            await self.openai_client().live.sessions.accept(session_id, session=session.accept_config())
        except Exception as e:
            print(f'Telephony: accept failed: {e}')
            display_message(f'Could not accept the call: {e}', icon=QMessageBox.Critical)
            return
        print(f'Telephony: accepted {session_id}, starting {agent.name}')
        sql.execute("UPDATE contexts SET metadata = json_set(metadata, '$.caller', ?) WHERE id = ?",
                    (caller, workflow.ensure_context()))
        client = workflow.live_clients[agent.member_id]
        client.pending_session_id = session_id
        client.pending_instructions = instructions
        await system.manager.runs.start(workflow, from_member_id=agent.member_id)  # the run is the call
        return workflow

    async def on_provider_event(self, provider_name, headers, body):
        provider = self.providers.get(provider_name)
        if provider is None:
            return
        event = provider.parse_webhook(headers, body)
        if not event:
            return
        call = self.calls.get(event['call_id'])
        if event['event'] == 'answered' and call and 'to' in call and 'partner' not in call:
            print(f"Telephony: agent is on the line, ringing {call['to']}")
            try:
                contact_id = await provider.connect_contact(event['call_id'], call['from'], call['to'])
            except Exception as e:
                print(f'Telephony: dialling {call["to"]} failed: {e}')
                display_message(f'Call failed: {e}', icon=QMessageBox.Critical)
                await provider.hangup(event['call_id'])
                return
            if contact_id:
                call['partner'] = contact_id
                self.calls[contact_id] = {'partner': event['call_id']}
        elif event['event'] == 'incoming':
            print(f"Telephony: inbound call, transferring to {self.sip_uri()}")
            await provider.bridge(event['call_id'], self.sip_uri(), {CALLER_HEADER: event['from']})
        elif event['event'] == 'ended':
            ended = self.calls.pop(event['call_id'], None) or {}
            if 'done' in ended:  # the agent never joined
                ended['done'].set_result(None)
            partner = ended.get('partner')
            if partner in self.calls:  # e.g. the contact never answered: drop the agent leg
                self.calls.pop(partner)
                try:
                    await provider.hangup(partner)
                except Exception as e:
                    print(f'Telephony: hanging up {partner} failed: {e}')