import asyncio
import json
import os
import re
from datetime import datetime, timezone
from itertools import islice

from plugins.tasks.schedule import normalize, rule_for, task_zone

from plugins.projects.utils import worktrees
from plugins.workflows.utils.workflows import get_entity_workflow_config
from utils import sql
from utils.helpers import BaseManager, llm_tool, set_module_type

STATUSES = ('IDLE', 'RUNNING', 'REVIEW', 'DONE', 'FAILED', 'RECURRING', 'SCHEDULED')
AGENT_STATUSES = ('IDLE', 'DONE', 'FAILED')
ACTIVE_STATUSES = ('RUNNING', 'REVIEW')


def is_repeating(rrule_str, zone_name=None):
    """Whether the rrule has more than one occurrence."""
    if not rrule_str:
        return False
    try:
        rule = rule_for(rrule_str, zone_name)
        return len(list(islice(rule, 2))) > 1
    except (ValueError, TypeError):
        return False


@set_module_type(module_type='Managers')
class TaskManager(BaseManager):
    """Tasks: something to do, described by a text (config key `task`, as
    `description` is the workflow's own) and run by the task's workflow,
    optionally on a schedule. Each run is a context with kind
    `TASK:<id>`; the status of non-recurring tasks follows their runs."""

    def __init__(self, system):
        super().__init__(
            system,
            table_name='tasks',
            folder_key='tasks_scheduled',
            load_columns=['uuid', 'config'],
            default_fields={
                'kind': 'SCHEDULED',
                'status': 'IDLE',
                'config': {},
            },
            config_is_workflow=True,
            name_in_config=False,  # the task name is its chat title, not the workflow name
        )
        self._active_runs = {}  # context_id: task_id
        self._callers = {}  # task_id: context_id of the chat that ran it
        self._queued = {}  # context_id: messages waiting for its run to end
        self._pending_done = set()  # root tasks marked DONE, waiting on their chat and sub-tasks
        self._watching_runs = False
        self.sync_recurring_statuses()

    def load(self):
        """On the first load, once every manager exists, follow the runs."""
        super().load()
        if not self._watching_runs:
            self._watching_runs = True
            self.idle_interrupted()
            self.system.runs.signals.changed.connect(self.on_runs_changed)

    def sync_recurring_statuses(self):
        """Give tasks with a repeating schedule the `RECURRING` status."""
        rows = sql.get_results("SELECT id, status, COALESCE(json_extract(config, '$.rrule'), ''), json_extract(config, '$.schedule_zone') FROM tasks")
        for task_id, status, rrule, zone_name in rows:
            repeating = is_repeating(rrule, zone_name)
            if repeating != (status == 'RECURRING'):
                sql.execute("UPDATE tasks SET status = ? WHERE id = ?", ('RECURRING' if repeating else 'IDLE', task_id))

    def idle_interrupted(self):
        """Idle tasks whose run was cut short by the app closing, leaving
        those still running when the manager is rebuilt."""
        task_ids = sql.get_results(
            "SELECT id FROM tasks WHERE status IN ('RUNNING', 'REVIEW')",
            return_type='list',
        )
        running = {self.task_id_for_context(context_id) for context_id in self.system.runs.runs}
        for task_id in task_ids:
            if task_id not in running:
                self.set_item_status(task_id, 'IDLE')

    def take_over(self, old):
        """Replace the instance rebuilt from, keeping its runtime state. The
        old instance may predate some of it."""
        for attr in ('_active_runs', '_callers', '_queued', '_pending_done'):
            if hasattr(old, attr):
                setattr(self, attr, getattr(old, attr))
        self.system.runs.signals.changed.disconnect(old.on_runs_changed)

    def add(self, name, task='', **kwargs):
        """Tasks added without a workflow are linked to the default task
        entity, so they run its current version."""
        if not kwargs.get('config'):
            entity_val = self.system.config.get('system.default_task_entity', '')
            kwargs['config'] = get_entity_workflow_config(entity_val)
        if task:
            kwargs['config'] = {**kwargs['config'], 'task': task}
        return super().add(name, **kwargs)

    def scope_filter(self):
        """Every kind of task, including project tasks."""
        return '', ()

    def delete(self, key, where_field='id'):
        """Delete a task with all its sub-tasks and their chats, stopping
        any of their runs."""
        task_ids = sql.get_results("""
            WITH RECURSIVE sub(id) AS (
                SELECT ?
                UNION ALL
                SELECT t.id FROM tasks t JOIN sub ON t.parent_id = sub.id
            )
            SELECT id FROM sub""", (key,), return_type='list')
        kinds = tuple(f'TASK:{task_id}' for task_id in task_ids)
        context_ids = sql.get_results(f"""
            WITH RECURSIVE tree(id) AS (
                SELECT id FROM contexts WHERE kind IN ({','.join('?' * len(kinds))})
                UNION ALL
                SELECT c.id FROM contexts c JOIN tree ON c.parent_id = tree.id
            )
            SELECT id FROM tree""", kinds, return_type='list')
        for context_id in context_ids:
            self.system.runs.stop(context_id)
        worktrees.discard_chats(context_ids)
        for task_id in task_ids:
            self._callers.pop(task_id, None)
        for table, column, ids in (('contexts_messages', 'context_id', context_ids), ('contexts', 'id', context_ids), ('tasks', 'id', task_ids)):
            if ids:
                sql.execute(f"DELETE FROM {table} WHERE {column} IN ({','.join('?' * len(ids))})", tuple(ids))
        self.load()
        self.reload_daemon()
        self.signals.changed.emit()

    def reload_daemon(self):
        daemon = self.system.daemons.running_daemons.get('tasks')
        if daemon:
            asyncio.ensure_future(daemon.load())

    def get_status(self, task_id):
        return sql.get_scalar("SELECT status FROM tasks WHERE id = ?", (task_id,))

    def append_note(self, task_id, text):
        """Add a timestamped line to the task's description."""
        config = sql.get_scalar("SELECT config FROM tasks WHERE id = ?", (task_id,), load_json=True) or {}
        stamp = datetime.now().strftime('%Y-%m-%d %H:%M')
        description = config.get('task', '').rstrip()
        config['task'] = f'{description}\n\n[{stamp}] {text}'.lstrip()
        sql.execute("UPDATE tasks SET config = ? WHERE id = ?", (json.dumps(config), task_id))

    def set_item_status(self, task_id, status, note=''):
        if status not in STATUSES:
            raise ValueError(f"Status must be one of {', '.join(STATUSES)}")
        sql.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, task_id))
        if note:
            self.append_note(task_id, f'{status}: {note}')
        self.signals.changed.emit()

    def set_schedule(self, task_id, rrule_str, time_expression, duration=None, zone=None):
        """Save a task's schedule; a repeating one makes it `RECURRING`,
        a one-off one `SCHEDULED` and no schedule `IDLE`."""
        config = sql.get_scalar("SELECT config FROM tasks WHERE id = ?", (task_id,), load_json=True)
        if rrule_str:
            if zone is None:
                zone = task_zone('UTC' if re.search(r'DTSTART:\d{8}T\d{6}Z', rrule_str) else None)
            rrule_str = normalize(rrule_str, zone)
            config['schedule_zone'] = getattr(zone, 'key', 'Local')
        else:
            config.pop('schedule_zone', None)
        config.update(rrule=rrule_str, time_expression=time_expression)
        if duration is not None:
            config['duration'] = duration
        if is_repeating(rrule_str, config.get('schedule_zone')):
            status = 'RECURRING'
        else:
            status = 'SCHEDULED' if rrule_str else 'IDLE'
        sql.execute("UPDATE tasks SET config = ?, status = ? WHERE id = ?", (json.dumps(config), status, task_id))
        self.load()
        self.reload_daemon()
        self.signals.changed.emit()

    async def apply_time_expression(self, task_id, time_expression):
        """Convert a human time expression to an rrule and save it as the
        task's schedule.

        Uses the ``expression_to_time`` and ``time_to_expression`` blocks to
        translate the free-form expression.

        Parameters
        ----------
        task_id : int
        time_expression : str

        Returns
        -------
        tuple[str, str]
            (rrule_str, clean_time_expression)
        """
        zone = task_zone()
        te = (time_expression or '').strip()
        if te == '':
            rrule_str, clean_te = '', ''
        else:
            blocks = self.system.blocks
            raw = await blocks.compute_block_async(
                'expression_to_time',
                {'expression': te, 'now': datetime.now(zone).strftime('%Y-%m-%d %H:%M:%S %A')},
            )
            match = re.search(r'<answer>(.*?)</answer>', raw, re.DOTALL)
            rrule_str = (match.group(1) if match else raw).strip()

            raw = await blocks.compute_block_async(
                'time_to_expression', {'time': rrule_str}
            )
            match = re.search(r'<answer>(.*?)</answer>', raw, re.DOTALL)
            clean_te = (match.group(1) if match else raw).strip()

            inline_start = re.search(r'DTSTART=([^;\s]+);?', rrule_str)
            if inline_start:
                rule = rrule_str.replace(inline_start.group(0), '')
                rrule_str = f"DTSTART:{inline_start.group(1)}\n{rule.strip(';')}"
            elif 'DTSTART' not in rrule_str:
                now = datetime.now(timezone.utc)
                rrule_str = (
                    f"DTSTART:{now.strftime('%Y%m%dT%H%M%SZ')}\n{rrule_str}"
                )

        rrule_str = normalize(rrule_str, zone)
        self.set_schedule(task_id, rrule_str, clean_te, zone=zone)
        return rrule_str, clean_te

    def get_item_dict(self, task_id):
        row = sql.get_results(
            "SELECT id, name, status, config, parent_id FROM tasks WHERE id = ?",
            (task_id,),
        )
        if not row:
            raise ValueError(f'No task with id {task_id}')
        item_id, name, status, config, parent_id = row[0]
        config = json.loads(config)
        sub_tasks = sql.get_results(
            "SELECT id, name, status FROM tasks WHERE parent_id = ? ORDER BY id",
            (task_id,),
        )
        return {
            'id': item_id,
            'name': name,
            'status': status,
            'description': config.get('task', ''),
            'when': config.get('time_expression', ''),
            'parent_id': parent_id,
            'sub_tasks': [dict(zip(('id', 'name', 'status'), sub)) for sub in sub_tasks],
        }

    @llm_tool(
        name='list',
        description='List tasks as JSON',
        params={
            'search': 'Only tasks whose name contains this text',
            'status': 'Only tasks with this status',
        },
    )
    def list_items(self, search: str = '', status: str = ''):
        where, params = '1 = 1', ()
        if search:
            where += ' AND name LIKE ?'
            params += (f'%{search}%',)
        if status:
            where += ' AND status = ?'
            params += (status,)
        rows = sql.get_results(f"""
            SELECT id, name, status,
                COALESCE(json_extract(config, '$.time_expression'), ''),
                parent_id
            FROM tasks
            WHERE {where}
            ORDER BY id""", params)
        keys = ('id', 'name', 'status', 'when', 'parent_id')
        return json.dumps([dict(zip(keys, row)) for row in rows])

    @llm_tool(
        name='get',
        description='Get a task with its description and sub-tasks as JSON',
        params={'id': 'Id of the task'},
    )
    def get_item(self, id: int):
        return json.dumps(self.get_item_dict(id))

    @llm_tool(
        name='add',
        description='Add a task, or a sub-task under parent_id. Returns its id',
        params={
            'name': 'Name of the task',
            'description': 'The task text: what to do, in enough detail to work on it',
            'time_expression': 'When it runs, e.g. "every weekday at 9am" '
                               'or "tomorrow at 3pm". Empty for no schedule',
            'parent_id': 'Id of the task to add it under, as a sub-task',
            'config': 'JSON object of the task\'s workflow config, '
                      'defaults to the default task entity\'s workflow',
        },
    )
    async def add_item(self, name: str, description: str, time_expression: str = '', parent_id: int = None, config: str = ''):
        if not description.strip():
            raise ValueError('description is required, write what the task is')
        kwargs = {'config': self.parse_config_arg(config)}
        if parent_id is not None:
            self.get_item_dict(parent_id)
            folder_id, kind = sql.get_results("SELECT folder_id, kind FROM tasks WHERE id = ?", (parent_id,))[0]
            kwargs.update(folder_id=folder_id, kind=kind)
        task_id = self.add(name, parent_id=parent_id, **kwargs)
        if task_id is None:
            raise ValueError(f'Could not add {name!r}')
        await self.update_item(task_id, description=description, time_expression=time_expression or None)
        return json.dumps({'id': task_id})

    @llm_tool(
        name='update',
        description='Update a task\'s name, description or schedule',
        params={
            'id': 'Id of the task',
            'name': 'New name',
            'description': 'New description',
            'time_expression': 'New schedule, an empty string removes it',
        },
    )
    async def update_item(self, id: int, name: str = None, description: str = None, time_expression: str = None):
        self.get_item_dict(id)
        if name:
            sql.execute("UPDATE tasks SET name = ? WHERE id = ?", (name, id))
        if description is not None:
            sql.execute(
                "UPDATE tasks SET config = json_set(config, '$.task', ?) WHERE id = ?",
                (description, id),
            )
        if time_expression is not None:
            await self.apply_time_expression(id, time_expression)
        self.load()
        self.signals.changed.emit()

    @llm_tool(
        name='set_status',
        description='Set the status of a task: IDLE, DONE or FAILED',
        params={
            'status': 'IDLE, DONE or FAILED',
            'id': 'Id of the task, defaults to the task this chat is working on',
            'note': 'Why, e.g. a summary of the work done or the reason it failed',
        },
    )
    def set_status(self, status: str, id: int = None, note: str = '', caller_context_id: int = None):
        if id is None:
            id = self.task_id_for_context(caller_context_id)
            if id is None:
                raise ValueError("This chat isn't working on a task, pass its id")
        if status not in AGENT_STATUSES:
            raise ValueError(f"status must be one of {', '.join(AGENT_STATUSES)}")
        item = self.get_item_dict(id)
        if item['status'] == 'RECURRING':
            raise ValueError('Recurring tasks have no status to set, report the outcome in your reply')
        self._pending_done.discard(id)
        if status == 'DONE' and item['parent_id'] is None:
            self._pending_done.add(id)
            if note:
                self.append_note(id, f'DONE: {note}')
            self.update_root_status(id)
            self.signals.changed.emit()
            return
        self.set_item_status(id, status, note)

    def root_id(self, task_id):
        """The top task above task_id, or task_id itself."""
        return sql.get_scalar("""
            WITH RECURSIVE up(id, parent_id) AS (
                SELECT id, parent_id FROM tasks WHERE id = ?
                UNION ALL
                SELECT t.id, t.parent_id FROM tasks t JOIN up ON t.id = up.parent_id
            )
            SELECT id FROM up WHERE parent_id IS NULL""", (task_id,))

    def update_root_status(self, task_id):
        """A root task is RUNNING while its chat or any sub-task is, and
        DONE once it's marked DONE and its chat and every sub-task are."""
        status = self.get_status(task_id)
        if status in (None, 'RECURRING'):
            return
        sub_statuses = sql.get_results("""
            WITH RECURSIVE sub(id) AS (
                SELECT id FROM tasks WHERE parent_id = ?
                UNION ALL
                SELECT t.id FROM tasks t JOIN sub ON t.parent_id = sub.id
            )
            SELECT status FROM tasks WHERE id IN (SELECT id FROM sub)""", (task_id,), return_type='list')
        context_id = self.context_id(task_id)
        chat_running = context_id is not None and self.system.runs.is_running(context_id)
        if chat_running or any(s in ACTIVE_STATUSES for s in sub_statuses):
            if status not in ACTIVE_STATUSES:
                self.set_item_status(task_id, 'RUNNING')
        elif task_id in self._pending_done and all(s == 'DONE' for s in sub_statuses):
            self._pending_done.discard(task_id)
            self.set_item_status(task_id, 'DONE')
        elif status in ACTIVE_STATUSES:
            self.set_item_status(task_id, 'IDLE')  # stopped without finishing

    @llm_tool(
        name='run',
        description='Start a task in its own chat, without waiting for it to '
                    'finish. You are messaged as each task you started '
                    "finishes, so don't check on it with tasks_get: carry on "
                    'with other work or end your turn',
        params={'id': 'Id of the task'},
    )
    def run_item(self, id: int, caller_context_id: int = None):
        self.get_item_dict(id)
        context_id = self.context_id(id)
        if context_id is not None and self.system.runs.is_running(context_id):
            raise ValueError(f'Task #{id} is already running')
        if caller_context_id is not None:
            self._callers[id] = caller_context_id
        asyncio.ensure_future(self.run_scheduled(id))
        return f'Started task #{id} in its own chat'

    def notify_caller_soon(self, context_id):
        """`notify_caller` without waiting for it, for a Stop hook block."""
        asyncio.ensure_future(self.notify_caller(context_id))

    async def notify_caller(self, context_id):
        """Message the chat that started this task with `tasks_run` when
        it stops, finished or not, for a task agent's Stop hook."""
        task_id = self.task_id_for_context(context_id)
        caller = self._callers.get(task_id)
        if caller is None:
            return
        item = self.get_item_dict(task_id)
        status = 'DONE' if task_id in self._pending_done else item['status']
        if status in ('DONE', 'FAILED', 'RECURRING'):
            del self._callers[task_id]
            message = f"Task #{task_id} {item['name']} has finished ({status}), see its notes with tasks_get."
        else:
            reply = sql.get_scalar(
                "SELECT msg FROM contexts_messages WHERE context_id = ? AND role = 'assistant' ORDER BY id DESC LIMIT 1",
                (context_id,),
            )
            message = (f"Task #{task_id} {item['name']} stopped without finishing, "
                       f"run it again with tasks_run if needed. Its last reply:\n{reply or '(none)'}\n")
        still_running = [f'#{t}' for t, c in self._callers.items() if c == caller and t != task_id]
        if still_running:
            message += f" Still running: {', '.join(still_running)}."
        if await self.system.runs.queue_message(caller, message):
            return
        self._queued.setdefault(caller, []).append(message)
        await self.send_queued(caller)

    async def send_queued(self, context_id):
        """Send a chat its queued messages and run it, unless it's running."""
        if self.system.runs.is_running(context_id) or context_id not in self._queued:
            return
        from plugins.workflows.members.workflow import Workflow
        message = '\n\n'.join(self._queued.pop(context_id))
        kind = sql.get_scalar("SELECT kind FROM contexts WHERE id = ?", (context_id,))
        workflow = Workflow(main=self.system._main_gui, context_id=context_id, kind=kind)
        workflow.save_message('user', message, member_id=self.first_user_member_id(workflow))
        await self.system.runs.start(workflow)

    def context_id(self, task_id):
        """The task's latest chat, or None."""
        return sql.get_scalar(
            "SELECT id FROM contexts WHERE kind = ? AND parent_id IS NULL ORDER BY id DESC LIMIT 1",
            (f'TASK:{task_id}',),
        )

    def prepare_context(self, task_id, new=False):
        """Point the task's latest chat at the task's current workflow, or
        create a chat when `new` or when it has none. Returns
        (context_id, continuing)."""
        config, name = sql.get_results("SELECT config, name FROM tasks WHERE id = ?", (task_id,), return_type='tuple')
        context_id = None if new else self.context_id(task_id)
        if context_id is not None:
            sql.execute("UPDATE contexts SET config = ?, name = ? WHERE id = ?", (config, name, context_id))
            return context_id, True
        context_id = sql.execute(
            "INSERT INTO contexts (kind, config, name) VALUES (?, ?, ?)",
            (f'TASK:{task_id}', config, name),
        )
        return context_id, False

    async def ensure_worktree(self, task_id, context_id):
        """Give the chat its own worktree when the task's `New Worktree` is
        on and it has none, or its folder is gone."""
        config = sql.get_scalar("SELECT config FROM tasks WHERE id = ?", (task_id,), load_json=True)
        if not config.get('new_worktree'):
            return
        worktree = worktrees.get(context_id)
        if worktree and os.path.isdir(worktree['path']):
            return
        cwd = self.system.projects.get_context_cwd(context_id)
        if not cwd:
            raise RuntimeError('New Worktree needs the task to be in a project')
        await worktrees.create(
            context_id, cwd, f'task-{task_id}-{context_id}',
            base=config.get('worktree_base', worktrees.BASES[0]),
        )

    async def remove_clean_worktree(self, context_id):
        """Remove the worktree a run left unchanged, as Claude Code does on
        exit, unless the chat is running again or was deleted."""
        worktree = worktrees.get(context_id)
        if worktree and not await worktrees.has_work(worktree) and not self.system.runs.is_running(context_id):
            await worktrees.remove_from_chat(context_id)

    @staticmethod
    def first_user_member_id(workflow):
        """The id of the workflow's first member if it's a user member, the
        member whose message is the task. Otherwise None."""
        first = next(iter(workflow.members.values()), None)
        if first is not None and first.config.get('_TYPE', 'agent') == 'user':
            return first.member_id
        return None

    async def run_message(self, task_id, continuing=False):
        """The user message starting a run: the task's id, the task text
        rendered with the `Task template` setting, and its open sub-tasks.
        Just the task text when the task's `Use template` is off."""
        item = self.get_item_dict(task_id)
        use_template = sql.get_scalar(
            "SELECT json_extract(config, '$.use_template') FROM tasks WHERE id = ?",
            (task_id,),
        )
        if not use_template:
            return item['description']
        lines = [
            'Continue working on this task.' if continuing else 'Work on this task.',
            '',
            f"Task #{item['id']}: {item['name']}",
        ]
        template = self.system.config.get('system.task_template', '')
        task_text = await self.system.blocks.format_string(
            template,
            additional_blocks={'task': item['description'], 'task_id': str(item['id'])},
        )
        if task_text.strip():
            lines += ['', task_text]
        open_sub_tasks = [sub for sub in item['sub_tasks'] if sub['status'] != 'DONE']
        if open_sub_tasks:
            lines += ['', 'Open sub-tasks:']
            lines += [f"- #{sub['id']} {sub['name']} ({sub['status']})" for sub in open_sub_tasks]
        return '\n'.join(lines)

    async def run_scheduled(self, task_id):
        """Run a task on its schedule: a recurring task in a new chat, a
        one-off task continuing its latest chat. A workflow starting with a
        user member gets the task as that member's message."""
        from plugins.workflows.members.workflow import Workflow
        recurring = self.get_status(task_id) == 'RECURRING'
        context_id, continuing = self.prepare_context(task_id, new=recurring)
        try:
            await self.ensure_worktree(task_id, context_id)
        except (RuntimeError, OSError) as e:
            self.set_item_status(task_id, 'FAILED', f'Could not create its worktree: {e}')
            return ''
        workflow = Workflow(main=self.system._main_gui, context_id=context_id, kind=f'TASK:{task_id}')
        user_member_id = self.first_user_member_id(workflow)
        if user_member_id is not None:
            workflow.save_message('user', await self.run_message(task_id, continuing), member_id=user_member_id)
        await self.system.runs.start(workflow, notify=not recurring)
        messages = workflow.message_history.messages
        return messages[-1].content if messages else ''

    def task_id_for_context(self, context_id):
        kind = sql.get_scalar("SELECT kind FROM contexts WHERE id = ?", (context_id,)) or ''
        prefix, _, task_id = kind.partition(':')
        return int(task_id) if prefix == 'TASK' and task_id.isdigit() else None

    def on_runs_changed(self):
        """Keep non-recurring task statuses in step with their runs, however
        the run was started (Run, the schedule or a reply in the chat)."""
        runs = self.system.runs
        running = {}
        for context_id in runs.runs:
            task_id = self._active_runs.get(context_id) or self.task_id_for_context(context_id)
            if task_id is not None:
                running[context_id] = task_id

        for context_id, task_id in running.items():
            status = self.get_status(task_id)
            if status in (None, 'RECURRING'):
                continue
            if context_id not in self._active_runs and self.root_id(task_id) != task_id:
                runs.runs[context_id].notify = False  # only root tasks notify
            if context_id not in self._active_runs and status not in ACTIVE_STATUSES:
                self.set_item_status(task_id, 'RUNNING')
                status = 'RUNNING'
            awaiting = runs.is_awaiting_confirm(context_id)
            if awaiting and status == 'RUNNING':
                self.set_item_status(task_id, 'REVIEW')
            elif not awaiting and status == 'REVIEW':
                self.set_item_status(task_id, 'RUNNING')

        for context_id in self._active_runs.keys() - running.keys():
            if worktrees.get(context_id):
                asyncio.ensure_future(self.remove_clean_worktree(context_id))

        for context_id, task_id in self._active_runs.items():
            if context_id in running or self.get_status(task_id) in (None, 'RECURRING'):
                continue
            error = runs.errors.get(context_id)
            if error:
                self._pending_done.discard(task_id)
                self.set_item_status(task_id, 'FAILED', error)
            elif self.get_status(task_id) in ACTIVE_STATUSES and self.root_id(task_id) != task_id:
                self.set_item_status(task_id, 'IDLE')  # the agent didn't finish it

        for root_id in {self.root_id(task_id) for task_id in [*running.values(), *self._active_runs.values()]}:
            self.update_root_status(root_id)
        self._active_runs = running

        for context_id in list(self._queued):
            asyncio.ensure_future(self.send_queued(context_id))
