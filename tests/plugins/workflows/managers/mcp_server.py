import asyncio

import aiohttp

from gui import system
from plugins.workflows.managers.mcp_server import MCP_PROTOCOL_VERSION


def _await(ui, coro, timeout=30):
    loop = ui.run_on_main(asyncio.get_event_loop)
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)


async def _post(url, msg):
    async with aiohttp.ClientSession() as session:
        async with session.post(url, json=msg) as resp:
            body = await resp.json() if resp.status == 200 else None
            return resp.status, body


async def _get(url):
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as resp:
            return resp.status


async def _echo(args):
    return f"echo {args.get('text', '')}", False


def _rpc(ui, url, method, params=None, msg_id=1):
    status, body = _await(ui, _post(url, {
        'jsonrpc': '2.0', 'id': msg_id, 'method': method,
        'params': params or {}}))
    assert status == 200 and body['id'] == msg_id, (status, body)
    return body


def test_mcp_server(main, ui):
    server = system.manager.mcp_server
    tools = [{'name': 'zz_echo', 'description': 'Echoes text',
              'schema': {'type': 'object', 'properties': {
                  'text': {'type': 'string'}}},
              'handler': _echo}]
    token = None
    try:
        with ui.feature('Plugins/workflows/Managers/mcp_server/register()'):
            url, token = _await(ui, server.register(tools))
            assert url == f'http://127.0.0.1:{server.port}/mcp/{token}', url
            assert server.port and server.runner is not None
            runner = server.runner
            url_2, token_2 = _await(ui, server.register([]))
            assert token_2 != token and server.runner is runner, (
                "A second session started another server")
            server.unregister(token_2)

        with ui.feature('Plugins/workflows/Managers/mcp_server/initialize'):
            result = _rpc(ui, url, 'initialize',
                          {'protocolVersion': '2024-11-05'})['result']
            assert result == {
                'protocolVersion': '2024-11-05',
                'capabilities': {'tools': {}},
                'serverInfo': {'name': 'agentpilot', 'version': '1.0'},
            }, result
            result = _rpc(ui, url, 'initialize')['result']
            assert result['protocolVersion'] == MCP_PROTOCOL_VERSION
            assert _rpc(ui, url, 'ping', msg_id=2) == {
                'jsonrpc': '2.0', 'id': 2, 'result': {}}

        with ui.feature('Plugins/workflows/Managers/mcp_server/tools/list'):
            result = _rpc(ui, url, 'tools/list')['result']
            assert result == {'tools': [{
                'name': 'zz_echo', 'description': 'Echoes text',
                'inputSchema': tools[0]['schema']}]}, result

        with ui.feature('Plugins/workflows/Managers/mcp_server/tools/call'):
            result = _rpc(ui, url, 'tools/call', {
                'name': 'zz_echo', 'arguments': {'text': 'hi'}})['result']
            assert result == {'content': [{'type': 'text', 'text': 'echo hi'}],
                              'isError': False}, result
            result = _rpc(ui, url, 'tools/call', {'name': 'zz_nope'})['result']
            assert result == {
                'content': [{'type': 'text', 'text': 'Unknown tool: zz_nope'}],
                'isError': True}, result

        with ui.feature(
                'Plugins/workflows/Managers/mcp_server/protocol errors'):
            body = _rpc(ui, url, 'zz/unknown')
            assert body['error'] == {
                'code': -32601, 'message': 'Method not found: zz/unknown'}, body
            status, _ = _await(ui, _post(url, {
                'jsonrpc': '2.0', 'method': 'notifications/initialized'}))
            assert status == 202, status
            assert _await(ui, _get(url)) == 405
            bad_url = url.rsplit('/', 1)[0] + '/zz-bad-token'
            status, _ = _await(ui, _post(bad_url, {'id': 1, 'method': 'ping'}))
            assert status == 404, status

        with ui.feature('Plugins/workflows/Managers/mcp_server/unregister()'):
            server.unregister(token)
            status, _ = _await(ui, _post(url, {'id': 1, 'method': 'ping'}))
            assert status == 404, status
            server.unregister(token)  # unknown tokens are ignored

        with ui.feature('Plugins/workflows/Managers/mcp_server/take_over()'):
            rebuilt = ui.run_on_main(lambda: type(server)(system.manager))
            rebuilt.take_over(server)
            assert (rebuilt.runner, rebuilt.port) == (server.runner,
                                                      server.port)
            assert rebuilt.sessions is server.sessions
    finally:
        if token:
            server.unregister(token)


def test_mcp_server_session(main, ui):
    server = system.manager.mcp_server
    tools = [{'name': 'zz_echo', 'description': 'Echoes text',
              'schema': {'type': 'object'}, 'handler': _echo}]
    token = None
    try:
        with ui.feature('Plugins/workflows/Managers/mcp_server'):
            url, token = _await(ui, server.register(tools))
            assert url.startswith('http://127.0.0.1:') and token in url, url
            _rpc(ui, url, 'initialize')
            listed = _rpc(ui, url, 'tools/list', msg_id=2)['result']
            assert [t['name'] for t in listed['tools']] == ['zz_echo']
            result = _rpc(ui, url, 'tools/call', {
                'name': 'zz_echo', 'arguments': {'text': 'cli'}},
                msg_id=3)['result']
            assert result['content'][0]['text'] == 'echo cli', result
            other_url, other_token = _await(ui, server.register([]))
            listed = _rpc(ui, other_url, 'tools/list')['result']
            assert listed == {'tools': []}, (
                f"A session saw another session's tools: {listed}")
            server.unregister(other_token)
    finally:
        if token:
            server.unregister(token)
