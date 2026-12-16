import asyncio
import inspect
import json
import os
import sys
from functools import partial

from plugins.workflows.managers.environments import Environment
from plugins.workflows.utils.jsonrpc import JsonRpcClient, JsonRpcError
from utils import _safe_worker

DEFAULT_IMPORTS = [
    'math', 'json', 're', 'datetime', 'statistics', 'collections', 'random',
]
DEFAULT_METHODS = []


class SafeIntegratedEnvironment(Environment):
    """Runs Python with RestrictedPython in kept-open worker processes,
    allowing only the chosen imports and app methods."""
    wrap_preamble = ''

    def __init__(self, config):
        super().__init__(config)
        self.idle_workers = []
        self.max_idle_workers = 2

    @property
    def methods(self):
        return self.config.get('safe.methods', DEFAULT_METHODS)

    async def run_code(self, lang, code, venv_path=None, workflow=None):
        """Runs the code in a worker. Allowed paths that aren't methods,
        e.g. `workflow.params`, are sent with it as values."""
        if lang.lower() != 'python':
            raise ValueError(
                f"Language '{lang}' is not supported. "
                f"Only Python is supported.")
        values = {}
        for path in self.methods:
            if workflow or not path.startswith('workflow.'):
                target = self.resolve(path, workflow)
                if not callable(target):
                    values[path] = json.loads(
                        json.dumps(target, default=str))
        worker = await self.take_worker()
        worker.workflow = workflow
        minutes = self.config.get('safe.timeout')
        try:
            async with asyncio.timeout(minutes and minutes * 60):
                result = await worker.request(
                    'run', {'code': code, 'values': values})
        except JsonRpcError as e:
            result = e
        except TimeoutError:
            await worker.disconnect()
            raise TimeoutError(f'The code ran for over {minutes} minutes')
        except BaseException:
            await worker.disconnect()
            raise
        worker.workflow = None
        if len(self.idle_workers) < self.max_idle_workers:
            self.idle_workers.append(worker)
        else:
            await worker.disconnect()
        if isinstance(result, JsonRpcError):
            raise result
        return result['output']

    async def take_worker(self):
        while self.idle_workers:
            worker = self.idle_workers.pop()
            if not worker.exited.done():
                return worker
        config = json.dumps({
            'imports': self.config.get('safe.imports', DEFAULT_IMPORTS),
            'methods': self.methods,
            'memory_mb': self.config.get('safe.memory_mb'),
        })
        if getattr(sys, 'frozen', False):
            command = [sys.executable, '--safe-worker', config]
        else:
            command = [sys.executable, '-I', _safe_worker.__file__, config]
        worker = JsonRpcClient(
            command, cwd=None, env=os.environ.copy(),
            on_notification=None, on_request=None,
            on_stderr=print, jsonrpc_header=False,
        )
        worker.on_request = partial(self.call_method, worker)
        await worker.__aenter__()
        return worker

    def resolve(self, path, workflow):
        """The app object at an allowed path, from `system`, `sql` or the
        workflow running the code."""
        from gui import system
        from utils import sql
        root, *attrs = path.split('.')
        target = {'system': system, 'sql': sql, 'workflow': workflow}.get(root)
        if path not in self.methods or not attrs or target is None:
            raise PermissionError(f"'{path}' is not an allowed app method")
        for attr in attrs:
            target = getattr(target, attr)
        return target

    async def call_method(self, worker, method, params):
        """Runs an allowed app method for the worker, as a JSON value."""
        target = self.resolve(params['path'], worker.workflow)
        result = target(*params['args'], **params['kwargs'])
        if inspect.isawaitable(result):
            result = await result
        return {'value': json.loads(json.dumps(result, default=str))}

    def close(self):
        """Closes the workers, e.g. when the settings change."""
        self.max_idle_workers = 0
        for worker in self.idle_workers:
            asyncio.ensure_future(worker.disconnect())
        self.idle_workers.clear()
