"""Runs restricted Python for the safe_integrated environment, in its own
process. It only uses the standard library and RestrictedPython, so none of
the app is loaded here.

Messages are JSON lines without the `jsonrpc` header, like `JsonRpcClient`:
the app requests `run`, and the code's app methods request `call` back."""
import builtins
import importlib
import json
import operator
import os
import queue
import sys
import threading
import types
import warnings

EXTRA_BUILTINS = (
    'all', 'any', 'bytes', 'dict', 'enumerate', 'filter', 'format',
    'frozenset', 'iter', 'list', 'map', 'max', 'min', 'next', 'reversed',
    'set', 'sorted', 'sum', 'tuple', 'zip',
)
INPLACE_OPERATORS = {
    '+=': operator.iadd, '-=': operator.isub, '*=': operator.imul,
    '/=': operator.itruediv, '//=': operator.ifloordiv,
    '%=': operator.imod, '**=': operator.ipow, '<<=': operator.ilshift,
    '>>=': operator.irshift, '&=': operator.iand, '|=': operator.ior,
    '^=': operator.ixor, '@=': operator.imatmul,
}


def main(config_json):
    config = json.loads(config_json)
    if config.get('memory_mb') and os.name == 'posix':
        import resource
        limit = config['memory_mb'] * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))

    from RestrictedPython import compile_restricted, safe_builtins
    from RestrictedPython.Guards import (
        full_write_guard, guarded_iter_unpack_sequence,
        guarded_unpack_sequence, safer_getattr_raise)
    from RestrictedPython.PrintCollector import PrintCollector

    warnings.simplefilter('ignore', SyntaxWarning)
    protocol = os.fdopen(os.dup(1), 'w', buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    runs, replies = queue.Queue(), queue.Queue()
    threading.Thread(
        target=read_messages, args=(runs, replies), daemon=True).start()

    def send(message):
        protocol.write(json.dumps(message) + '\n')

    class AppPath:
        """A path into the app, e.g. `sql.execute`, called in the app."""
        def __init__(self, path):
            self._path = path

        def __getattr__(self, name):
            if name.startswith('_'):  # e.g. the write guard's check
                raise AttributeError(name)
            child = AppPath(f'{self._path}.{name}')
            setattr(self, name, child)
            return child

        def __call__(self, *args, **kwargs):
            send({'id': 'call', 'method': 'call', 'params': {
                'path': self._path, 'args': args, 'kwargs': kwargs}})
            reply = replies.get()
            if 'error' in reply:
                raise RuntimeError(reply['error']['message'])
            return reply['result']['value']

    imports = set(config['imports'])
    restricted_builtins = {
        **safe_builtins,
        **{name: getattr(builtins, name) for name in EXTRA_BUILTINS},
        '__import__': lambda *args, **kwargs: guarded_import(
            imports, *args, **kwargs),
        'getattr': safer_getattr_raise,
    }
    while True:
        message = runs.get()
        printed = PrintCollector(safer_getattr_raise)
        app_roots = {path.split('.')[0]: AppPath(path.split('.')[0])
                     for path in config['methods']}
        for path, value in message['params']['values'].items():
            root, *parents, name = path.split('.')
            node = app_roots[root]
            for part in parents:
                node = getattr(node, part)
            setattr(node, name, value)
        restricted_globals = {
            '__builtins__': restricted_builtins,
            '__name__': '__main__',
            '__metaclass__': writable_class,
            '_getattr_': safer_getattr_raise,
            '_getitem_': operator.getitem,
            '_getiter_': iter,
            '_iter_unpack_sequence_': guarded_iter_unpack_sequence,
            '_unpack_sequence_': guarded_unpack_sequence,
            '_write_': full_write_guard,
            '_inplacevar_': lambda op, x, y: INPLACE_OPERATORS[op](x, y),
            '_apply_': lambda func, *args, **kwargs: func(*args, **kwargs),
            '_print_': lambda _getattr_=None: printed,
            'json': module_view(set(), json),
            **app_roots,
        }
        try:
            byte_code = compile_restricted(
                message['params']['code'], '<inline>', 'exec')
        except SyntaxError as e:
            send({'id': message['id'], 'error': {
                'message': '\n'.join(e.args[0])}})
            continue
        try:
            exec(byte_code, restricted_globals)
            send({'id': message['id'], 'result': {'output': printed()}})
        except Exception as e:
            send({'id': message['id'], 'error': {
                'message': f'{type(e).__name__}: {e}'}})


def writable_class(name, bases, namespace):
    """Builds the code's own classes, letting it set their attributes."""
    return type(name, bases, {**namespace, '_guarded_writes': True})


def read_messages(runs, replies):
    """Queues the app's messages, exiting when the app closes the pipe."""
    for line in sys.stdin:
        message = json.loads(line)
        (runs if message.get('method') == 'run' else replies).put(message)
    os._exit(0)


def guarded_import(imports, name, globals=None, locals=None, fromlist=(),
                   level=0):
    """Imports an allowed module as a filtered copy. `import a.b` binds `a`,
    so it needs `a` allowed too."""
    if fromlist == []:  # the interpreter's own, e.g. `time` for date.today()
        return importlib.import_module(name)
    top = name.partition('.')[0]
    if level or name not in imports or not (fromlist or top in imports):
        raise ImportError(f"Importing '{name}' is not allowed")
    module = importlib.import_module(name)
    for item in fromlist or ():
        if f'{name}.{item}' in imports:
            importlib.import_module(f'{name}.{item}')
    return module_view(imports, module if fromlist else sys.modules[top])


def module_view(imports, module):
    """A copy of a module's public attributes, leaving out the modules it
    references unless they're allowed too, e.g. `datetime.sys`."""
    view = types.ModuleType(module.__name__)
    for key, value in vars(module).items():
        if key.startswith('_'):
            continue
        if isinstance(value, types.ModuleType):
            if f'{module.__name__}.{key}' not in imports:
                continue
            value = module_view(imports, value)
        setattr(view, key, value)
    return view


if __name__ == '__main__':
    main(sys.argv[1])
