import asyncio
import json

from plugins.a2ui.utils.surface import VERSION, build_surfaces, parse_messages, surface_id
from plugins.a2ui.utils.validation import BASIC_CATALOG_ID, validate
from utils.helpers import BaseManager, llm_tool

RENDER_UI_DESCRIPTION = '''Show the user an interactive UI in the chat, built from A2UI v1.0 messages, \
and by default wait for them to press a Button. Returns the Button's action message as JSON, its \
context resolved. Invalid messages return VALIDATION_FAILED errors to fix and retry.

Messages are {"version": "1.0", <kind>: {...}}, one of:
- createSurface {surfaceId, catalogId: "https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json", \
components, dataModel}
- updateComponents {surfaceId, components}: adds or replaces components by id
- updateDataModel {surfaceId, path, value}: sets a JSON pointer, null deletes it
Updating a surface you created earlier shows it again, changed, as a new message, with the data \
the user submitted.

Components are a flat list of {"id", "component", ...props}. The top one has the id "root", and \
others are referred to by id:
Text{text (markdown), variant: body|caption}, Image{url, variant: icon|avatar|smallFeature|mediumFeature|\
largeFeature|header, fit: contain|cover}, Icon{name, e.g. check star mail search settings person info}, \
Video{url}, AudioPlayer{url}, Row/Column{children, justify: start|center|end|spaceBetween|spaceAround|\
spaceEvenly, align: start|center|end|stretch}, List{children, direction: vertical|horizontal}, Card{child}, \
Tabs{tabs: [{title, child}]}, Divider{axis}, Modal{trigger, content}, Button{child, variant: \
default|primary|borderless, action: {event: {name, context: {key: value}}}}, TextField{label, value, \
placeholder, variant: shortText|longText|number|obscured}, CheckBox{label, value}, ChoicePicker{label, \
options: [{label, value}], value: [selected values], variant: mutuallyExclusive|multipleSelection, \
displayStyle: checkbox|chips, filterable}, Slider{label, min, max, steps, value}, DateTimeInput{label, \
value (ISO 8601), enableDate, enableTime}. A child of a Row or Column can have a weight.

A value is a literal, {"@path": "/a/b"} bound to the data model, or {"@call": name, "args": {...}}. \
Inputs write to the path their value is bound to. children can be a template {"componentId", "path"} \
repeated for each item of a list, where paths without a leading / are relative to the item.
Functions: formatString(value: "Hi ${/user/name}"), formatNumber(value, decimals), \
formatCurrency(value, currency), formatDate(value, format), pluralize(value, one, other), \
required(value), regex(value, pattern), length(value, min, max), numeric(value, min, max), email(value), \
and(values), or(values), not(value), @index(offset).
"@checks": [{"condition": {"@call": "required", "args": {"value": {"@path": "/x"}}}, "message": "..."}] \
on an input shows the message once edited, on a Button disables it.

Example: [{"version": "1.0", "createSurface": {"surfaceId": "contact", "catalogId": \
"https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json", "dataModel": {"name": ""}, "components": [\
{"id": "root", "component": "Card", "child": "col"}, \
{"id": "col", "component": "Column", "children": ["name", "send"]}, \
{"id": "name", "component": "TextField", "label": "Name", "value": {"@path": "/name"}}, \
{"id": "send_label", "component": "Text", "text": "Send"}, \
{"id": "send", "component": "Button", "variant": "primary", "child": "send_label", \
"action": {"event": {"name": "send", "context": {"name": {"@path": "/name"}}}}}]}}]'''


class A2uiManager(BaseManager):
    """Renders A2UI surfaces in an agent's chat and routes the user's actions
    back to it."""

    def __init__(self, system):
        super().__init__(system, store_data=False)
        self.pending = {}  # context_id: Future of the action message a render_ui call waits for

    def take_over(self, old):
        self.pending = old.pending

    @staticmethod
    def shown_surfaces(workflow):
        """The latest state of each surface in a chat, by id."""
        shown = {}
        for message in workflow.message_history.messages:
            if message.role == 'a2ui':
                shown.update(build_surfaces(parse_messages(message.content)))
        return shown

    @llm_tool(
        description=RENDER_UI_DESCRIPTION,
        params={
            'messages': 'A JSON list of A2UI v1.0 messages',
            'wait_for_action': 'Wait for the user to press a Button and return its action. When false, '
                               'return at once and the action arrives later as a message',
        },
    )
    async def render_ui(self, messages: str, wait_for_action: bool = True, caller_member=None):
        workflow, context_id = caller_member.workflow, caller_member.workflow.context_id
        messages = json.loads(messages)
        shown = self.shown_surfaces(workflow)
        errors = validate(messages, {sid: surface.components for sid, surface in shown.items()})
        if errors:
            raise ValueError(json.dumps(errors))

        updated = {surface_id(m) for m in messages}
        surfaces = build_surfaces(messages, {sid: s for sid, s in shown.items() if sid in updated})
        if surfaces:
            caller_member.save_output('a2ui', json.dumps([{'version': VERSION, 'createSurface': {
                'surfaceId': s.id, 'catalogId': BASIC_CATALOG_ID,
                'components': list(s.components.values()), 'dataModel': s.data,
            }} for s in surfaces.values()]))
        chat_widget = self.system.runs.get_display(context_id)
        if chat_widget:
            chat_widget.message_collection.refresh(block_autorun=True)
            for container in chat_widget.message_collection.chat_bubbles:
                if hasattr(container.bubble, 'update_locks'):
                    container.bubble.update_locks()

        has_button = any(
            c.get('component') == 'Button' and 'event' in c.get('action', {})
            for s in surfaces.values() for c in s.components.values()
        )
        if not wait_for_action or not has_button:
            return 'Rendered'

        future = self.pending[context_id] = asyncio.get_running_loop().create_future()
        try:
            while not future.done():
                run = self.system.runs.runs.get(context_id)
                if run is not None and run.stopped:
                    raise RuntimeError('Stopped before the user acted')
                await asyncio.wait([future], timeout=0.5)
            return future.result()
        finally:
            if self.pending.get(context_id) is future:
                del self.pending[context_id]

    def submit(self, bubble, surface, action_message):
        """Record the user's action and input on the surface's message, and
        give the action to the agent waiting for it, or send it as a message."""
        workflow = bubble.parent.parent.workflow
        context_id = workflow.context_id
        data = {'version': VERSION, 'updateDataModel': {'surfaceId': surface.id, 'path': '/', 'value': surface.data}}
        content = json.dumps(parse_messages(bubble.text) + [data, action_message])
        workflow.update_message(bubble.msg_id, content)
        bubble.setMarkdownText(content)

        text = json.dumps(action_message)
        future = self.pending.pop(context_id, None)
        if future is not None and not future.done():
            future.set_result(text)
        elif not self.system.runs.hold_message(context_id, text):
            asyncio.ensure_future(workflow.send_message(text, role='a2ui_action'))
