"""Run with PYTHONPATH=src python tests/core/test_audit_remediation.py."""
import asyncio
from contextlib import closing, ExitStack, redirect_stdout, redirect_stderr
from datetime import datetime, timezone
from io import StringIO
import os
import sys
from zoneinfo import ZoneInfo
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from packaging.version import Version

from core.connectors.sqlite import close_connection
from core.managers.secrets import SecretManager
from plugins.workflows.managers.apis import APIManager
from plugins.workflows.members import MediaMember
from utils import sql
from utils.sql_upgrade import SQLUpgrade


class AuditTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'data.db'
        self.enterContext(sql.write_to_file(str(self.path)))
        self.addCleanup(close_connection, str(self.path))
        self.enterContext(patch.object(sql, 'disposable_secrets', {}))

    def test_upgrade(self):
        sql.execute('CREATE TABLE original (id INTEGER)')
        upgrade = SQLUpgrade()
        upgrade.versions = {'1': lambda: sql.execute('CREATE TABLE migrated (id INTEGER)')}
        sentinel = Path(str(self.path) + '.copy')
        sentinel.write_bytes(b'stays here')
        upgrade.upgrade(Version('0'))
        self.assertEqual(sentinel.read_bytes(), b'stays here')
        self.assertTrue(sql.get_scalar("SELECT 1 FROM sqlite_master WHERE name='migrated'"))
        with closing(sqlite3.connect(str(self.path) + '.old')) as backup:
            self.assertFalse(backup.execute("SELECT 1 FROM sqlite_master WHERE name='migrated'").fetchall())
        upgrade.versions = {'2': Mock(side_effect=ValueError)}
        with self.assertRaises(ValueError):
            upgrade.upgrade(Version('1'))
        self.assertEqual(sql.get_db_path(), str(self.path))
        with sql.write_to_copy():
            with sql.write_to_copy():
                self.assertEqual(sql.get_db_path(), str(sentinel))
            self.assertEqual(sql.get_db_path(), str(sentinel))

    def test_credentials(self):
        sql.execute('CREATE TABLE apis(id INTEGER PRIMARY KEY, name, config, client_key, api_key)')
        sql.execute('CREATE TABLE models(api_id INTEGER)')
        sql.execute("INSERT INTO apis VALUES(1,'example','{}','','legacy')")
        system = SimpleNamespace(models=Mock())
        with patch('keyring.get_keyring'):
            system.secrets = SecretManager(system)
        apis = APIManager(system)
        apis.load()
        old = sql.get_scalar('SELECT api_key FROM apis')
        self.assertTrue(old.startswith('keyring:provider_'))
        self.assertEqual(apis['example']['api_key'], 'legacy')
        with patch.object(system.secrets, 'set', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                apis.save_credential(1, 'api_key', 'new')
        self.assertEqual(sql.get_scalar('SELECT api_key FROM apis'), old)
        new = apis.save_credential(1, 'api_key', 'new')
        self.assertEqual(system.secrets.resolve_provider(old), '')
        self.assertEqual(system.secrets.resolve_provider(new), 'new')
        self.assertFalse(system.secrets.migrate('MISSING', '$MISSING'))
        sql.execute('INSERT INTO models VALUES(1)')
        apis.delete(1)
        self.assertFalse(sql.disposable_secrets)
        self.assertEqual(sql.get_scalar('SELECT count(*) FROM models'), 0)

    def test_migration_retry_and_missing_backend(self):
        from keyring.errors import KeyringError
        sql.execute("CREATE TABLE apis(id INTEGER PRIMARY KEY, name, config, client_key, api_key)")
        sql.execute('CREATE TABLE models(api_id INTEGER)')
        system = SimpleNamespace(models=Mock())
        with patch('keyring.get_keyring'):
            system.secrets = SecretManager(system)
        system.apis = APIManager(system)
        for provider in ('ebay', 'twilio'):
            system.apis.add(provider, api_key='$PENDING', client_key='client')
            client, key = provider + '_client', provider + '_key'
            system.secrets.migrate_api(provider, client, key)
            self.assertEqual(system.secrets.stored(client), 'client')
            self.assertEqual(sql.get_scalar('SELECT api_key FROM apis'), '$PENDING')
            sql.disposable_secrets['$PENDING'] = 'token'
            system.secrets.migrate_api(provider, client, key)
            self.assertEqual(system.secrets.stored(key), 'token')
            self.assertEqual(sql.get_scalar('SELECT count(*) FROM apis'), 0)
            del sql.disposable_secrets['$PENDING']
        sql.execute("INSERT INTO apis VALUES(1,'test','{}','','legacy')")
        with patch.object(sql, 'disposable_secrets', None), patch('keyring.set_password', side_effect=KeyringError), patch('keyring.get_password', return_value=None):
            system.apis.load()
            self.assertEqual(sql.get_scalar('SELECT api_key FROM apis'), 'legacy')
            system.secrets.has_keyring = False
            with self.assertRaises(ValueError):
                system.apis.save_credential(1, 'api_key', 'new')
            with patch.dict(os.environ, AUDIT_VAR='fixture'):
                system.apis.save_credential(1, 'api_key', '$AUDIT_VAR')
                system.apis.load()
                self.assertEqual(system.apis['test']['api_key'], 'fixture')

    def test_model_cleanup(self):
        from plugins.workflows.managers.models import ModelsManager
        sql.execute("CREATE TABLE apis(id INTEGER PRIMARY KEY, name, config, client_key, api_key)")
        sql.execute('CREATE TABLE models(id INTEGER PRIMARY KEY, api_id, name, kind, config, provider_plugin, metadata)')
        system = SimpleNamespace(secrets=Mock())
        system.models = ModelsManager(system)
        apis = APIManager(system)
        changed = Mock()
        system.models.signals.changed.connect(changed)
        for api_id in (1, 2):
            sql.execute("INSERT INTO apis VALUES(?,?,'{}','','')", (api_id, str(api_id)))
        for model_id, api_id in ((2, 1), (3, 2), (4, 99)):
            sql.execute("INSERT INTO models VALUES(?,?,?,'CHAT',?,'fixture','{}')",
                        (model_id, api_id, str(model_id), json.dumps({'_model_name': str(model_id)})))
        system.models.load()
        self.assertEqual(len(system.models), 2)
        system.models.delete(2)
        self.assertEqual(len(system.models), 1)
        apis.delete(2)
        self.assertEqual(changed.call_count, 2)
        self.assertEqual(sql.get_results('SELECT id FROM models'), [(4,)])
        for cache in (system.models, system.models.model_metadata, system.models.api_ids,
                      system.models.model_aliases, system.models.model_api_ids):
            self.assertFalse(cache)

    def test_calendar_edit_and_mask(self):
        from gui import system
        from PySide6.QtCore import QDate, QTime
        from PySide6.QtWidgets import QApplication
        with patch.dict(os.environ, QT_QPA_PLATFORM='offscreen'), patch.dict(sys.modules, pyautogui=Mock()):
            app = QApplication.instance() or QApplication([])
            from plugins.tasks.pages.tasks import Page_Tasks_Settings, build_rrule
            from plugins.workflows.pages.models import CredentialDelegate
        self.assertTrue(app)
        delegate = CredentialDelegate()
        editor = delegate.createEditor(None, None, None)
        index, model = Mock(), Mock()
        index.data.return_value = '••••••••'
        delegate.setEditorData(editor, index)
        delegate.setModelData(editor, model, index)
        model.setData.assert_not_called()
        editor.insert('replacement')
        delegate.setModelData(editor, model, index)
        model.setData.assert_called_once_with(index, 'replacement')
        delegate.setEditorData(editor, index)
        editor.backspace()
        delegate.setModelData(editor, model, index)
        model.setData.assert_called_with(index, '')

        sql.execute('CREATE TABLE tasks(id INTEGER PRIMARY KEY, uuid, config)')
        tasks = Mock()
        with patch.object(system, 'manager', SimpleNamespace(config={'system.timezone':'Asia/Tokyo'}, tasks=tasks)):
            rule, expression = build_rrule(QDate(2030, 1, 2), QTime(0, 30), 'Once')
            self.assertIn('20300101T153000Z', rule)
            config = {'rrule': rule, 'schedule_zone':'UTC', 'time_expression':expression}
            sql.execute("INSERT INTO tasks VALUES(1,'u',?)", (json.dumps(config),))
            local = datetime(2030, 1, 2, 0, 30, tzinfo=ZoneInfo('Asia/Tokyo'))
            fields = Mock()
            fields.timeline.selected_date = local.date()
            fields.parent.widgets = [SimpleNamespace(occurrence_times={(local.date(), 'u'):local})]
            fields.parent.parent.widgets = [None, Mock()]
            edit = Page_Tasks_Settings.Page_Tasks_Calendar.Page_Tasks_Calendar_Fields.on_task_modified
            edit(fields, 1, 0, 30, 90)
            self.assertEqual(sql.get_scalar('SELECT config FROM tasks', load_json=True)['rrule'], rule)
            edit(fields, 1, 12, 30, 90)
            self.assertIn('20300102T033000Z', tasks.set_schedule.call_args.args[1])

    def test_visible_month_and_timezone_refresh(self):
        from gui import system
        from core.managers.config import ConfigManager
        from plugins.tasks.daemons.tasks import TasksDaemon
        from PySide6.QtWidgets import QApplication, QWidget
        with patch.dict(os.environ, QT_QPA_PLATFORM='offscreen'), patch.dict(sys.modules, pyautogui=Mock()):
            app = QApplication.instance() or QApplication([])
            from plugins.tasks.pages.tasks import CustomCalendar
        self.assertTrue(app)
        daemon = TasksDaemon(Mock())
        daemon.task_configs = {'fixture': {'rrule':'DTSTART:20300131T230000Z\nRRULE:FREQ=DAILY;COUNT=1'}}
        config = ConfigManager(Mock())
        sql.execute('CREATE TABLE settings(field, value)')
        sql.execute("INSERT INTO settings VALUES('app_config', ?)", (json.dumps({'system.timezone':'UTC'}),))
        config.load()
        manager = SimpleNamespace(config=config, daemons=SimpleNamespace(running_daemons={'tasks':daemon}))

        async def exercise():
            parent = QWidget()
            parent.widgets = [None, Mock()]
            calendar = CustomCalendar(parent)
            calendar.setCurrentPage(2030, 1)
            await calendar._refresh
            self.assertEqual(next(iter(calendar.task_occurrences)).day, 31)
            calendar.setCurrentPage(2030, 5)
            previous = calendar._cancel_refresh
            calendar.setCurrentPage(2030, 2)
            self.assertTrue(previous.is_set())
            config['system.timezone'] = 'Asia/Tokyo'
            await calendar._refresh
            self.assertEqual(next(iter(calendar.task_occurrences)).day, 1)
            self.assertEqual(next(iter(calendar.occurrence_times.values())).hour, 8)
            self.assertTrue(parent.widgets[1].load_date.called)

        async def inline(fn, *args, **kwargs):
            return fn(*args, **kwargs)

        with patch.object(system, 'manager', manager), patch.object(asyncio, 'to_thread', inline):
            asyncio.run(exercise())

    def test_first_launch_and_locked_replacement(self):
        blank = self.path.with_name('blank.db')
        with closing(sqlite3.connect(blank)) as db, db:
            db.execute('CREATE TABLE settings(field, value)')
            db.execute("INSERT INTO settings VALUES('app_version', '0.6.0')")
        original = blank.read_bytes()
        sql.check_database_upgrade()
        self.assertEqual(blank.read_bytes(), original)
        upgrade = SQLUpgrade()
        upgrade.versions = {'1': lambda: sql.execute('CREATE TABLE changed(x)')}
        replace = os.replace

        def locked(source, destination):
            if Path(destination) == self.path:
                from core.connectors.sqlite import _connections
                self.assertNotIn(os.path.realpath(self.path), _connections)
                self.assertNotIn(os.path.realpath(source), _connections)
                raise PermissionError('simulated open Windows handle')
            replace(source, destination)

        with patch('os.replace', side_effect=locked), self.assertRaises(PermissionError):
            upgrade.upgrade(Version('0'))
        self.assertEqual(self.path.read_bytes(), original)
        self.assertTrue(Path(str(self.path) + '.old').exists())

    def test_task_expression(self):
        with patch.dict(sys.modules, pyautogui=Mock()):
            from plugins.tasks.managers.tasks import TaskManager
        from gui import system
        sql.execute('CREATE TABLE tasks(id INTEGER PRIMARY KEY, config, status)')
        sql.execute("INSERT INTO tasks VALUES(1,'{}','IDLE')")
        blocks = Mock(compute_block_async=AsyncMock(side_effect=[
            'DTSTART=20300101T003000;FREQ=DAILY;COUNT=2', 'Every day at 00:30']))
        manager = Mock(system=SimpleNamespace(blocks=blocks))
        manager.set_schedule = lambda *args, **kwargs: TaskManager.set_schedule(manager, *args, **kwargs)
        with patch.object(system, 'manager', SimpleNamespace(config={'system.timezone':'Asia/Tokyo'})):
            asyncio.run(TaskManager.apply_time_expression(manager, 1, 'every day at half past midnight'))
        config = sql.get_scalar('SELECT config FROM tasks', load_json=True)
        self.assertEqual(config['schedule_zone'], 'Asia/Tokyo')
        self.assertTrue(config['rrule'].startswith('DTSTART:20291231T153000Z'))

    def test_media(self):
        path = self.path.with_suffix('.png')
        from PySide6.QtGui import QImage
        image = QImage(2, 2, QImage.Format_RGB32)
        image.fill(0)
        self.assertTrue(image.save(str(path)))
        for role in ('image', 'audio', 'video'):
            member = SimpleNamespace(default_role=role, save_output=Mock(),
                get_computed_config=AsyncMock(return_value={'mode': 'URL', 'url': 'https://example.invalid/media'}))
            target = ('plugins.workflows.members.download_url_to_file' if role == 'image'
                      else 'plugins.workflows.utils.media_download.download_stream')
            for result in (str(path), None):
                with patch(target, return_value=result):
                    if result:
                        self.assertEqual(json.loads(asyncio.run(MediaMember._process_media(member))), {'filepath': result})
                    else:
                        with self.assertRaises(ValueError):
                            asyncio.run(MediaMember._process_media(member))


class ScheduleTests(unittest.TestCase):
    def test_count_until_dst_and_display_zone(self):
        from plugins.tasks.schedule import normalize, occurrences
        zone = ZoneInfo('America/New_York')
        display = ZoneInfo('Pacific/Auckland')
        start = datetime(2025, 3, 1, tzinfo=display)
        end = datetime(2025, 3, 20, tzinfo=display)
        for limit in ('COUNT=3', 'UNTIL=20250310T230000'):
            text = normalize('DTSTART:20250307T230000\nRRULE:FREQ=DAILY;BYDAY=FR,SU,MO;' + limit, zone)
            self.assertTrue(text.startswith('DTSTART:20250308T040000Z'))
            results = list(occurrences(text, zone.key, start, end, display))
            self.assertEqual([v.day for v in results], [8, 10, 11])
            self.assertEqual([v.astimezone(zone).hour for v in results], [23]*3)
            self.assertEqual([v.astimezone(timezone.utc).hour for v in results], [4, 3, 3])

    def test_gap_fold_and_legacy_utc(self):
        from plugins.tasks.schedule import occurrences, read_stamp, utc_stamp
        zone = ZoneInfo('America/New_York')
        self.assertEqual(utc_stamp(read_stamp('20251102T013000', zone)), '20251102T053000Z')
        self.assertEqual(read_stamp('20250309T023000', zone).hour, 3)
        begin = datetime(2025, 3, 8, tzinfo=zone)
        end = datetime(2025, 3, 11, tzinfo=zone)
        result = list(occurrences('DTSTART:20250308T100000Z\nRRULE:FREQ=DAILY;COUNT=3', None, begin, end, zone))
        self.assertEqual([dt.hour for dt in result], [5, 6, 6])

    def test_historical_secondly_phase_and_count(self):
        from plugins.tasks.schedule import occurrences
        begin = datetime(2030, 1, 1, tzinfo=timezone.utc)
        end = datetime(2030, 2, 1, tzinfo=timezone.utc)
        text = 'DTSTART:20000101T000003Z\nRRULE:FREQ=SECONDLY;INTERVAL=7'
        result = list(occurrences(text, None, begin, end, timezone.utc))
        self.assertEqual(len(result), 31)
        epoch = datetime(2000, 1, 1, 0, 0, 3, tzinfo=timezone.utc)
        self.assertTrue(all((dt - epoch).total_seconds() % 7 == 0 for dt in result))
        self.assertEqual(list(occurrences(text + ';COUNT=5', None, begin, end, timezone.utc)), [])


class HarnessTests(unittest.TestCase):
    def test_dummy_startup(self):
        from PySide6.QtWidgets import QApplication
        from gui import system

        with ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules, pyautogui=Mock()))
            stack.enter_context(patch.dict(os.environ, QT_QPA_PLATFORM='offscreen', AP_RUN_TESTS='1'))
            from gui import main
            app = QApplication.instance() or QApplication([])
            directory = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            source = directory / 'private.db'
            with closing(sqlite3.connect(source)) as db, db:
                db.execute('CREATE TABLE settings(field TEXT, value TEXT)')
                db.executemany('INSERT INTO settings VALUES (?,?)', [('accepted_tos','1'), ('private','sentinel')])
                db.execute('CREATE TABLE apis(api_key TEXT)')
                db.execute("INSERT INTO apis VALUES('sentinel')")
            before = source.read_bytes()
            stack.enter_context(patch.object(sql, 'DB_FILEPATH', str(source)))
            stack.enter_context(patch.object(sql, 'disposable_secrets', None))
            stack.enter_context(patch.object(system, 'manager', None))
            stack.enter_context(patch('keyring.set_keyring'))
            stack.enter_context(patch.dict(os.environ, AP_FIXTURE_SOURCE_DB=str(source)))
            manager = stack.enter_context(patch.object(main, 'SystemManager'))
            manager.side_effect = lambda: (self.assertNotEqual(sql.get_db_path(), str(source)) or Mock())
            reset = stack.enter_context(patch('utils.reset.reset_application'))
            stack.enter_context(patch.object(main.Main, 'check_db'))
            stack.enter_context(patch.object(main.Main, 'init_app', autospec=True))
            stack.enter_context(patch.object(main.Main, 'install_error_hooks'))
            stack.enter_context(patch.object(main, 'safe_single_shot'))
            stack.enter_context(patch.object(main, 'QTimer'))
            window = main.Main()
            stack.callback(window._dummy_dir.cleanup)
            stack.callback(close_connection, window._dummy_db_path)
            self.assertTrue(app)
            self.assertIs(system.manager._main_gui, window)
            reset.assert_called_once_with(force=True, reset_models_=True, reset_tos=False, bootstrap=False)
            self.assertFalse(sql.get_scalar('SELECT COUNT(*) FROM apis'))
            self.assertFalse(sql.get_scalar("SELECT COUNT(*) FROM settings WHERE field='private'"))
            self.assertEqual(source.read_bytes(), before)

    def test_script_status(self):
        import shutil
        import subprocess
        if os.name != 'posix':
            self.skipTest('shell launcher')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'scripts').mkdir()
            script = root / 'scripts/run_tests.sh'
            shutil.copyfile(Path(__file__).resolve().parents[2] / 'scripts/run_tests.sh', script)
            stub = root / 'poetry'
            stub.write_text('#!/bin/sh\nexit "$FIXTURE_STATUS"\n')
            stub.chmod(0o700)
            for status in (0, 1, 130, 137):
                env = {'PATH': directory + os.pathsep + os.defpath, 'FIXTURE_STATUS': str(status)}
                result = subprocess.run(['bash', str(script)], env=env, timeout=5, capture_output=True)
                self.assertEqual(result.returncode, status)
                self.assertFalse((root / 'run_tests.pid').exists())

    def test_redaction(self):
        from plugins.postgresql.connectors.postgres import PostgresConnector
        from psycopg2 import ProgrammingError
        from plugins.tasks.daemons.tasks import TasksDaemon
        from datetime import timedelta
        connector = PostgresConnector(max_retries=1)
        connector._pool = Mock()
        cursor = connector._pool.getconn.return_value.cursor.return_value
        cursor.execute.side_effect = ProgrammingError('private error')
        with self.assertLogs('plugins.postgresql.connectors.postgres') as logs:
            with self.assertRaises(ProgrammingError):
                connector.execute('SELECT private_query', ('private_value',))
        self.assertNotIn('private', str(logs.output))
        daemon = TasksDaemon(Mock())
        daemon._running = True
        daemon.run_task_async = AsyncMock(return_value='private task response')
        start = datetime.now(timezone.utc) + timedelta(seconds=1)
        rule = start.strftime('DTSTART:%Y%m%dT%H%M%SZ\nRRULE:FREQ=DAILY;COUNT=1')
        with self.assertLogs('plugins.tasks.daemons.tasks') as logs:
            asyncio.run(daemon._task_loop('fixture', rule))
        self.assertIn('fixture', str(logs.output))
        self.assertNotIn('private', str(logs.output))

    def test_runner_status(self):
        with patch.dict(sys.modules, pyautogui=Mock()):
            from gui import tests as runner
        for result, expected in (({'suite': {'check': ('pass', None)}}, 0),
                                 ({'suite': {'check': ('fail', {'summary':'failed', 'type':'AssertionError'})}}, 1),
                                 ({}, 1), (InterruptedError(), 1), (RuntimeError(), 1)):
            with self.subTest(result=result), ExitStack() as stack:
                stack.enter_context(patch.object(runner.demo, 'wait_until'))
                stack.enter_context(patch.object(runner.time, 'sleep'))
                directory = stack.enter_context(tempfile.TemporaryDirectory())
                stack.enter_context(patch.object(runner, 'TESTS_DIR', Path(directory)))
                stack.enter_context(redirect_stdout(StringIO()))
                stack.enter_context(redirect_stderr(StringIO()))
                instance = Mock(main=Mock(), overlay=Mock())
                instance._run_all = Mock(side_effect=result) if isinstance(result, Exception) else Mock(return_value=result)
                instance._render_table = runner.TestRunnable._render_table
                instance._report = lambda r: runner.TestRunnable._report(instance, r)
                runner.TestRunnable.run(instance)
                self.assertEqual(instance.main._last_test_failures, expected)
                instance.overlay.finish.assert_called_once()


if __name__ == '__main__':
    unittest.main()
