"""Claude Code's plan limits, from the endpoint behind its ``/usage``, and
its token usage, from its session logs."""

import asyncio
import json
import time
from datetime import datetime
from pathlib import Path

import aiohttp

from plugins.workflows.members.base import USAGE_DAYS

LIMIT_NAMES = {'five_hour': '5-hour', 'seven_day': '7-day',
               'seven_day_opus': '7-day Opus', 'seven_day_sonnet': '7-day Sonnet'}
TOKEN_FIELDS = ('input_tokens', 'output_tokens',
                'cache_creation_input_tokens', 'cache_read_input_tokens')


def _unix(iso):
    return datetime.fromisoformat(iso).timestamp() if iso else None


def read_tokens():
    """A row per response in the session logs written in the last
    ``USAGE_DAYS`` days. A streamed response repeats over several lines, so
    its last line counts."""
    since = time.time() - USAGE_DAYS * 86400
    rows = {}
    for path in (Path.home() / '.claude' / 'projects').rglob('*.jsonl'):
        if path.stat().st_mtime < since:
            continue
        with open(path, encoding='utf-8', errors='replace') as fh:
            for raw in fh:
                if '"usage"' not in raw or '"assistant"' not in raw:
                    continue
                try:
                    ln = json.loads(raw)
                except ValueError:  # a line still being written
                    continue
                msg = ln.get('message') or {}
                if ln.get('type') == 'assistant' and msg.get('usage') and msg.get('model') != '<synthetic>':
                    rows[msg.get('id') or ln.get('uuid')] = (
                        _unix(ln.get('timestamp')), msg['model'], ln.get('sessionId'),
                        sum(msg['usage'].get(f) or 0 for f in TOKEN_FIELDS))
    return list(rows.values())


async def get_usage():
    try:
        login = json.loads((Path.home() / '.claude' / '.credentials.json').read_text())['claudeAiOauth']
    except (OSError, ValueError, KeyError):
        return {'error': 'Not logged in to a Claude subscription. Run `claude` and log in to see the plan limits.'}
    plan = (login.get('subscriptionType') or '').capitalize()
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.get(
                'https://api.anthropic.com/api/oauth/usage',
                headers={'Authorization': f"Bearer {login['accessToken']}",
                         'anthropic-beta': 'oauth-2025-04-20'},
            ) as resp:
                resp.raise_for_status()
                data = await resp.json()
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        return {'plan': plan, 'error': f"Couldn't get the plan limits ({e or 'timed out'}). "
                                       "If the login expired, run `claude` to renew it."}
    return {'plan': plan, 'limits': [
        {'name': LIMIT_NAMES.get(key, key.replace('_', ' ').capitalize()),
         'used': window['utilization'], 'resets_at': _unix(window.get('resets_at'))}
        for key, window in data.items()
        if isinstance(window, dict) and window.get('utilization') is not None]}
