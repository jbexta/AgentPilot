import time
from datetime import date, datetime, timedelta, timezone

from gui import system
from gui.tests import _load_mirror
from utils import sql

FEATURES = 'Plugins/tasks/Tasks daemon'
_tasks = _load_mirror('plugins.tasks.managers.tasks')


def _daemon():
    """A fresh daemon, apart from the running one, whose runs are only
    recorded."""
    daemon = system.manager.daemons.available_daemons['tasks'](system.manager)
    daemon.runs = []

    async def run_task_async(task_uuid):
        daemon.runs.append(task_uuid)
        if daemon.fail:
            raise RuntimeError(daemon.fail)
        return 'ok'
    daemon.fail = None
    daemon.run_task_async = run_task_async
    return daemon


def _soon(seconds, rule):
    start = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    return {'rrule': _tasks._rrule(start, rule)}


def _reconcile(ui, daemon, configs):
    """Give the daemon ``configs`` and reconcile its loops on the app's
    loop, returning them."""
    async def reconcile():
        daemon._running = True
        daemon.task_configs = configs
        daemon._reconcile_loops()
        return dict(daemon._task_loops)
    return _tasks._await(ui, reconcile())


def test_list_tasks_per_day(main, ui):
    daemon = _daemon()
    with ui.feature(f'{FEATURES}/list_tasks_per_day()'):
        daemon.task_configs = {
            'daily': {'rrule': 'DTSTART:20300101T090000Z\n'
                               'RRULE:FREQ=DAILY;COUNT=3'},
            'tagged': {'rrule': '<answer>DTSTART:20300102T230000Z\n'
                                'RRULE:FREQ=DAILY;COUNT=1</answer>'},
            'broken': {'rrule': 'every now and then'},
            'unscheduled': {},
            'blank': {'rrule': ''},
        }
        assert daemon.list_tasks_per_day(
            datetime(2030, 1, 1, tzinfo=timezone.utc),
            datetime(2030, 2, 1, tzinfo=timezone.utc), timezone.utc) == {
            date(2030, 1, 1): {'daily'},
            date(2030, 1, 2): {'daily', 'tagged'},
            date(2030, 1, 3): {'daily'},
        }
        daemon.task_configs = {}
        assert daemon.list_tasks_per_day() == {}


def test_scheduling(main, ui):
    daemon = _daemon()
    module = type(daemon).on_task_error.__globals__
    warnings = []
    try:
        with ui.feature(FEATURES):
            loops = _reconcile(ui, daemon, {
                'a': _soon(3600, 'RRULE:FREQ=DAILY'),
                'b': _soon(7200, 'RRULE:FREQ=DAILY'),
                'unscheduled': {},
            })
            assert set(loops) == {'a', 'b'}, (
                "Each scheduled task should get its own loop")
            time.sleep(0.3)
            assert not any(loop.done() for loop in loops.values()), (
                "A loop didn't wait for its next occurrence")
            assert daemon.runs == [], "A task ran before its time"

        with ui.feature(f'{FEATURES}/runs at occurrences'):
            _reconcile(ui, daemon, {
                'twice': _soon(2, 'RRULE:FREQ=SECONDLY;INTERVAL=2;COUNT=2'),
            })
            ui.wait_until(lambda: daemon._task_loops['twice'].done(),
                          timeout=10, message="The task's loop didn't end "
                                              "after its last occurrence")
            assert daemon.runs == ['twice', 'twice'], daemon.runs

        with ui.feature(f'{FEATURES}/task errors'):
            daemon.runs.clear()
            daemon.fail = 'boom'
            original = module['display_message']
            module['display_message'] = (
                lambda message='', *args, **kwargs: warnings.append(message))
            try:
                _reconcile(ui, daemon, {
                    'failing': _soon(2, 'RRULE:FREQ=SECONDLY;INTERVAL=2;'
                                        'COUNT=2'),
                })
                ui.wait_until(lambda: daemon._task_loops['failing'].done(),
                              timeout=10, message="The loop stopped or hung")
            finally:
                module['display_message'] = original
            assert daemon.runs == ['failing', 'failing'], (
                "The loop didn't carry on after an error")
            assert warnings == ['Task error: boom'] * 2, warnings
            daemon.fail = None

        with ui.feature(f'{FEATURES}/invalid schedules'):
            loops = _reconcile(ui, daemon, {
                'bad': {'rrule': 'RRULE:FREQ=SOMETIMES'},
                'good': _soon(3600, 'RRULE:FREQ=DAILY'),
            })
            ui.wait_until(lambda: loops['bad'].done(),
                          message="A bad schedule's loop didn't end")
            time.sleep(0.3)
            assert not loops['good'].done(), (
                "A bad schedule stopped the others")
            assert not loops['bad'].cancelled()

        with ui.feature(f'{FEATURES}/reloads on change'):
            hour = _soon(3600, 'RRULE:FREQ=DAILY')
            first = _reconcile(ui, daemon, {
                'kept': hour, 'changed': hour, 'removed': hour,
            })
            second = _reconcile(ui, daemon, {
                'kept': hour,
                'changed': _soon(7200, 'RRULE:FREQ=DAILY'),
                '<answer>': {'rrule': f"<answer>{hour['rrule']}</answer>"},
            })
            assert second['kept'] is first['kept'], (
                "An unchanged schedule's loop was restarted")
            assert second['changed'] is not first['changed']
            assert 'removed' not in second
            ui.wait_until(lambda: first['changed'].done()
                          and first['removed'].done(),
                          message="Old loops weren't stopped")
            assert daemon._loop_rrules['<answer>'] == hour['rrule'], (
                "<answer> tags weren't stripped")

            task_id = _tasks._add(ui, 'ZZ_daemon', config={
                'rrule': hour['rrule']})
            uuid = sql.get_scalar("SELECT uuid FROM tasks WHERE id = ?",
                                  (task_id,))
            _tasks._await(ui, daemon.load())
            assert daemon.task_configs[uuid]['rrule'] == hour['rrule']
            assert daemon.task_names[uuid] == 'ZZ_daemon'
            assert uuid in daemon._task_loops
            sql.execute("UPDATE tasks SET kind = 'ZZKIND' WHERE id = ?",
                        (task_id,))
            _tasks._await(ui, daemon.load())
            assert uuid not in daemon.task_configs, (
                "A task of another kind was scheduled")
            assert uuid not in daemon._task_loops
    finally:
        loops = list(daemon._task_loops.values())
        ui.run_on_main(daemon.stop)
        ui.wait_until(lambda: all(loop.done() for loop in loops),
                      message="stop() didn't cancel the loops")
        _tasks._delete_tasks(ui)
