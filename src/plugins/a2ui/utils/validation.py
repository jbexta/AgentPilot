"""Validates A2UI v1.0 messages against the basic catalog the renderer supports."""

from plugins.a2ui.utils.surface import FUNCTIONS

BASIC_CATALOG_ID = 'https://a2ui.org/specification/v1_0/catalogs/basic/catalog.json'
MESSAGE_KINDS = ('createSurface', 'updateComponents', 'updateDataModel')
REQUIRED = {
    'Text': ('text',), 'Image': ('url',), 'Icon': ('name',), 'Video': ('url',), 'AudioPlayer': ('url',),
    'Row': ('children',), 'Column': ('children',), 'List': ('children',), 'Card': ('child',),
    'Tabs': ('tabs',), 'Modal': ('trigger', 'content'), 'Divider': (), 'Button': ('child', 'action'),
    'TextField': ('label', 'value'), 'CheckBox': ('label', 'value'), 'ChoicePicker': ('options', 'value'),
    'Slider': ('value', 'max'), 'DateTimeInput': ('value',),
}
FUNCTION_NAMES = {*FUNCTIONS, 'formatString', 'openUrl', '@index'}


def child_ids(component):
    """The ids of the components a component refers to."""
    children = component.get('children')
    ids = list(children) if isinstance(children, list) else []
    if isinstance(children, dict):
        ids.append(children.get('componentId'))
    ids += [component[key] for key in ('child', 'trigger', 'content') if key in component]
    return ids + [tab.get('child') for tab in component.get('tabs', []) if isinstance(tab, dict)]


def function_calls(value, path):
    """(path, name) of every `@call` in a value."""
    if isinstance(value, dict):
        if '@call' in value:
            yield path, value['@call']
        for key, item in value.items():
            yield from function_calls(item, f'{path}/{key}')
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from function_calls(item, f'{path}/{i}')


def validate(messages, existing):
    """VALIDATION_FAILED errors of a list of A2UI messages. `existing` maps
    the ids of surfaces already shown to their components."""
    errors = []
    surfaces = {sid: dict(components) for sid, components in existing.items()}
    changed = set()

    def fail(sid, path, message):
        errors.append({'code': 'VALIDATION_FAILED', 'surfaceId': sid, 'path': path, 'message': message})

    for i, message in enumerate(messages):
        kinds = [k for k in MESSAGE_KINDS if k in message] if isinstance(message, dict) else []
        if len(kinds) != 1 or message.get('version') != '1.0':
            fail(None, f'/{i}', f'A message needs "version": "1.0" and one of {", ".join(MESSAGE_KINDS)}')
            continue
        kind = kinds[0]
        body = message[kind] if isinstance(message[kind], dict) else {}
        sid = body.get('surfaceId')
        if not isinstance(sid, str):
            fail(None, f'/{i}/{kind}/surfaceId', 'surfaceId is required')
            continue
        if kind == 'createSurface':
            if sid in surfaces:
                fail(sid, f'/{i}/{kind}/surfaceId', 'The surface exists, update it or use a new surfaceId')
                continue
            if body.get('catalogId') != BASIC_CATALOG_ID:
                fail(sid, f'/{i}/{kind}/catalogId', f'catalogId must be {BASIC_CATALOG_ID}')
            surfaces[sid] = {}
        elif sid not in surfaces:
            fail(sid, f'/{i}/{kind}/surfaceId', 'Unknown surface, create it first')
            continue
        changed.add(sid)
        for j, component in enumerate(body.get('components', [])):
            path = f'/{i}/{kind}/components/{j}'
            name = component.get('component') if isinstance(component, dict) else None
            if name not in REQUIRED or not isinstance(component.get('id'), str):
                fail(sid, path, f'A component needs an "id" and a "component" of {", ".join(REQUIRED)}')
                continue
            missing = [key for key in REQUIRED[name] if key not in component]
            if missing:
                fail(sid, path, f'{name} requires {", ".join(missing)}')
            for call_path, call in function_calls(component, path):
                if call not in FUNCTION_NAMES:
                    fail(sid, call_path, f'Unknown function {call!r}')
            surfaces[sid][component['id']] = component

    for sid in changed & surfaces.keys():
        components = surfaces[sid]
        if 'root' not in components:
            fail(sid, '/components', 'No component has the id "root"')
        for component in components.values():
            for child_id in child_ids(component):
                if child_id not in components:
                    fail(sid, f"/components/{component['id']}", f'Refers to the missing component {child_id!r}')
    return errors
