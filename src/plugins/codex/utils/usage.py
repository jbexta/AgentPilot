"""Codex's plan limits, from the app-server, and its token usage, from its
thread database."""

import sqlite3
import time
from contextlib import closing
from pathlib import Path

from plugins.workflows.members.base import USAGE_DAYS
from plugins.workflows.utils.jsonrpc import JsonRpcClient, JsonRpcError


def read_tokens():
    """A row per thread updated in the last ``USAGE_DAYS`` days, on the day
    it was last updated."""
    paths = sorted((Path.home() / '.codex').glob('state_*.sqlite'),
                   key=lambda p: int(p.stem.rpartition('_')[2]))
    if not paths:
        return []
    with closing(sqlite3.connect(f'file:{paths[-1]}?mode=ro', uri=True)) as conn:
        return conn.execute(
            "SELECT updated_at, COALESCE(model, 'Unknown'), id, tokens_used FROM threads "
            "WHERE updated_at >= ? AND tokens_used > 0",
            (time.time() - USAGE_DAYS * 86400,)).fetchall()


async def _no_answer(method, params):
    return None


async def get_usage(agent):
    """The usage of *agent*, the ``Codex`` member class."""
    if message := agent.not_installed_message():
        return {'error': message}
    try:
        async with JsonRpcClient(agent.command, str(Path.home()), None, lambda *_: None,
                                 _no_answer, jsonrpc_header=False) as client:
            await client.request('initialize', {
                'clientInfo': {'name': 'agentpilot', 'title': 'AgentPilot', 'version': '0.6.0'}})
            await client.notify('initialized', {})
            account = (await client.request('account/read', {}))['account']
            if not account or account['type'] != 'chatgpt':
                return {'error': 'Not logged in with ChatGPT. Run `codex login` to see the plan limits.'}
            limits = await client.request('account/rateLimits/read', {})
    except (JsonRpcError, ConnectionError) as e:
        return {'error': f"Couldn't get the plan limits: {e}"}
    usage = {'plan': account['planType'].capitalize(), 'limits': []}
    for snapshot in (limits.get('rateLimitsByLimitId') or {'': limits['rateLimits']}).values():
        for window in filter(None, (snapshot.get('primary'), snapshot.get('secondary'))):
            mins = window.get('windowDurationMins') or 0
            span = f'{mins // 1440}-day' if mins >= 1440 else f'{mins // 60}-hour'
            usage['limits'].append({
                'name': ' '.join(filter(None, (snapshot.get('limitName'), span))),
                'used': window['usedPercent'], 'resets_at': window.get('resetsAt')})
    return usage
