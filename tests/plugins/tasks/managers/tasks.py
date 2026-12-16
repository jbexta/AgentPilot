import asyncio
import json
import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from gui import system
from plugins.workflows.utils.workflows import (
    get_entity_workflow_config, merge_config_into_workflow_config,
)
from utils import sql

FEATURES = 'Plugins/tasks/Task manager'
DUMMY = 'Dummy test response.'


def _mgr():
    return system.manager.tasks


def _await(ui, coro, timeout=30):
    """Run ``coro`` on the app's event loop and return its result."""
    loop = ui.run_on_main(asyncio.get_event_loop)
    return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout)


@contextmanager
def _patched(obj, **attrs):
    """Set attributes of ``obj``, restoring (or removing) them after."""
    missing = object()
    saved = {name: vars(obj).get(name, missing) for name in attrs}
    for name, value in attrs.items():
        setattr(obj, name, value)
    try:
        yield obj
    finally:
        for name, value in saved.items():
            if value is missing:
                delattr(obj, name)
            else:
                setattr(obj, name, value)


def _blocks(answers):
    """Stand-ins for the time expression blocks: answers each block by
    name, recording the params it was given."""
    calls = []

    async def compute_block_async(name, params=None):
        calls.append((name, params))
        return answers[name]
    return calls, _patched(system.manager.blocks,
                           compute_block_async=compute_block_async)


def _agent_config():
    """A workflow of a user and an agent, so a run gets a mock reply."""
    return merge_config_into_workflow_config({'_TYPE': 'agent'})


def _add(ui, name, task='', **kwargs):
    return ui.run_on_main(lambda: _mgr().add(name, task=task, **kwargs))


def _delete_tasks(ui):
    """Delete every test task (named ZZ_...), with its sub-tasks and
    chats."""
    for task_id in sql.get_results(
            "SELECT id FROM tasks WHERE name GLOB 'ZZ_*' ORDER BY id",
            return_type='list'):
        if _status(task_id) is not None:
            ui.run_on_main(lambda i=task_id: _mgr().delete(i))


def _status(task_id):
    return sql.get_scalar("SELECT status FROM tasks WHERE id = ?", (task_id,))


def _config(task_id):
    return sql.get_scalar("SELECT config FROM tasks WHERE id = ?",
                          (task_id,), load_json=True)


def _chats(task_id):
    return sql.get_results(
        "SELECT id FROM contexts WHERE kind = ? AND parent_id IS NULL "
        "ORDER BY id", (f'TASK:{task_id}',), return_type='list')


def _messages(context_id):
    return sql.get_results(
        "SELECT role, msg FROM contexts_messages WHERE context_id = ? "
        "ORDER BY id", (context_id,))


def _add_message(context_id, role, msg):
    sql.execute(
        "INSERT INTO contexts_messages (context_id, member_id, role, msg) "
        "VALUES (?, '1', ?, ?)", (context_id, role, msg))


def _rrule(start, rule):
    return f"DTSTART:{start.strftime('%Y%m%dT%H%M%SZ')}\n{rule}"


def _far_hour():
    """An hour of the day at least 3 hours from now (UTC), so a daily
    schedule at it can't fire during a test."""
    hour = datetime.now(timezone.utc).hour
    return hour - 4 if hour >= 6 else hour + 4


def _daily(hour=None):
    start = datetime.now(timezone.utc).replace(
        hour=_far_hour() if hour is None else hour,
        minute=0, second=0, microsecond=0) - timedelta(days=1)
    return _rrule(start, 'RRULE:FREQ=DAILY')


def _fake_run(**kwargs):
    return SimpleNamespace(notify=True, pending_confirms={}, stream_tail={},
                           **kwargs)


def _with_runs(ui, runs_to_add=(), runs_to_remove=(), errors=None):
    """Add and remove fake runs and let the task manager follow them."""
    runs = system.manager.runs

    def apply():
        for context_id, run in runs_to_add:
            runs.runs[context_id] = run
        for context_id in runs_to_remove:
            runs.runs.pop(context_id, None)
        runs.errors.update(errors or {})
        _mgr().on_runs_changed()
    ui.run_on_main(apply)


def test_items(main, ui):
    mgr = _mgr()
    try:
        with ui.feature(f'{FEATURES}/add()'):
            task_id = _add(ui, 'ZZ_add', task='Water the plants')
            config = _config(task_id)
            assert config['task'] == 'Water the plants', config
            entity = system.manager.config.get(
                'system.default_task_entity', '')
            default = get_entity_workflow_config(entity)
            assert all(config.get(k) == v for k, v in default.items()
                       if k != 'name'), (
                "A task added without a workflow didn't get the default "
                "task entity's")
            assert _status(task_id) == 'IDLE'
            own = _add(ui, 'ZZ_add_own', task='Mine', config=_agent_config())
            assert len(_config(own)['members']) == 2, "Its workflow was lost"

        with ui.feature(f'{FEATURES}/append_note()'):
            blank = _add(ui, 'ZZ_note')
            mgr.append_note(blank, 'first')
            assert re.fullmatch(r'\[\d{4}-\d\d-\d\d \d\d:\d\d\] first',
                                _config(blank)['task']), _config(blank)
            mgr.append_note(task_id, 'second')
            assert re.fullmatch(
                r'Water the plants\n\n\[[\d\- :]+\] second',
                _config(task_id)['task']), _config(task_id)['task']

        with ui.feature(f'{FEATURES}/set_item_status()'):
            ui.run_on_main(lambda: mgr.set_item_status(task_id, 'DONE'))
            assert _status(task_id) == 'DONE'
            ui.run_on_main(
                lambda: mgr.set_item_status(task_id, 'FAILED', 'it broke'))
            assert _status(task_id) == 'FAILED'
            assert _config(task_id)['task'].endswith('] FAILED: it broke')
            try:
                ui.run_on_main(lambda: mgr.set_item_status(task_id, 'NOPE'))
            except ValueError as e:
                assert 'Status must be one of' in str(e)
            else:
                raise AssertionError("An unknown status was accepted")
            assert _status(task_id) == 'FAILED'

        with ui.feature(f'{FEATURES}/set_schedule()'):
            for rrule, status in (
                    (_daily(), 'RECURRING'),
                    (_rrule(datetime(2020, 1, 1), 'RRULE:FREQ=DAILY;COUNT=1'),
                     'SCHEDULED'),
                    ('', 'IDLE')):
                ui.run_on_main(lambda r=rrule: mgr.set_schedule(
                    task_id, r, 'when', duration=45))
                config = _config(task_id)
                assert (_status(task_id), config['rrule'],
                        config['time_expression'], config['duration']) == (
                    status, rrule, 'when', 45), (status, config)
    finally:
        _delete_tasks(ui)


def test_time_expressions(main, ui):
    mgr = _mgr()
    task_id = _add(ui, 'ZZ_when')
    try:
        with ui.feature(f'{FEATURES}/apply_time_expression()'):
            calls, patch = _blocks({
                'expression_to_time': '<answer> RRULE:FREQ=DAILY </answer>',
                'time_to_expression': 'x <answer>Every day</answer> y',
            })
            with patch:
                rrule, clean = _await(ui, mgr.apply_time_expression(
                    task_id, ' every day '))
                assert [name for name, _ in calls] == [
                    'expression_to_time', 'time_to_expression']
                assert calls[0][1]['expression'] == 'every day'
                assert calls[1][1] == {'time': 'RRULE:FREQ=DAILY'}
                assert re.fullmatch(r'DTSTART:\d{8}T\d{6}Z\nRRULE:FREQ=DAILY',
                                    rrule), rrule
                assert clean == 'Every day'
                config = _config(task_id)
                assert (config['rrule'], config['time_expression'],
                        _status(task_id)) == (rrule, clean, 'RECURRING')

            # an inline DTSTART moves to its own line, no tags is the answer
            _, patch = _blocks({
                'expression_to_time':
                    'DTSTART=20200101T090000Z;FREQ=DAILY;COUNT=1',
                'time_to_expression': 'Once',
            })
            with patch:
                rrule, clean = _await(ui, mgr.apply_time_expression(
                    task_id, 'on new year 2020 at 9'))
            assert (rrule, clean) == (
                'DTSTART:20200101T090000Z\nFREQ=DAILY;COUNT=1', 'Once')
            assert _status(task_id) == 'SCHEDULED'

            calls, patch = _blocks({})
            with patch:
                assert _await(ui, mgr.apply_time_expression(
                    task_id, '  ')) == ('', '')
            assert not calls, "An empty expression was converted"
            assert (_config(task_id)['rrule'], _status(task_id)) == (
                '', 'IDLE')
    finally:
        _delete_tasks(ui)


def test_startup_statuses(main, ui):
    mgr = _mgr()
    try:
        with ui.feature(f'{FEATURES}/sync_recurring_statuses()'):
            repeating = _add(ui, 'ZZ_repeating', config={'rrule': _daily()})
            once = _add(ui, 'ZZ_once', config={'rrule': 'not an rrule'})
            sql.execute("UPDATE tasks SET status = 'RECURRING' WHERE id = ?",
                        (once,))
            mgr.sync_recurring_statuses()
            assert (_status(repeating), _status(once)) == ('RECURRING', 'IDLE')

        with ui.feature(f'{FEATURES}/idle_interrupted()'):
            stale = _add(ui, 'ZZ_stale')
            live = _add(ui, 'ZZ_live')
            live_chat, _ = mgr.prepare_context(live)
            for task_id in (stale, live):
                sql.execute("UPDATE tasks SET status = 'REVIEW' WHERE id = ?",
                            (task_id,))
            runs = system.manager.runs.runs

            def interrupted():
                runs[live_chat] = _fake_run()
                try:
                    mgr.idle_interrupted()
                finally:
                    runs.pop(live_chat, None)
            ui.run_on_main(interrupted)
            assert (_status(stale), _status(live)) == ('IDLE', 'REVIEW')
    finally:
        _delete_tasks(ui)


def test_delete(main, ui):
    mgr = _mgr()
    try:
        with ui.feature(f'{FEATURES}/delete()'):
            root = _add(ui, 'ZZ_root')
            sub = _add(ui, 'ZZ_sub', parent_id=root)
            subsub = _add(ui, 'ZZ_subsub', parent_id=sub)
            other = _add(ui, 'ZZ_other')
            chats = []
            for task_id in (root, sub, subsub, other):
                chat, _ = mgr.prepare_context(task_id)
                branch = sql.execute(
                    "INSERT INTO contexts (parent_id, kind) VALUES (?, ?)",
                    (chat, f'TASK:{task_id}'))
                for context_id in (chat, branch):
                    _add_message(context_id, 'user', 'hi')
                chats.append((chat, branch))
            ui.run_on_main(lambda: mgr.delete(root))
            assert [_status(t) for t in (root, sub, subsub, other)] == [
                None, None, None, 'IDLE']
            gone = [c for pair in chats[:3] for c in pair]
            marks = ','.join('?' * len(gone))
            assert not sql.get_scalar(
                f"SELECT COUNT(*) FROM contexts WHERE id IN ({marks})",
                tuple(gone)), "Their chats weren't deleted"
            assert not sql.get_scalar(
                "SELECT COUNT(*) FROM contexts_messages "
                f"WHERE context_id IN ({marks})", tuple(gone))
            assert len(_messages(chats[3][0])) == 1, "Another task lost a chat"
    finally:
        _delete_tasks(ui)


def test_chat_helpers(main, ui):
    mgr = _mgr()
    try:
        task_id = _add(ui, 'ZZ_helpers', task='Do it', config=_agent_config())

        with ui.feature(f'{FEATURES}/prepare_context()'):
            assert _chats(task_id) == []
            chat, continuing = mgr.prepare_context(task_id)
            assert not continuing and _chats(task_id) == [chat]
            sql.execute("UPDATE tasks SET name = 'ZZ_helpers2' WHERE id = ?",
                        (task_id,))
            assert mgr.prepare_context(task_id) == (chat, True)
            name, config = sql.get_results(
                "SELECT name, config FROM contexts WHERE id = ?", (chat,))[0]
            assert name == 'ZZ_helpers2', "The chat wasn't renamed"
            assert json.loads(config) == _config(task_id)
            new_chat, continuing = mgr.prepare_context(task_id, new=True)
            assert not continuing and _chats(task_id) == [chat, new_chat]
            assert mgr.context_id(task_id) == new_chat

        with ui.feature(f'{FEATURES}/task_id_for_context()'):
            other = sql.execute("INSERT INTO contexts (kind) VALUES (?)",
                                ('TASK:abc',))
            plain = sql.execute("INSERT INTO contexts (kind) VALUES ('CHAT')")
            try:
                assert mgr.task_id_for_context(chat) == task_id
                assert mgr.task_id_for_context(other) is None
                assert mgr.task_id_for_context(plain) is None
                assert mgr.task_id_for_context(10 ** 9) is None
            finally:
                sql.execute("DELETE FROM contexts WHERE id IN (?, ?)",
                            (other, plain))

        with ui.feature(f'{FEATURES}/first_user_member_id()'):
            def workflow(*types):
                return SimpleNamespace(members={
                    str(i): SimpleNamespace(member_id=str(i),
                                            config={'_TYPE': t})
                    for i, t in enumerate(types, 1)})
            assert mgr.first_user_member_id(workflow('user', 'agent')) == '1'
            assert mgr.first_user_member_id(workflow('agent', 'user')) is None
            assert mgr.first_user_member_id(workflow()) is None

        with ui.feature(f'{FEATURES}/run_message()'):
            assert _await(ui, mgr.run_message(task_id)) == 'Do it'
            done = _add(ui, 'ZZ_done_sub', parent_id=task_id)
            ui.run_on_main(lambda: mgr.set_item_status(done, 'DONE'))
            open_sub = _add(ui, 'ZZ_open_sub', parent_id=task_id)
            sql.execute(
                "UPDATE tasks SET config = json_set(config, "
                "'$.use_template', json('true')) WHERE id = ?", (task_id,))
            config = system.manager.config
            key = 'system.task_template'
            had, original = key in config, config.get(key)
            ui.run_on_main(lambda: config.__setitem__(
                key, '{{ task }} (#{{ task_id }})'))
            try:
                expected = [
                    'Work on this task.', '',
                    f'Task #{task_id}: ZZ_helpers2', '',
                    f'Do it (#{task_id})', '',
                    'Open sub-tasks:', f'- #{open_sub} ZZ_open_sub (IDLE)',
                ]
                assert _await(ui, mgr.run_message(task_id)).split('\n') == (
                    expected)
                continued = _await(ui, mgr.run_message(task_id, True))
                assert continued.startswith('Continue working on this task.')
            finally:
                ui.run_on_main(lambda: config.__setitem__(key, original)
                               if had else config.__delitem__(key))
    finally:
        _delete_tasks(ui)


def test_runs(main, ui):
    mgr = _mgr()
    runs = system.manager.runs
    try:
        task_id = _add(ui, 'ZZ_run', task='Say hi', config=_agent_config())

        def finished(count):
            chats = _chats(task_id)
            return (chats and len(_messages(chats[-1])) >= count
                    and not runs.is_running(chats[-1]) and chats)

        with ui.feature(f'{FEATURES}/Agent tools/tasks_run()'):
            started = ui.run_on_main(lambda: mgr.run_item(task_id))
            assert started == f'Started task #{task_id} in its own chat'
            chat = ui.wait_until(lambda: finished(2), timeout=30,
                                 message="The task's run didn't finish")[-1]
            assert _messages(chat)[:2] == [
                ('user', 'Say hi'), ('assistant', DUMMY)], _messages(chat)
            ui.wait_until(lambda: _status(task_id) == 'IDLE',
                          message="A run that didn't finish the task left "
                                  f"it {_status(task_id)}")

            def run_while_running():
                runs.runs[chat] = _fake_run()
                try:
                    mgr.run_item(task_id)
                finally:
                    runs.runs.pop(chat, None)
            try:
                ui.run_on_main(run_while_running)
            except ValueError as e:
                assert 'already running' in str(e)
            else:
                raise AssertionError("A running task was run again")
            try:
                ui.run_on_main(lambda: mgr.run_item(10 ** 9))
            except ValueError as e:
                assert 'No task with id' in str(e)
            else:
                raise AssertionError("An unknown task was run")

        with ui.feature(f'{FEATURES}/run_scheduled()'):
            _await(ui, mgr.run_scheduled(task_id))
            assert _chats(task_id) == [chat], "A one-off task got a new chat"
            assert len(_messages(chat)) >= 4, "It didn't continue its chat"
            ui.run_on_main(lambda: mgr.set_schedule(
                task_id, _daily(), 'Daily'))
            reply = _await(ui, mgr.run_scheduled(task_id))
            assert len(_chats(task_id)) == 2, "A recurring task kept its chat"
            assert reply == DUMMY and _status(task_id) == 'RECURRING'

            needs_project = _add(ui, 'ZZ_worktree', task='x',
                                 config={**_agent_config(),
                                         'new_worktree': True})
            assert _await(ui, mgr.run_scheduled(needs_project)) == ''
            assert _status(needs_project) == 'FAILED'
            assert _config(needs_project)['task'].endswith(
                'FAILED: Could not create its worktree: New Worktree needs '
                'the task to be in a project')
    finally:
        _delete_tasks(ui)


def test_status_follows_runs(main, ui):
    mgr = _mgr()
    runs = system.manager.runs
    try:
        root = _add(ui, 'ZZ_root_status')
        sub = _add(ui, 'ZZ_sub_status', parent_id=root)
        root_chat, _ = mgr.prepare_context(root)
        sub_chat, _ = mgr.prepare_context(sub)

        with ui.feature(f'{FEATURES}/status follows runs'):
            run = _fake_run()
            _with_runs(ui, [(root_chat, run)])
            assert _status(root) == 'RUNNING'
            run.pending_confirms['call'] = None
            _with_runs(ui)
            assert _status(root) == 'REVIEW', "Awaiting approval isn't REVIEW"
            run.pending_confirms.clear()
            _with_runs(ui)
            assert _status(root) == 'RUNNING'
            try:
                _with_runs(ui, runs_to_remove=[root_chat],
                           errors={root_chat: 'boom'})
            finally:
                runs.errors.pop(root_chat, None)
            assert _status(root) == 'FAILED'
            assert _config(root)['task'].endswith('FAILED: boom')

            sub_run = _fake_run()
            _with_runs(ui, [(sub_chat, sub_run)])
            assert _status(sub) == 'RUNNING'
            assert sub_run.notify is False, "A sub-task's run notifies"
            _with_runs(ui, runs_to_remove=[sub_chat])
            assert _status(sub) == 'IDLE', "An unfinished sub-task isn't IDLE"

        with ui.feature(f'{FEATURES}/root task status'):
            ui.run_on_main(lambda: mgr.set_item_status(root, 'IDLE'))
            _with_runs(ui, [(sub_chat, _fake_run())])
            assert (_status(root), _status(sub)) == ('RUNNING', 'RUNNING')
            ui.run_on_main(lambda: mgr.set_status('DONE', id=root))
            assert _status(root) == 'RUNNING', (
                "A root task was DONE while its sub-task ran")
            ui.run_on_main(lambda: mgr.set_status('DONE', id=sub))
            _with_runs(ui, runs_to_remove=[sub_chat])
            assert (_status(root), _status(sub)) == ('DONE', 'DONE')

            ui.run_on_main(lambda: mgr.set_item_status(root, 'IDLE'))
            _with_runs(ui, [(root_chat, _fake_run())])
            _with_runs(ui, runs_to_remove=[root_chat])
            assert _status(root) == 'IDLE', (
                "A root task stopped without finishing isn't IDLE")
            assert mgr._active_runs == {}
    finally:
        _delete_tasks(ui)


def test_agent_tools(main, ui):
    mgr = _mgr()
    tools = f'{FEATURES}/Agent tools'
    try:
        with ui.feature(f'{tools}/tasks_add()'):
            calls, patch = _blocks({
                'expression_to_time': '<answer>RRULE:FREQ=WEEKLY</answer>',
                'time_to_expression': '<answer>Every week</answer>',
            })
            with patch:
                added = json.loads(_await(ui, mgr.add_item(
                    'ZZ_tool', 'Write the report', 'every week',
                    config=json.dumps(_agent_config()))))
            task_id = added['id']
            config = _config(task_id)
            assert (config['task'], config['time_expression']) == (
                'Write the report', 'Every week')
            assert _status(task_id) == 'RECURRING'
            assert len(config['members']) == 2, "Its config was ignored"
            sql.execute("UPDATE tasks SET kind = 'ZZKIND' WHERE id = ?",
                        (task_id,))
            sub_id = json.loads(_await(ui, mgr.add_item(
                'ZZ_tool_sub', 'A part', parent_id=task_id)))['id']
            assert sql.get_results(
                "SELECT parent_id, kind FROM tasks WHERE id = ?",
                (sub_id,))[0] == (task_id, 'ZZKIND')
            for args, error in ((('ZZ_x', '  '), 'description is required'),
                                (('ZZ_x', 'y', '', 10 ** 9), 'No task with'),
                                (('ZZ_x', 'y', '', None, '[1]'),
                                 'must be a JSON object')):
                try:
                    _await(ui, mgr.add_item(*args))
                except ValueError as e:
                    assert error in str(e), str(e)
                else:
                    raise AssertionError(f"tasks_add{args} was accepted")
            assert not sql.get_scalar(
                "SELECT COUNT(*) FROM tasks WHERE name = 'ZZ_x'")

        with ui.feature(f'{tools}/tasks_list()'):
            listed = json.loads(mgr.list_items(search='ZZ_tool'))
            assert [(t['id'], t['when'], t['parent_id']) for t in listed] == [
                (task_id, 'Every week', None), (sub_id, '', task_id)], listed
            assert set(listed[0]) == {'id', 'name', 'status', 'when',
                                      'parent_id'}
            recurring = json.loads(mgr.list_items('ZZ_tool', 'RECURRING'))
            assert [t['id'] for t in recurring] == [task_id]
            assert json.loads(mgr.list_items('ZZ_no_such_task')) == []

        with ui.feature(f'{tools}/tasks_get()'):
            item = json.loads(mgr.get_item(task_id))
            assert item == {
                'id': task_id, 'name': 'ZZ_tool', 'status': 'RECURRING',
                'description': 'Write the report', 'when': 'Every week',
                'parent_id': None,
                'sub_tasks': [{'id': sub_id, 'name': 'ZZ_tool_sub',
                               'status': 'IDLE'}],
            }, item
            try:
                mgr.get_item(10 ** 9)
            except ValueError as e:
                assert 'No task with id' in str(e)
            else:
                raise AssertionError("tasks_get of an unknown id worked")

        with ui.feature(f'{tools}/tasks_update()'):
            calls, patch = _blocks({})
            with patch:
                _await(ui, mgr.update_item(task_id, name='ZZ_tool2',
                                           description='New text'))
            assert not calls, "Leaving the schedule out changed it"
            item = json.loads(mgr.get_item(task_id))
            assert (item['name'], item['description'], item['when']) == (
                'ZZ_tool2', 'New text', 'Every week')
            _await(ui, mgr.update_item(task_id, time_expression=''))
            assert (_config(task_id)['rrule'], _status(task_id)) == ('', 'IDLE')

        with ui.feature(f'{tools}/tasks_set_status()'):
            chat, _ = mgr.prepare_context(sub_id)
            ui.run_on_main(lambda: mgr.set_status(
                'FAILED', note='no data', caller_context_id=chat))
            assert _status(sub_id) == 'FAILED'
            assert _config(sub_id)['task'].endswith('FAILED: no data')
            plain = sql.execute("INSERT INTO contexts (kind) VALUES ('CHAT')")
            ui.run_on_main(lambda: mgr.set_schedule(task_id, _daily(), 'D'))
            try:
                for kwargs, error in (
                        ({'status': 'RUNNING', 'id': sub_id}, 'must be one of'),
                        ({'status': 'DONE', 'caller_context_id': plain},
                         "isn't working on a task"),
                        ({'status': 'DONE', 'id': task_id}, 'Recurring tasks')):
                    try:
                        ui.run_on_main(lambda k=kwargs: mgr.set_status(**k))
                    except ValueError as e:
                        assert error in str(e), str(e)
                    else:
                        raise AssertionError(f"set_status({kwargs}) worked")
            finally:
                sql.execute("DELETE FROM contexts WHERE id = ?", (plain,))
            assert _status(task_id) == 'RECURRING'
    finally:
        _delete_tasks(ui)


def test_notify_caller(main, ui):
    mgr = _mgr()
    runs = system.manager.runs
    caller = sql.execute(
        "INSERT INTO contexts (kind, name, config) VALUES ('CHAT', ?, ?)",
        ('ZZ_caller', json.dumps(_agent_config())))
    sent = []

    async def queue_message(context_id, text):
        sent.append((context_id, text))
        return True
    task_id = other = None
    try:
        task_id = _add(ui, 'ZZ_notify')
        other = _add(ui, 'ZZ_notify_other')
        chat, _ = mgr.prepare_context(task_id)
        _add_message(chat, 'assistant', 'Last words')

        with ui.feature(f'{FEATURES}/notify_caller()'):
            with _patched(runs, queue_message=queue_message):
                _await(ui, mgr.notify_caller(chat))
                assert sent == [], "A task nobody started notified a chat"

                mgr._callers.update({task_id: caller, other: caller})
                _await(ui, mgr.notify_caller(chat))
                assert sent[-1] == (caller, (
                    f'Task #{task_id} ZZ_notify stopped without finishing, '
                    'run it again with tasks_run if needed. Its last reply:\n'
                    f'Last words\n Still running: #{other}.')), sent[-1]
                assert task_id in mgr._callers

                ui.run_on_main(lambda: mgr.set_item_status(task_id, 'DONE'))
                _await(ui, mgr.notify_caller(chat))
                assert sent[-1][1].startswith(
                    f'Task #{task_id} ZZ_notify has finished (DONE), see its '
                    'notes with tasks_get.'), sent[-1]
                assert task_id not in mgr._callers

            # a caller that isn't running is run with the message
            mgr._callers[task_id] = caller
            _await(ui, mgr.notify_caller(chat), timeout=60)
            ui.wait_until(lambda: not runs.is_running(caller), timeout=30,
                          message="The caller's chat is still running")
            messages = _messages(caller)
            assert messages[0][0] == 'user' and messages[0][1].startswith(
                f'Task #{task_id} ZZ_notify has finished'), messages
            assert ('assistant', DUMMY) in messages, "The caller wasn't run"
            assert caller not in mgr._queued
    finally:
        mgr._callers.pop(task_id, None)
        mgr._callers.pop(other, None)
        sql.execute("DELETE FROM contexts_messages WHERE context_id IN "
                    "(SELECT id FROM contexts WHERE id = ? OR parent_id = ?)",
                    (caller, caller))
        sql.execute("DELETE FROM contexts WHERE id = ? OR parent_id = ?",
                    (caller, caller))
        _delete_tasks(ui)
