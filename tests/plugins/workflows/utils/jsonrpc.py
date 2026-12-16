import asyncio
import os
import shutil
import sys
import tempfile

from plugins.workflows.utils.jsonrpc import JsonRpcClient, JsonRpcError

P = 'Plugins/workflows/Utils/jsonrpc'
AGENT = '''
import json
import sys


def send(msg):
    sys.stdout.write(json.dumps(msg) + '\\n')
    sys.stdout.flush()


print('zz not json', flush=True)
sys.stderr.write('zz stderr line\\n')
sys.stderr.flush()
send({'method': 'zz/bare'})
while line := sys.stdin.readline():
    msg = json.loads(line)
    method = msg.get('method')
    if method is None:
        send({'method': 'zz/answered', 'params': {'reply': msg}})
    elif method == 'echo':
        send({'id': msg['id'], 'result': {'received': msg}})
    elif method == 'fail':
        send({'id': msg['id'], 'error': {
            'code': 7, 'message': 'zz failed', 'data': 'zz data'}})
    elif method == 'ask':
        send({'id': 'a1', 'method': msg['params']['method'], 'params': {}})
        send({'id': msg['id'], 'result': 'asked'})
    elif method == 'note':
        send({'method': 'zz/notified', 'params': {'got': msg}})
    elif method == 'exit':
        sys.exit(0)
'''


def _session(ui, script, body, header=True):
    """Run ``body(client, notes, errors)`` with a client of the fake agent
    and return its result, with the notifications and stderr lines."""
    notes, errors = [], []

    async def on_request(method, params):
        if method == 'zz/raise':
            raise RuntimeError('zz handler failed')
        if method != 'zz/none':
            return {'ok': method, 'params': params}

    async def run():
        client = JsonRpcClient(
            [sys.executable, '-u', script], os.path.dirname(script), None,
            lambda method, params: notes.append((method, params)),
            on_request, errors.append, jsonrpc_header=header)
        async with client:
            return await body(client, notes, errors)

    loop = ui.run_on_main(asyncio.get_event_loop)
    result = asyncio.run_coroutine_threadsafe(run(), loop).result(30)
    return result, notes, errors


async def _note(notes, method, timeout=10):
    for _ in range(int(timeout / 0.02)):
        found = [params for m, params in notes if m == method]
        if found:
            return found[0]
        await asyncio.sleep(0.02)
    raise AssertionError(f"No {method} notification: {notes}")


def test_jsonrpc_client(main, ui):
    tmp = tempfile.mkdtemp()
    script = os.path.join(tmp, 'zz_agent.py')
    with open(script, 'w') as f:
        f.write(AGENT)

    async def ask(client, notes, method):
        assert await client.request('ask', {'method': method}) == 'asked'
        return (await _note(notes, 'zz/answered'))['reply']

    try:
        with ui.feature(f'{P}/requests'):
            async def requests(client, notes, errors):
                first = await client.request('echo', {'a': 1})
                second = await client.request('echo', {})
                try:
                    await client.request('fail', {})
                except JsonRpcError as e:
                    return first, second, e
                raise AssertionError("An error reply didn't raise")

            (first, second, error), _, _ = _session(ui, script, requests)
            assert first == {'received': {
                'jsonrpc': '2.0', 'id': 1, 'method': 'echo',
                'params': {'a': 1}}}, first
            assert second['received']['id'] == 2, second
            assert (str(error), error.code) == ('zz failed zz data', 7), (
                str(error), error.code)

        with ui.feature(f'{P}/notifications'):
            async def notifications(client, notes, errors):
                await client.notify('note', {'x': 1})
                got = await _note(notes, 'zz/notified')
                for _ in range(250):
                    if errors:
                        break
                    await asyncio.sleep(0.02)
                return got

            got, notes, errors = _session(ui, script, notifications)
            assert got == {'got': {'jsonrpc': '2.0', 'method': 'note',
                                   'params': {'x': 1}}}, got
            assert notes[0] == ('zz/bare', {}), (
                f"A notification without params wasn't passed on: {notes}")
            assert errors == ['zz stderr line'], errors

        with ui.feature(f'{P}/agent requests'):
            async def agent_requests(client, notes, errors):
                replies = []
                for method in ('zz/perm', 'zz/none', 'zz/raise'):
                    replies.append(await ask(client, notes, method))
                    notes.clear()
                return replies

            (ok, missing, raised), _, _ = _session(ui, script, agent_requests)
            assert ok == {'jsonrpc': '2.0', 'id': 'a1', 'result': {
                'ok': 'zz/perm', 'params': {}}}, ok
            assert missing['error'] == {
                'code': -32601, 'message': 'Method not found: zz/none'}, (
                missing)
            assert raised['error'] == {
                'code': -32603, 'message': 'zz handler failed'}, raised

        with ui.feature(f'{P}/no header'):
            async def no_header(client, notes, errors):
                echo = await client.request('echo', {})
                return echo, await ask(client, notes, 'zz/perm')

            (echo, reply), _, _ = _session(ui, script, no_header,
                                           header=False)
            assert echo == {'received': {'id': 1, 'method': 'echo',
                                         'params': {}}}, echo
            assert 'jsonrpc' not in reply, reply

        with ui.feature(f'{P}/process exit'):
            async def process_exit(client, notes, errors):
                try:
                    await client.request('exit', {})
                except ConnectionError as e:
                    await asyncio.wait_for(client.exited, 5)
                    await client._proc.wait()
                    return str(e)
                raise AssertionError("A pending request outlived the agent")

            message, _, _ = _session(ui, script, process_exit)
            assert message == 'The agent process exited', message
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
