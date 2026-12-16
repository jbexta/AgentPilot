import os
import shutil
import subprocess
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from unittest import SkipTest

import pyautogui
from PySide6.QtCore import QDate, QPoint, Qt, QTime
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QInputDialog, QLineEdit,
    QMessageBox, QTableView,
)

from gui import system
from gui.fields.text import CTextEdit
from gui.tests import TEST_INPUT_SPEED, _load_mirror
from plugins.projects.utils import worktrees
from utils import sql

PAGE = 'Plugins/tasks/Tasks page'
_tasks = _load_mirror('plugins.tasks.managers.tasks')
_add, _config, _status, _chats, _messages = (
    _tasks._add, _tasks._config, _tasks._status, _tasks._chats,
    _tasks._messages)


def _open(main, ui):
    """Show the Tasks page, with its tree expanded."""
    pages = main.main_pages
    ui.click_widget(pages.settings_sidebar.page_buttons['tasks'])
    page = pages.pages['tasks']
    ui.wait_until(page.isVisible, message="The Tasks page didn't open")
    tree = page.widgets[1]
    if ui.run_on_main(lambda: tree.splitter.sizes()[0] == 0):
        # '+' and '<' share a button name, so this is '<' (Show tasks)
        ui.click_widget(tree.collapsed_buttons.inner_widget.btn__)
        ui.wait_until(lambda: tree.splitter.sizes()[0] > 0,
                      message="The task tree didn't expand")
    return page, tree


def _page_globals(page):
    return type(page).__init__.__globals__


def _task_id(name):
    return sql.get_scalar("SELECT id FROM tasks WHERE name = ?", (name,))


def _select(ui, tree, task_id, name):
    ui.wait_until(lambda: name in ui.tree_names(tree.tree),
                  message=f"{name!r} isn't in the tree")
    ui.click_tree_item_cell(tree.tree, name, 0)
    ui.wait_until(lambda: tree.get_selected_item_id() == task_id,
                  message=f"Clicking {name!r} didn't select it")


def _context_menu(ui, tree, name, *actions):
    """Right-click a task and choose ``actions``, a submenu's last."""
    ui.click_tree_item_cell(tree.tree, name, 0, only_hover=True)
    pyautogui.rightClick()
    for action in actions:
        ui.wait_until(lambda a=action: any(
            act.text() == a
            for act in getattr(QApplication.activePopupWidget(),
                               'actions', list)()),
            message=f"No menu with {action!r} opened")
        ui.choose_menu_action(action)


def _new_task_dialog(ui, tree):
    ui.click_widget(tree.tree_buttons.inner_widget.btn_add)
    dialog = ui.wait_for_modal(QDialog)
    assert ui.run_on_main(dialog.objectName) == 'newTaskDialog'
    return ui.run_on_main(lambda: (
        dialog,
        dialog.findChild(QLineEdit),
        dialog.findChild(CTextEdit),
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok),
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Cancel),
    ))


def _pick(ui, combo, value):
    """Pick the item with data ``value`` from a combo field's popup."""
    ui.click_widget(combo)
    ui.wait_until(lambda: combo._filter_popup.isVisible(),
                  message="The combo's popup didn't open")

    def row_coords():
        view = combo._filter_popup.list_view
        row = combo.findData(value)
        center = view.visualRect(view.model().index(row, 0)).center()
        point = view.viewport().mapToGlobal(center)
        return point.x(), point.y()
    ui.click_coords(*ui.run_on_main(row_coords))


def test_new_task(main, ui):
    page, tree = _open(main, ui)
    feature = f'{PAGE}/New task'

    def enabled(button):
        return ui.run_on_main(button.isEnabled)

    def count():
        return sql.get_scalar("SELECT COUNT(*) FROM tasks")
    try:
        with ui.feature(feature):
            dialog, name_edit, task_edit, ok, cancel = _new_task_dialog(ui,
                                                                        tree)
            assert ui.run_on_main(lambda: (
                name_edit.text(), task_edit.toPlainText(), ok.text())) == (
                '', '', 'Create'), "The dialog didn't open empty"

        with ui.feature(f'{feature}/Create disabled until filled'):
            assert not enabled(ok), "Create is enabled in an empty dialog"
            ui.click_widget(name_edit)
            ui.type_text('a')
            ui.wait_until(ok.isEnabled, message="A name didn't enable Create")
            ui.press('backspace')
            ui.wait_until(lambda: not ok.isEnabled(),
                          message="Clearing the name left Create enabled")
            ui.click_widget(task_edit)
            ui.type_text('b')
            ui.wait_until(ok.isEnabled,
                          message="The task text didn't enable Create")

        with ui.feature(f'{feature}/cancel'):
            before = count()
            ui.click_widget(cancel)
            ui.wait_until(lambda: not dialog.isVisible(),
                          message="Cancel didn't close the dialog")
            assert count() == before, "Cancel added a task"

        with ui.feature(f'{feature}/create'):
            dialog, name_edit, task_edit, ok, _ = _new_task_dialog(ui, tree)
            ui.click_widget(name_edit)
            ui.type_text('ZZ_new_task')
            ui.click_widget(task_edit)
            ui.type_text('Water the plants')
            ui.click_widget(ok)
            task_id = ui.wait_until(lambda: _task_id('ZZ_new_task'),
                                    message="Create didn't add the task")
            assert _config(task_id)['task'] == 'Water the plants'
            assert sql.get_results(
                "SELECT kind, status FROM tasks WHERE id = ?",
                (task_id,))[0] == ('SCHEDULED', 'IDLE')
            ui.wait_until(lambda: tree.get_selected_item_id() == task_id,
                          message="Create didn't select the new task")

        with ui.feature(f'{feature}/name from the text'):
            text = 'ZZ_auto  named task ' + 'word ' * 10
            expected = ' '.join(text.split())[:50]
            dialog, _, task_edit, ok, _ = _new_task_dialog(ui, tree)
            ui.click_widget(task_edit)
            ui.type_text(text)
            ui.click_widget(ok)
            task_id = ui.wait_until(lambda: _task_id(expected),
                                    message="The task wasn't named after "
                                            f"its text, {expected!r}")
            assert _config(task_id)['task'] == text.strip()
    finally:
        ui.dismiss_modals()
        _tasks._delete_tasks(ui)


def test_task_tree(main, ui):
    page, tree = _open(main, ui)
    mgr = _tasks._mgr()
    feature = f'{PAGE}/Task tree'
    try:
        idle = _add(ui, 'ZZ_tree_idle')
        done = _add(ui, 'ZZ_tree_done')
        ui.run_on_main(lambda: mgr.set_item_status(done, 'DONE'))
        grouped = _add(ui, 'ZZ_tree_kind', kind='ZZKIND')
        for name in ('ZZ_tree_idle', 'ZZ_tree_done', 'ZZ_tree_kind'):
            ui.wait_until(lambda n=name: n in ui.tree_names(tree.tree),
                          message=f"{name} isn't in the tree")

        def item(task_id):
            return tree.tree.items_mapping[task_id]

        with ui.feature(f'{feature}/status icons'):
            assert ui.run_on_main(lambda: (
                item(done).text(2), done in tree.tree._disabled_ids,
                idle in tree.tree._disabled_ids,
                item(done).icon(0).isNull(), item(idle).icon(0).isNull(),
            )) == ('DONE', True, False, False, False)
            names = ui.tree_names(tree.tree)
            assert names.index('ZZ_tree_idle') < names.index('ZZ_tree_done'), (
                "A done task is listed before an open one")

        with ui.feature(f'{feature}/other kinds grouped'):
            folder = ui.run_on_main(lambda: (
                item(grouped).parent().data(0, Qt.UserRole),
                item(grouped).parent().data(1, Qt.UserRole)))
            assert folder == ('kind_folder', 'ZZKIND'), folder

        with ui.feature(f'{feature}/Set Status menu'):
            _select(ui, tree, idle, 'ZZ_tree_idle')
            _context_menu(ui, tree, 'ZZ_tree_idle', 'Set Status', 'FAILED')
            ui.wait_until(lambda: _status(idle) == 'FAILED',
                          message="Set Status didn't set it")
            ui.wait_until(lambda: item(idle).text(2) == 'FAILED',
                          message="The tree didn't show the new status")

        with ui.feature(f'{feature}/rename'):
            _select(ui, tree, idle, 'ZZ_tree_idle')
            _context_menu(ui, tree, 'ZZ_tree_idle', 'Rename')
            ui.wait_for_modal(QInputDialog)
            ui.hotkey('ctrl', 'a')
            ui.type_text('ZZ_tree_renamed')
            ui.press('enter')
            ui.wait_until(lambda: sql.get_scalar(
                "SELECT name FROM tasks WHERE id = ?", (idle,))
                == 'ZZ_tree_renamed', message="Rename didn't rename it")
            title = tree.config_widget.chat.workflow_settings.header_widget \
                .context_bar.title_label
            ui.wait_until(lambda: title.text() == 'ZZ_tree_renamed',
                          message="The chat title isn't the new name")
    finally:
        ui.dismiss_modals()
        _tasks._delete_tasks(ui)


def test_delete_task(main, ui):
    page, tree = _open(main, ui)
    mgr = _tasks._mgr()
    feature = f'{PAGE}/Delete task'
    try:
        root = _add(ui, 'ZZ_del_root')
        sub = _add(ui, 'ZZ_del_sub', parent_id=root)
        chats = [mgr.prepare_context(t)[0] for t in (root, sub)]
        for chat in chats:
            _tasks._add_message(chat, 'user', 'hi')

        def open_box():
            _select(ui, tree, root, 'ZZ_del_root')
            ui.click_widget(tree.tree_buttons.inner_widget.btn_delete)
            return ui.wait_for_modal(QMessageBox)

        with ui.feature(feature):
            box = open_box()
            assert ui.run_on_main(box.text) == (
                'Delete this task, its sub-tasks and their chats?')

        with ui.feature(f'{feature}/cancel'):
            ui.confirm(QMessageBox.No)
            assert (_status(root), _status(sub)) == ('IDLE', 'IDLE'), (
                "No deleted the task")

        with ui.feature(f'{feature}/with sub-tasks and chats'):
            open_box()
            ui.confirm(QMessageBox.Yes)
            ui.wait_until(lambda: _status(root) is None and _status(sub) is None,
                          message="Yes didn't delete the task and sub-task")
            ui.wait_until(lambda: 'ZZ_del_root' not in ui.tree_names(tree.tree),
                          message="The task is still in the tree")
            assert not sql.get_scalar(
                "SELECT COUNT(*) FROM contexts_messages "
                "WHERE context_id IN (?, ?)", tuple(chats)), (
                "Their chats' messages weren't deleted")
    finally:
        ui.dismiss_modals()
        _tasks._delete_tasks(ui)


def test_task_panel(main, ui):
    page, tree = _open(main, ui)
    mgr = _tasks._mgr()
    feature = f'{PAGE}/Task panel'
    try:
        task_id = _add(ui, 'ZZ_panel', task='Old text',
                       config=_tasks._agent_config())
        _select(ui, tree, task_id, 'ZZ_panel')
        desc = tree.config_widget.description

        with ui.feature(PAGE):
            assert ui.run_on_main(lambda: (
                page.calendar.isVisible(), page.widgets[0].widgets[1]
                .timeline.isVisible(), tree.tree.isVisible(),
                desc.task_wgt.get_value(),
                tree.config_widget.chat.isVisible(),
            )) == (True, True, True, 'Old text', True), (
                "The page doesn't show the calendar, diary, tree and the "
                "selected task")

        with ui.feature(f'{feature}/task text'):
            ui.click_widget(desc.task_wgt)
            ui.hotkey('ctrl', 'a')
            ui.type_text('New text')
            ui.wait_until(lambda: _config(task_id).get('task') == 'New text',
                          message="Editing the Task field didn't save it")

        calls, patch = _tasks._blocks({
            'expression_to_time': '<answer>RRULE:FREQ=DAILY</answer>',
            'time_to_expression': '<answer>Every day at 9am</answer>',
        })
        with patch:
            with ui.feature(f'{feature}/When'):
                ui.click_widget(desc.time_expression_wgt)
                ui.type_text('every day at 9')
                ui.press('enter')
                ui.wait_until(lambda: _status(task_id) == 'RECURRING',
                              timeout=10, message="When didn't schedule it")
                assert _config(task_id)['time_expression'] == 'Every day at 9am'
                assert calls[0][1]['expression'] == 'every day at 9'
                ui.wait_until(
                    lambda: desc.time_expression_wgt.get_value()
                    == 'Every day at 9am',
                    message="The cleaned-up expression isn't shown")

            with ui.feature(f'{feature}/When/unchanged'):
                before = len(calls)
                ui.click_widget(desc.time_expression_wgt)
                ui.press('enter')
                time.sleep(0.5)
                assert len(calls) == before, "An unchanged expression rescheduled"
                assert _status(task_id) == 'RECURRING'

            with ui.feature(f'{feature}/When/cleared'):
                ui.click_widget(desc.time_expression_wgt)
                ui.hotkey('ctrl', 'a')
                ui.press('backspace')
                ui.press('enter')
                ui.wait_until(lambda: _status(task_id) == 'IDLE', timeout=10,
                              message="Clearing When didn't idle the task")
                assert _config(task_id)['rrule'] == ''
                assert len(calls) == before, "An empty expression was converted"

        with ui.feature(f'{feature}/options'):
            for key, value in (('use_template', True), ('new_worktree', True),
                               ('new_worktree', False)):
                ui.click_widget(getattr(desc, f'{key}_wgt'))
                ui.wait_until(
                    lambda k=key, v=value: _config(task_id).get(k) is v,
                    message=f"Toggling {key} didn't save {value}")
            _pick(ui, desc.worktree_base_wgt, 'Last commit')
            ui.wait_until(
                lambda: _config(task_id).get('worktree_base') == 'Last commit',
                message="Branch From wasn't saved")
            assert _config(task_id).get('use_template') is True, (
                "Saving one option lost another")

        with ui.feature(f'{feature}/shows outside changes'):
            ui.click_widget(desc.time_expression_wgt)
            _tasks._await(ui, mgr.update_item(task_id,
                                              description='Changed by agent'))
            ui.wait_until(
                lambda: desc.task_wgt.get_value() == 'Changed by agent',
                message="An outside change to the text isn't shown")
            ui.click_widget(desc.task_wgt)
            _tasks._await(ui, mgr.update_item(task_id,
                                              description='Second change'))
            time.sleep(0.5)
            assert ui.run_on_main(desc.task_wgt.get_value) == (
                'Changed by agent'), "A change replaced the text being typed"
            assert _config(task_id)['task'] == 'Second change'
    finally:
        ui.dismiss_modals()
        _tasks._delete_tasks(ui)


def test_task_chat(main, ui):
    page, tree = _open(main, ui)
    feature = f'{PAGE}/Task chat'
    globals_ = _page_globals(page)
    try:
        task_id = _add(ui, 'ZZ_chat', task='Say hi',
                       config=_tasks._agent_config())
        _select(ui, tree, task_id, 'ZZ_chat')
        chat = tree.config_widget.chat
        inputs = chat.input_widget

        def shown(widget):
            return ui.run_on_main(widget.isVisible)

        with ui.feature(f'{feature}/empty chat'):
            ui.wait_until(lambda: chat.is_minimal is True,
                          message="An empty task chat isn't minimal")
            assert (shown(inputs.message_text), shown(inputs.btn_new_chat),
                    shown(inputs.btn_worktree), shown(inputs.send_button)) == (
                False, False, False, True)

        with ui.feature(f'{feature}/run'):
            ui.click_widget(inputs.send_button)

            def finished():
                chats = _chats(task_id)
                return (chats and len(_messages(chats[-1])) >= 2
                        and not system.manager.runs.is_running(chats[-1]))
            ui.wait_until(finished, timeout=30,
                          message="Running the task didn't finish")
            first = _chats(task_id)[-1]
            assert _messages(first)[:2] == [
                ('user', 'Say hi'), ('assistant', _tasks.DUMMY)]
            ui.wait_until(lambda: chat.is_minimal is False
                          and inputs.btn_new_chat.isVisible(),
                          message="The chat didn't show its messages")

        with ui.feature(feature):
            desc = tree.config_widget.description
            assert ui.run_on_main(lambda: (
                chat.workflow.context_id,
                chat.mapToGlobal(QPoint(0, 0)).y()
                > desc.mapToGlobal(QPoint(0, 0)).y(),
            )) == (_chats(task_id)[-1], True), (
                "The task's latest chat isn't shown below its text")

        with ui.feature(f'{feature}/new chat'):
            ui.click_widget(inputs.btn_new_chat)
            ui.wait_until(lambda: len(_chats(task_id)) == 2,
                          message="New chat didn't add a chat")
            ui.wait_until(
                lambda: chat.workflow.context_id == _chats(task_id)[-1]
                and chat.is_minimal is True,
                message="The new, empty chat isn't shown")

        with ui.feature(f'{feature}/title is the task name'):
            title = chat.workflow_settings.header_widget.context_bar \
                .title_label
            ui.click_widget(title)
            ui.hotkey('ctrl', 'a')
            ui.type_text('ZZ_chat_title')
            ui.wait_until(lambda: sql.get_scalar(
                "SELECT name FROM tasks WHERE id = ?", (task_id,))
                == 'ZZ_chat_title', message="The title didn't rename it")
            ui.wait_until(lambda: tree.tree.currentItem().text(0)
                          == 'ZZ_chat_title',
                          message="The tree shows the old name")

        with ui.feature(f'{feature}/run needs a project for a worktree'):
            errors = []
            ui.click_widget(tree.config_widget.description.new_worktree_wgt)
            ui.wait_until(lambda: _config(task_id).get('new_worktree') is True,
                          message="New Worktree wasn't turned on")
            original = globals_['display_message']
            globals_['display_message'] = (
                lambda message='', *a, **k: errors.append(message))
            try:
                ui.click_widget(inputs.send_button)
                ui.wait_until(lambda: errors, message="No error was shown")
            finally:
                globals_['display_message'] = original
            assert errors[0].startswith('Could not create the worktree'), errors
            time.sleep(0.5)
            assert _messages(_chats(task_id)[-1]) == [], "The task ran"
    finally:
        ui.dismiss_modals()
        _tasks._delete_tasks(ui)


def test_task_worktree(main, ui):
    if not shutil.which('git'):
        raise SkipTest("git isn't installed")
    page, tree = _open(main, ui)
    mgr = _tasks._mgr()
    feature = f'{PAGE}/Task chat/worktree menu'
    repo = tempfile.mkdtemp()
    try:
        for args in (['init', '-q'],
                     ['-c', 'user.name=t', '-c', 'user.email=t@t', 'commit',
                      '-q', '--allow-empty', '-m', 'init']):
            subprocess.run(['git', *args], cwd=repo, check=True,
                           capture_output=True)
        task_id = _add(ui, 'ZZ_worktree_menu', task='x',
                       config=_tasks._agent_config())
        chat_id, _ = mgr.prepare_context(task_id)
        sql.execute("UPDATE contexts SET cwd = ? WHERE id = ?", (repo, chat_id))
        _tasks._await(ui, worktrees.create(chat_id, repo,
                                           f'task-{task_id}-{chat_id}'))
        worktree = worktrees.get(chat_id)
        _select(ui, tree, task_id, 'ZZ_worktree_menu')
        inputs = tree.config_widget.chat.input_widget

        def open_menu():
            ui.click_widget(inputs.btn_worktree)
            menu = ui.wait_until(QApplication.activePopupWidget,
                                 message="The worktree menu didn't open")
            return ui.run_on_main(lambda: [
                (a.text(), a.isEnabled()) for a in menu.actions()
                if a.text()])

        with ui.feature(feature):
            ui.wait_until(inputs.btn_worktree.isVisible,
                          message="The Worktree button isn't shown")
            assert open_menu() == [
                (f"Branch: {worktree['branch']}", False),
                ('Apply Changes', True), ('Merge', True),
                ('Squash Merge', True), ('Remove', True),
            ]
            ui.dismiss_modals()

        with ui.feature(f'{feature}/remove'):
            open_menu()
            ui.choose_menu_action('Remove')
            ui.confirm(QMessageBox.No)
            time.sleep(0.5)
            assert worktrees.get(chat_id), "No removed the worktree"
            open_menu()
            ui.choose_menu_action('Remove')
            ui.confirm(QMessageBox.Yes)
            ui.wait_until(lambda: worktrees.get(chat_id) is None, timeout=10,
                          message="Remove didn't remove the worktree")
            assert not os.path.exists(worktree['path'])
            assert os.path.realpath(sql.get_scalar(
                "SELECT cwd FROM contexts WHERE id = ?", (chat_id,))) == (
                os.path.realpath(repo)), "The chat isn't back on the repo"
            ui.wait_until(lambda: not inputs.btn_worktree.isVisible(),
                          message="The Worktree button is still shown")
    finally:
        ui.dismiss_modals()
        _tasks._delete_tasks(ui)
        shutil.rmtree(repo, ignore_errors=True)


def _block_point(ui, fields, task_id, bottom=False):
    """The global point of a task's block in the diary, scrolled into
    view: its centre, or just above its bottom edge."""
    timeline = fields.timeline
    ui.wait_until(lambda: any(i == task_id for _, i in timeline._task_rects),
                  message="The task isn't in the diary")

    def point():
        rect = next(r for r, i in timeline._task_rects if i == task_id)
        y = rect.bottom() - 2 if bottom else rect.center().y()
        fields.scroll_area.ensureVisible(rect.center().x(), y, 10, 80)
        p = timeline.mapToGlobal(QPoint(rect.center().x(), y))
        return p.x(), p.y()
    return ui.run_on_main(point)


def _drag(ui, x, y, dy):
    ui.move_mouse(x, y)
    pyautogui.mouseDown(x, y)
    pyautogui.moveTo(x, y + dy, duration=0.5)
    pyautogui.mouseUp(x, y + dy)
    time.sleep(0.3 / TEST_INPUT_SPEED)


def test_calendar(main, ui):
    config = system.manager.config
    previous = config.get('system.timezone')
    ui.run_on_main(lambda: dict.__setitem__(config, 'system.timezone', 'UTC'))
    try:
        _exercise_calendar(main, ui)
    finally:
        if previous is None:
            ui.run_on_main(lambda: dict.pop(config, 'system.timezone', None))
        else:
            ui.run_on_main(lambda: dict.__setitem__(config, 'system.timezone', previous))
        ui.run_on_main(config.signals.changed.emit)


def _exercise_calendar(main, ui):
    today = datetime.now(timezone.utc).date()
    page, tree = _open(main, ui)
    mgr = _tasks._mgr()
    globals_ = _page_globals(page)
    calendar = page.calendar
    fields = page.widgets[0].widgets[1]
    daemons = system.manager.daemons
    started = 'tasks' not in daemons.running_daemons
    if started:
        ui.run_on_main(lambda: daemons.start_daemon('tasks'))
    hour = _tasks._far_hour()
    feature = f'{PAGE}/Calendar'
    try:
        task_id = _add(ui, 'ZZ_cal')
        other = _add(ui, 'ZZ_cal_other')
        ui.run_on_main(lambda: mgr.set_schedule(
            task_id, _tasks._daily(hour), f'Daily at {hour:02d}:00', 60))
        uuid = sql.get_scalar("SELECT uuid FROM tasks WHERE id = ?", (task_id,))
        daemon = ui.wait_until(lambda: daemons.running_daemons.get('tasks'),
                               message="The tasks daemon isn't running")
        ui.wait_until(
            lambda: daemon.task_configs.get(uuid, {}).get('rrule'),
            timeout=5, message="The daemon didn't load the task")
        ui.run_on_main(calendar.update_task_occurrences)

        with ui.feature(feature):
            ui.wait_until(lambda: uuid in calendar.task_occurrences.get(today, ()),
                          message="Today has no dot for a daily task")

        with ui.feature(f'{feature}/day diary'):
            view = ui.run_on_main(lambda: calendar.findChild(QTableView))
            ui.click_widget(view)

            def label_matches():
                day = calendar.selectedDate()
                return fields.label.text() == date(
                    day.year(), day.month(), day.day()).strftime(
                    '%d %B %Y, %A')
            ui.wait_until(label_matches, message="The diary isn't of the "
                                                 "selected day")
            ui.run_on_main(calendar.set_today)
            ui.press('right')
            tomorrow = today + timedelta(days=1)
            ui.wait_until(lambda: fields.label.text() == tomorrow.strftime(
                '%d %B %Y, %A'), message="Selecting tomorrow didn't show it")
            assert [t for t in fields.timeline.tasks if t['id'] == task_id] == [{
                'id': task_id, 'name': 'ZZ_cal', 'hour': hour, 'minute': 0,
                'duration': 60, 'time_expression': f'Daily at {hour:02d}:00',
            }], fields.timeline.tasks

        with ui.feature(f'{feature}/click a task'):
            _select(ui, tree, other, 'ZZ_cal_other')
            ui.click_coords(*_block_point(ui, fields, task_id))
            ui.wait_until(lambda: tree.get_selected_item_id() == task_id,
                          message="Clicking the task didn't select it")

        with ui.feature(f'{feature}/drag to move'):
            _drag(ui, *_block_point(ui, fields, task_id), 40)
            ui.wait_until(
                lambda: f'T{hour + 1:02d}0000Z' in _config(task_id)['rrule'],
                message="Dragging the task didn't move it an hour later")
            config = _config(task_id)
            assert (config['time_expression'], config['duration']) == (
                f'Daily at {hour + 1:02d}:00', 60), config
            ui.wait_until(lambda: any(
                t['id'] == task_id and t['hour'] == hour + 1
                for t in fields.timeline.tasks),
                message="The diary didn't show the new time")

        with ui.feature(f'{feature}/drag to resize'):
            _drag(ui, *_block_point(ui, fields, task_id, bottom=True), 40)
            ui.wait_until(lambda: _config(task_id).get('duration') == 120,
                          message="Dragging the bottom edge didn't make it "
                                  "two hours long")
            assert f'T{hour + 1:02d}0000Z' in _config(task_id)['rrule'], (
                "Resizing moved the task")

        add_task = f'{feature}/Add task on a day'
        dialog_cls = globals_['AddTaskDialog']
        yesterday = QDate(today).addDays(-1)

        with ui.feature(add_task):
            ui.run_on_main(lambda: calendar.setSelectedDate(yesterday))
            ui.click_widget(fields.add_btn)
            dialog = ui.wait_for_modal(dialog_cls)
            assert ui.run_on_main(lambda: (
                dialog.windowTitle(), dialog.name_edit.text(),
                dialog.recurrence_combo.currentText(),
                dialog.duration_spin.value(),
                dialog.time_edit.time().minute() % 5,
                dialog.time_edit.time().isValid(),
            )) == ('Add Task', '', 'Once', 60, 0, True), (
                "The dialog didn't open with its defaults")

        with ui.feature(f'{add_task}/OK disabled until named'):
            ok = ui.run_on_main(
                lambda: dialog.buttons.button(QDialogButtonBox.Ok))
            assert not ui.run_on_main(ok.isEnabled)
            ui.click_widget(dialog.name_edit)
            ui.type_text('ZZ_cal_new')
            ui.wait_until(ok.isEnabled, message="A name didn't enable OK")

        with ui.feature(f'{add_task}/create'):
            ui.click_widget(dialog.duration_spin)
            ui.press('up')
            ui.wait_until(lambda: dialog.duration_spin.value() == 75,
                          message="The duration didn't step up")
            name, chosen, repeat, duration = ui.run_on_main(dialog.get_values)
            assert (name, repeat, duration) == ('ZZ_cal_new', 'Once', 75)
            ui.click_widget(ok)
            new_id = ui.wait_until(lambda: _task_id('ZZ_cal_new'),
                                   message="OK didn't add the task")
            rrule, expression = globals_['build_rrule'](
                yesterday, chosen, 'Once')
            config = _config(new_id)
            assert (config['rrule'], config['time_expression'],
                    config['duration'], _status(new_id)) == (
                rrule, expression, 75, 'SCHEDULED'), config
            ui.wait_until(lambda: tree.get_selected_item_id() == new_id,
                          message="The new task isn't selected")

        with ui.feature(f'{add_task}/cancel'):
            before = sql.get_scalar("SELECT COUNT(*) FROM tasks")
            for widget in (view, fields.scroll_area.viewport()):
                ui.move_mouse(*ui.get_widget_coords(widget))
                pyautogui.rightClick()
                ui.choose_menu_action('Add task')
                dialog = ui.wait_for_modal(dialog_cls)
                ui.click_widget(dialog.buttons.button(
                    QDialogButtonBox.Cancel))
                ui.wait_until(lambda: not dialog.isVisible(),
                              message="Cancel didn't close the dialog")
            assert sql.get_scalar("SELECT COUNT(*) FROM tasks") == before
    finally:
        ui.dismiss_modals()
        _tasks._delete_tasks(ui)
        if started:
            ui.run_on_main(lambda: daemons.stop_daemon('tasks'))


def test_rrule_helpers(main, ui):
    page, _ = _open(main, ui)
    globals_ = _page_globals(page)
    build_rrule = globals_['build_rrule']
    extract = globals_['extract_time_from_rrule']
    day, at = QDate(2030, 1, 2), QTime(9, 30)

    with ui.feature(f'{PAGE}/Calendar/build_rrule()'):
        local = datetime(2030, 1, 2, 9, 30, tzinfo=globals_['task_zone']())
        start = local.astimezone(timezone.utc).strftime('DTSTART:%Y%m%dT%H%M%SZ\n')
        assert build_rrule(day, at, 'Once') == (
            f'{start}RRULE:FREQ=DAILY;COUNT=1', 'Once on 02 Jan 2030 at 09:30')
        for repeat in ('Daily', 'Weekly', 'Monthly', 'Yearly'):
            assert build_rrule(day, at, repeat) == (
                f'{start}RRULE:FREQ={repeat.upper()}', f'{repeat} at 09:30')

    with ui.feature(f'{PAGE}/Calendar/extract_time_from_rrule()'):
        assert extract(start + 'RRULE:FREQ=DAILY') == (9, 30)
        assert extract('RRULE:FREQ=DAILY') is None
        assert extract('') is None
