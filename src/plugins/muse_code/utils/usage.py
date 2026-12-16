"""Muse's plan limits, from ``muse usage --json``, and its token usage, from
the model calls in its session logs."""

import asyncio
import json
import time
from pathlib import Path

from plugins.workflows.members.base import USAGE_DAYS


def read_tokens():
    """A row per model call in the session logs written in the last
    ``USAGE_DAYS`` days."""
    since = time.time() - USAGE_DAYS * 86400
    rows = []
    for path in (Path.home() / '.local' / 'share' / 'muse' / 'sessions').glob('*/*/*/*/session.jsonl'):
        if path.stat().st_mtime < since:
            continue
        with open(path, encoding='utf-8', errors='replace') as fh:
            for raw in fh:
                if '"model_completed"' not in raw:
                    continue
                try:
                    record = json.loads(raw)
                except ValueError:  # a line still being written
                    continue
                event = record['payload']['event']
                if event.get('kind') == 'model_completed' and event.get('usage'):
                    rows.append((record['recorded_at'] / 1e6, event['model'], record['stream']['id'],
                                 event['usage']['input_tokens'] + event['usage']['output_tokens']))
    return rows


async def get_usage(agent):
    if message := agent.not_installed_message():
        return {'error': message}
    proc = await asyncio.create_subprocess_exec(
        agent.command[0], 'usage', '--json', stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await proc.communicate()
    allowance = json.loads(out).get('allowance') if proc.returncode == 0 else None
    if not allowance:
        return {'error': err.decode().strip() or 'Not logged in. Run `muse login` to see the plan limits.'}
    return {'plan': allowance.get('tier'), 'limits': [
        {'name': key.capitalize(), 'used': allowance[key]['usedPercent'],
         'resets_at': allowance[key]['resetsAtMs'] / 1000}
        for key in ('window', 'weekly') if allowance.get(key)]}
