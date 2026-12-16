import asyncio
import json
import logging
import re
from typing import Dict
from datetime import datetime, timezone, timedelta

from PySide6.QtWidgets import QMessageBox
from plugins.tasks.schedule import rule_for, occurrences, task_zone

from utils import sql
from utils.helpers import display_message

logger = logging.getLogger(__name__)


class TasksDaemon:
    def __init__(self, system):
        self.system = system
        self.task_names = {}
        self.task_configs = {}
        # One long-running loop per task uuid. The loop owns its own
        # scheduling — each iteration sleeps until the next occurrence,
        # fires, then repeats. This avoids the cancel-and-reschedule race
        # that double-fired when an external load() interleaved with
        # on_task_finished.
        self._task_loops: Dict[str, asyncio.Task] = {}
        self._loop_zones = {}
        self._loop_rrules: Dict[str, str] = {}
        self._running = False

    async def start(self):
        """Start the daemon - load tasks and schedule them"""
        self._running = True
        await self.load()
        while self._running:
            await asyncio.sleep(1)

    def stop(self):
        """Stop the daemon and cancel all running task loops"""
        self._running = False
        for task in self._task_loops.values():
            if not task.done():
                task.cancel()
        self._task_loops.clear()
        self._loop_rrules.clear()
        self._loop_zones.clear()

    async def load(self):
        sql.define_table('tasks')
        self.task_names = sql.get_results("""
            SELECT
                uuid,
                name
            FROM tasks
            WHERE kind = 'SCHEDULED' OR kind LIKE 'PROJECT:%'""", return_type='dict')

        self.task_configs = sql.get_results("""
            SELECT
                uuid,
                config
            FROM tasks
            WHERE kind = 'SCHEDULED' OR kind LIKE 'PROJECT:%'""", return_type='dict')
        self.task_configs = {k: json.loads(v) for k, v in self.task_configs.items()}

        self._reconcile_loops()

    def _reconcile_loops(self):
        """Start/stop/restart per-task loops to match current configs.

        Only tasks whose rrule changed get cancelled and restarted; unchanged
        tasks keep their running loop untouched, which prevents load() from
        perturbing a task that's about to fire.
        """
        active_rrules = {}
        for task_id, config in self.task_configs.items():
            rrule_str = config.get('rrule') or ''
            if not rrule_str:
                continue
            match = re.search(r'<answer>(.*?)</answer>', rrule_str, re.DOTALL)
            if match:
                rrule_str = match.group(1).strip()
            active_rrules[task_id] = rrule_str

        zones = {key: config.get("schedule_zone") for key, config in self.task_configs.items()}
        # Stop loops for removed tasks or tasks whose rrule changed
        for task_id in list(self._task_loops.keys()):
            loop_task = self._task_loops[task_id]
            if task_id not in active_rrules:
                if not loop_task.done():
                    loop_task.cancel()
                del self._task_loops[task_id]
                self._loop_rrules.pop(task_id, None)
                continue
            if (self._loop_rrules.get(task_id) != active_rrules[task_id]
                    or self._loop_zones.get(task_id) != zones.get(task_id)):
                if not loop_task.done():
                    loop_task.cancel()
                del self._task_loops[task_id]
                self._loop_rrules.pop(task_id, None)

        self._loop_zones = zones
        # Start loops for new or restarted tasks
        for task_id, rrule_str in active_rrules.items():
            if task_id in self._task_loops and not self._task_loops[task_id].done():
                continue
            self._task_loops[task_id] = asyncio.create_task(
                self._task_loop(task_id, rrule_str)
            )
            self._loop_rrules[task_id] = rrule_str

        logger.info('Active task loops: %s', list(self._task_loops))

    async def _task_loop(self, task_uuid, rrule_str):
        """Run a single task on its rrule schedule until cancelled."""
        try:
            rule = rule_for(rrule_str, self._loop_zones.get(task_uuid), datetime.now(timezone.utc))
        except Exception as e:
            logger.error("Error parsing rrule for task %s: %s", task_uuid, e)
            return

        stream = rule.xafter(datetime.now(timezone.utc))
        previous = None
        while self._running:
            try:
                occurrence = await asyncio.to_thread(next, stream, None)
            except (ValueError, TypeError, OverflowError) as exc:
                logger.error('Invalid task schedule %s (%s)', task_uuid, type(exc).__name__)
                return
            if occurrence is None or not self._running:
                return
            next_occurrence = occurrence.astimezone(timezone.utc)
            # A spring-forward gap can map two wall times to the same instant.
            if previous is not None and next_occurrence <= previous:
                continue
            previous = next_occurrence
            if next_occurrence < datetime.now(timezone.utc) - timedelta(seconds=1):
                continue
            try:
                # asyncio.sleep can wake up slightly before the target time
                # (observed ~40ms early). If we don't re-check, the next
                # xafter() call will return the SAME occurrence (because
                # now < next_occurrence still) and fire it again.
                while self._running:
                    remaining = (next_occurrence
                                 - datetime.now(timezone.utc)).total_seconds()
                    if remaining <= 0:
                        break
                    await asyncio.sleep(remaining)
            except asyncio.CancelledError:
                return
            if not self._running:
                return
            try:
                await self.run_task_async(task_uuid)
                logger.info('Task %s completed', task_uuid)
            except asyncio.CancelledError:
                return
            except Exception as e:
                logger.error('Task %s failed (%s)', task_uuid, type(e).__name__)
                await self.on_task_error(str(e))

    async def on_task_error(self, error):
        display_message(
            message=f'Task error: {error}',
            icon=QMessageBox.Warning,
        )

    async def run_task_async(self, task_uuid):
        task_id = sql.get_scalar("SELECT id FROM tasks WHERE uuid = ?", (task_uuid,))
        return await self.system.tasks.run_scheduled(task_id)


    def list_tasks_per_day(self, begin=None, end=None, zone=None, *, times=None, cancelled=None):
        zone = zone or task_zone()
        begin = begin or datetime.now(zone).replace(hour=0, minute=0, second=0, microsecond=0)
        end = end or begin + timedelta(days=42)
        date_occurrences = {}
        for task_id, config in list(self.task_configs.items()):
            if cancelled is not None and cancelled.is_set():
                break
            text = config.get('rrule', '')
            if not text:
                continue
            match = re.search(r'<answer>(.*?)</answer>', text, re.DOTALL)
            if match:
                text = match[1].strip()
            try:
                for local in occurrences(text, config.get('schedule_zone'), begin, end, zone):
                    if cancelled is not None and cancelled.is_set():
                        break
                    date_occurrences.setdefault(local.date(), set()).add(task_id)
                    if times is not None:
                        times[local.date(), task_id] = local
            except (ValueError, TypeError, OverflowError) as exc:
                logger.error("Invalid schedule for task %s: %s", task_id, exc)
        return dict(sorted(date_occurrences.items()))
