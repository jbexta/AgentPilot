"""A2UI v1.0 surface state: components, data model and dynamic values."""

import copy
import json
import re

from PySide6.QtCore import QDateTime, Qt

VERSION = '1.0'
EXPRESSION = re.compile(r'\$\{([^{}]*)\}')
ARGUMENT = re.compile(r'''(\w+)\s*:\s*("(?:\\.|[^"\\])*"|'[^']*'|[^,]+)''')
TOKEN = re.compile('\0(\\d+)\0')


def parse_messages(text):
    """A2UI messages from a JSON list, a single message or JSONL. Lines
    that don't parse yet, such as a partly streamed one, are skipped."""
    try:
        data = json.loads(text)
        return data if isinstance(data, list) else [data]
    except ValueError:
        pass
    messages = []
    for line in text.splitlines():
        try:
            messages.append(json.loads(line))
        except ValueError:
            continue
    return messages


def absolute_path(path, scope):
    """A JSON pointer, relative paths resolved against a template item's scope."""
    return path if path.startswith('/') else f'{scope}/{path}'


def is_valid(result):
    return bool(result.get('valid')) if isinstance(result, dict) else bool(result)


def to_text(value):
    if value is None:
        return ''
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return json.dumps(value) if isinstance(value, (dict, list)) else str(value)


def to_number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def in_range(n, low, high):
    return n is not None and (low is None or n >= low) and (high is None or n <= high)


def format_number(value=None, decimals=None, grouping=True):
    n = to_number(value)
    if n is None:
        return to_text(value)
    if decimals is None:
        return format(int(n) if n.is_integer() else n, ',' if grouping else '')
    return format(n, f"{',' if grouping else ''}.{int(decimals)}f")


def format_date(value=None, format='yyyy-MM-dd'):
    date = QDateTime.fromString(to_text(value), Qt.ISODate)
    qt_format = format.replace('EEEE', 'dddd').replace('EEE', 'ddd').replace('a', 'AP')
    return date.toString(qt_format) if date.isValid() else to_text(value)


def pluralize(value=None, **forms):
    category = {0: 'zero', 1: 'one', 2: 'two'}.get(to_number(value), 'other')
    return forms.get(category, forms.get('other', ''))


FUNCTIONS = {
    'required': lambda value=None: value not in (None, '', []),
    'regex': lambda value=None, pattern='': len(pattern) <= 256 and len(to_text(value)) <= 4096
    and re.search(pattern, to_text(value)) is not None,
    'length': lambda value=None, min=None, max=None: in_range(len(to_text(value)), min, max),
    'numeric': lambda value=None, min=None, max=None: in_range(to_number(value), min, max),
    'email': lambda value=None: re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', to_text(value)) is not None,
    'formatNumber': format_number,
    'formatCurrency': lambda value=None, currency='USD', decimals=2, grouping=True:
    f'{format_number(value, decimals, grouping)} {currency}',
    'formatDate': format_date,
    'pluralize': pluralize,
    'and': lambda values=(): all(map(is_valid, values)),
    'or': lambda values=(): any(map(is_valid, values)),
    'not': lambda value=None: not is_valid(value),
}


def surface_id(message):
    """The surfaceId of an A2UI message, or None."""
    body = next((v for v in message.values() if isinstance(v, dict) and 'surfaceId' in v), None)
    return body and body['surfaceId']


def build_surfaces(messages, surfaces=None):
    """The surfaces a list of A2UI messages leaves, by id, applied onto
    `surfaces` if given."""
    surfaces = {} if surfaces is None else surfaces
    for message in messages:
        sid = surface_id(message)
        if sid is None:
            continue
        if 'deleteSurface' in message:
            surfaces.pop(sid, None)
        else:
            surfaces.setdefault(sid, Surface(sid)).apply(message)
    return surfaces


class Surface:
    """The components and data model of one A2UI surface, and the user's
    action if the agent hasn't updated it since."""

    def __init__(self, surface_id):
        self.id = surface_id
        self.components = {}
        self.data = {}
        self.action = None

    def apply(self, message):
        """Apply a createSurface, updateComponents, updateDataModel or action message."""
        message = copy.deepcopy(message)
        self.action = message.get('action')
        if 'createSurface' in message:
            body = message['createSurface']
            self.components = {c['id']: c for c in body.get('components', [])}
            self.data = body.get('dataModel', {})
        elif 'updateComponents' in message:
            self.components.update({c['id']: c for c in message['updateComponents']['components']})
        elif 'updateDataModel' in message:
            body = message['updateDataModel']
            self.set(body.get('path', '/'), body.get('value'))

    @staticmethod
    def keys(pointer):
        return [k.replace('~1', '/').replace('~0', '~') for k in pointer.strip('/').split('/') if k]

    def get(self, pointer):
        node = self.data
        for key in self.keys(pointer):
            if isinstance(node, list) and key.isdigit() and int(key) < len(node):
                node = node[int(key)]
            elif isinstance(node, dict) and key in node:
                node = node[key]
            else:
                return None
        return node

    def set(self, pointer, value):
        """Set a value in the data model, deleting it if the value is None."""
        *parents, last = self.keys(pointer) or [None]
        if last is None:
            self.data = value if isinstance(value, dict) else {}
            return
        node = self.data
        for key, next_key in zip(parents, parents[1:] + [last]):
            if isinstance(node, list):
                node = node[int(key)]
                continue
            if not isinstance(node.get(key), (dict, list)):
                node[key] = [] if next_key.isdigit() else {}
            node = node[key]
        if isinstance(node, list):
            index = int(last)
            if index >= len(node):
                node.extend([None] * (index - len(node) + 1))
            if value is None:
                node.pop(index)
            else:
                node[index] = value
        elif value is None:
            node.pop(last, None)
        else:
            node[last] = value

    def resolve(self, value, scope=''):
        """The current value of a literal, `@path` binding or `@call`."""
        if isinstance(value, dict) and '@path' in value:
            return self.get(absolute_path(value['@path'], scope))
        if isinstance(value, dict) and '@call' in value:
            return self.call(value, scope)
        if isinstance(value, list):
            return [self.resolve(v, scope) for v in value]
        return value

    def call(self, function_call, scope=''):
        name, args = function_call['@call'], function_call.get('args', {})
        if name == '@index':
            index = scope.rpartition('/')[2]
            return int(index) + int(self.resolve(args.get('offset', 0), scope)) if index.isdigit() else None
        if name == 'formatString':
            return self.format_string(to_text(self.resolve(args.get('value'), scope)), scope)
        try:
            return FUNCTIONS[name](**{k: self.resolve(v, scope) for k, v in args.items()})
        except (KeyError, TypeError, ValueError, re.error):
            return None

    def format_string(self, template, scope=''):
        """Interpolate `${expression}`s, innermost first. Evaluated values are
        kept in tokens so outer function calls receive them typed."""
        values = []

        def evaluate(match):
            values.append(self.evaluate(match.group(1).strip(), scope, values))
            return f'\0{len(values) - 1}\0'

        text, count = template.replace('\\${', '\1'), 1
        while count:
            text, count = EXPRESSION.subn(evaluate, text)
        return TOKEN.sub(lambda m: to_text(values[int(m.group(1))]), text).replace('\1', '${')

    def evaluate(self, expression, scope, values):
        token = TOKEN.fullmatch(expression)
        if token:
            return values[int(token.group(1))]
        call = re.fullmatch(r'([\w@]+)\((.*)\)', expression, re.S)
        if call:
            args = {k: self.evaluate(v.strip(), scope, values) for k, v in ARGUMENT.findall(call.group(2))}
            return self.call({'@call': call.group(1), 'args': args}, scope)
        if expression[:1] == "'":
            return expression[1:-1]
        try:
            return json.loads(expression)
        except ValueError:
            return self.get(absolute_path(expression, scope))

    def failed_checks(self, component, scope=''):
        """Messages of the component's `@checks` that fail."""
        return [
            check.get('message', 'Invalid value')
            for check in component.get('@checks', [])
            if not is_valid(self.resolve(check.get('condition'), scope))
        ]

    def children(self, child_list, scope=''):
        """(component id, scope) pairs of a static or template child list."""
        if isinstance(child_list, list):
            return [(child_id, scope) for child_id in child_list]
        if not isinstance(child_list, dict):
            return []
        path = absolute_path(child_list.get('path', ''), scope)
        items = self.get(path)
        count = len(items) if isinstance(items, list) else 0
        return [(child_list.get('componentId'), f'{path}/{i}') for i in range(count)]

    def resolve_event(self, event, scope=''):
        """The action payload of an `event` action, its context resolved."""
        action = {
            'name': event.get('name'),
            'surfaceId': self.id,
            'context': {k: self.resolve(v, scope) for k, v in event.get('context', {}).items()},
        }
        if 'userMessage' in event:
            action['userMessage'] = to_text(self.resolve(event['userMessage'], scope))
        return action
