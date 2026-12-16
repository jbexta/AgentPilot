"""Grok's plan usage, from ``grok usage``, and its token usage, from the
``usage.json`` of its sessions."""

import asyncio
import json
import time
from datetime import datetime
from pathlib import Path

from plugins.workflows.members.base import USAGE_DAYS


def read_tokens():
    """A row per turn and model of the sessions written in the last
    ``USAGE_DAYS`` days."""
    since = time.time() - USAGE_DAYS * 86400
    rows = []
    for path in (Path.home() / '.grok' / 'sessions').glob('*/*/usage.json'):
        if path.stat().st_mtime < since:
            continue
        try:
            usage = json.loads(path.read_text())
        except ValueError:  # being written
            continue
        for turn in usage.get('turns', []):
            ended = datetime.fromisoformat(turn['endedAt']).timestamp()
            for model, counts in turn.get('modelUsage', {}).items():
                rows.append((ended, model, usage['sessionId'], counts.get('totalTokens', 0)))
    return rows


async def get_usage(agent):
    """What ``grok usage`` prints, as Grok only reports the plan's usage
    from the shell on its daemon route."""
    if message := agent.not_installed_message():
        return {'error': message}
    proc = await asyncio.create_subprocess_exec(
        agent.command[0], 'usage', stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await proc.communicate()
    if proc.returncode:
        return {'error': err.decode().strip().removeprefix('Error: ')}
    return {'note': out.decode().strip()}
