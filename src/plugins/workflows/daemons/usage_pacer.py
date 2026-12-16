"""Sets each agent's speed, the agent-seconds per second a chat may use, so
the budget left under ``CAP`` of each plan limit lasts until it resets:
spread over the next ``BURST_HOURS``, then ``ACTIVE_SHARE`` of the rest.
The tightest limit wins."""

import asyncio
import time
from collections import defaultdict, deque

from plugins.workflows.members import UNLIMITED
from plugins.workflows.members.base import acp_agents

POLL_SECS = 300
RATE_SECS = 1800
CAP = 95
BURST_HOURS = 5
ACTIVE_SHARE = 1 / 3
MIN_SPEED = 0.05


class UsagePacerDaemon:
    def __init__(self, system):
        self.system = system
        self.speeds = {}  # agent name -> speed
        self._samples = defaultdict(deque)  # (agent, limit) -> (time, used, speed)
        self._running = False

    async def start(self):
        self._running = True
        while self._running:
            if self.system.config.get('system.auto_speed', True):
                agents = acp_agents()
                results = await asyncio.gather(*(cls.get_usage() for cls in agents.values()),
                                               return_exceptions=True)
                for name, usage in zip(agents, results):
                    if isinstance(usage, dict) and usage.get('limits'):
                        self.speeds[name] = self.speed(name, usage['limits'])
            else:
                self.speeds.clear()
            await asyncio.sleep(POLL_SECS)

    def stop(self):
        self._running = False

    def speed(self, agent, limits):
        now = time.time()
        speed = UNLIMITED
        for limit in limits:
            used, resets_at = limit['used'], limit['resets_at']
            if used >= CAP:
                return MIN_SPEED
            samples = self._samples[agent, limit['name']]
            if samples and used < samples[-1][1]:  # the limit reset
                samples.clear()
            samples.append((now, used, self.speeds.get(agent, UNLIMITED)))
            while now - samples[0][0] > RATE_SECS:
                samples.popleft()
            then, used_then, _ = samples[0]
            if used <= used_then or not resets_at:
                continue
            applied = sum(s[2] for s in list(samples)[1:]) / (len(samples) - 1)
            rate_per_speed = (used - used_then) / (now - then) * 3600 / applied
            hours_left = max(resets_at - now, 60) / 3600
            active_hours = max(min(hours_left, BURST_HOURS), hours_left * ACTIVE_SHARE)
            speed = min(speed, (CAP - used) / active_hours / rate_per_speed)
        return max(speed, MIN_SPEED)
