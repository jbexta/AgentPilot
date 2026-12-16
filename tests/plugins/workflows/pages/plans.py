# import json
# import shutil
# import tempfile
# from contextlib import contextmanager
# from pathlib import Path
# from unittest import SkipTest
#
# from PySide6.QtCore import QPoint, Qt
# from PySide6.QtWidgets import QInputDialog, QMessageBox
#
# from gui import system
# from gui.tests import _load_mirror
# from plugins.workflows.members.base import acp_agents, agent_member_type
# from utils import sql
#
# h = _load_mirror('plugins.workflows.pages.__init__')
# PLAN = 'zz-plan'
# TWO = 'zz-plan-two'
# TAKEN = 'zz-plan-taken'
# GONE = 'zz-plan-gone'
# RENAMED = 'zz-plan-renamed'
#
#
# def test_plans(main, ui):
#     page = h.open_page(main, ui, 'plans')
#     with temp_plans_dirs(page, ui) as root:
#         agents = list(acp_agents())
#         agent = agents[0]
#         editor = page.config_widget.editor
#
#         with ui.feature('Plugins/workflows/Pages/Plans/new plan/file created'):
#             ui.run_on_main(lambda: page.tree.setCurrentItem(None))
#             h.add_item(page, ui, PLAN)
#             ui.wait_until(lambda: _row(PLAN), message="Add didn't add the plan")
#             assert _row(PLAN)[1] == agent, "The plan isn't the first agent's"
#             assert (root / agent / f'{PLAN}.md').read_text() == '', (
#                 "The plan's file wasn't created empty")
#             ui.wait_until(lambda: page.get_selected_item_id() == _row(PLAN)[0],
#                           message="The new plan isn't selected")
#
#         with ui.feature('Plugins/workflows/Pages/Plans/grouped by agent'):
#             assert ui.run_on_main(lambda: _group_of(page, PLAN)) == (
#                 agent, agent), "The plan isn't under its agent's group"
#
#         with ui.feature('Plugins/workflows/Pages/Plans/new plan/name taken'):
#             h.clear_notifications(main, ui)
#             h.add_item(page, ui, PLAN)
#             h.wait_notified(main, ui, f'{agent} already has one with that name.')
#             assert _count(PLAN) == 1, "A plan was added with a taken name"
#
#         with ui.feature('Plugins/workflows/Pages/Plans/new plan/cancel'):
#             before = _count()
#             ui.click_widget(page.tree_buttons.inner_widget.btn_add)
#             h.cancel_prompt(ui)
#             assert _count() == before, "Cancelling added a plan"
#
#         with ui.feature('Plugins/workflows/Pages/Plans/disk sync/new file'):
#             (root / agent / f'{TAKEN}.md').write_text('Hello from disk\n')
#             ui.wait_until(lambda: TAKEN in ui.tree_names(page.tree), timeout=5,
#                           message="A new plan file didn't appear in the tree")
#             assert _row(TAKEN)[1] == agent
#
#         with ui.feature('Plugins/workflows/Pages/Plans/disk sync/removed file'):
#             (root / agent / f'{GONE}.md').write_text('')
#             ui.wait_until(lambda: GONE in ui.tree_names(page.tree), timeout=5,
#                           message="A new plan file didn't appear in the tree")
#             (root / agent / f'{GONE}.md').unlink()
#             ui.wait_until(lambda: GONE not in ui.tree_names(page.tree),
#                           timeout=5, message="A deleted plan file is still listed")
#             assert _row(GONE) is None, "A deleted plan file kept its row"
#
#         with ui.feature('Plugins/workflows/Pages/Plans/new plan/selected agent'):
#             group = agents[-1]
#             if group != agent:
#                 (root / group / 'zz-plan-other.md').write_text('')
#                 ui.wait_until(lambda: group in ui.tree_names(page.tree),
#                               timeout=5, message=f"No {group} group shown")
#             h.select(page, ui, group if group != agent else TAKEN)
#             h.add_item(page, ui, TWO)
#             ui.wait_until(lambda: _row(TWO), message="Add didn't add the plan")
#             assert _row(TWO)[1] == group, (
#                 f"The plan wasn't added to the selected {group}")
#
#         with ui.feature('Plugins/workflows/Pages/Plans/editor'):
#             h.select(page, ui, TAKEN)
#             ui.wait_until(lambda: editor.data_wgt.get_value().strip()
#                           == 'Hello from disk', message="The file isn't shown")
#             h.type_into(ui, editor.data_wgt, '# ZZ plan')
#             ui.wait_until(
#                 lambda: (root / agent / f'{TAKEN}.md').read_text()
#                 == '# ZZ plan\n', timeout=5, message="Editing didn't save")
#
#         with ui.feature('Plugins/workflows/Pages/Plans/external edits'):
#             (root / agent / f'{TAKEN}.md').write_text('Edited outside\n')
#             ui.wait_until(lambda: editor.data_wgt.get_value().strip()
#                           == 'Edited outside', timeout=5,
#                           message="The editor didn't show the outside edit")
#
#         with ui.feature('Plugins/workflows/Pages/Plans'):
#             chat = page.config_widget.chat
#             ui.wait_until(lambda: editor.isVisible() and chat.isVisible(),
#                           message="The plan's editor and chat aren't shown")
#             assert ui.run_on_main(
#                 lambda: editor.mapToGlobal(QPoint()).y()
#                 < chat.mapToGlobal(QPoint()).y()), (
#                 "The plan's editor isn't above its chat")
#
#         with ui.feature('Plugins/workflows/Pages/Plans/plan chat'):
#             context_id = ui.wait_until(lambda: _plan_config(TAKEN).get(
#                 'chat_context_id'), message="The plan has no chat")
#             kind, config = sql.get_results(
#                 "SELECT kind, config FROM contexts WHERE id = ?",
#                 (context_id,), return_type='tuple')
#             member = json.loads(config)['members'][1]['config']
#             assert (kind, member['_TYPE'], member['working_dir']) == (
#                 'PLAN', agent_member_type(agent), str(root / agent)), (
#                 "The plan's chat isn't with its agent in its plans folder")
#             assert f'{TAKEN}.md' in member['chat.sys_msg']
#             chats = _count_contexts()
#             h.select(page, ui, PLAN)
#             h.select(page, ui, TAKEN)
#             assert _plan_config(TAKEN)['chat_context_id'] == context_id
#             assert _count_contexts() == chats, "Reselecting made a new chat"
#
#         with ui.feature('Plugins/workflows/Pages/Plans/chat rows'):
#             assert ui.run_on_main(lambda: [tuple(r) for r in page.context_rows(
#                 [context_id, context_id + 100000])]) == [
#                 (context_id, _row(TAKEN)[0])], "The chat isn't mapped to its plan"
#
#         with ui.feature('Plugins/workflows/Pages/Plans/not bakeable'):
#             menu = h.open_context_menu(page, ui, PLAN)
#             labels = h.menu_labels(ui, menu)
#             ui.press('esc')
#             assert 'Rename' in labels and 'Bake' not in labels, labels
#
#         with ui.feature('Plugins/workflows/Pages/Plans/rename/cancel'):
#             h.context_action(page, ui, PLAN, 'Rename')
#             h.cancel_prompt(ui)
#             assert _row(PLAN), "Cancelling renamed the plan"
#
#         with ui.feature('Plugins/workflows/Pages/Plans/rename/invalid name'):
#             h.clear_notifications(main, ui)
#             h.context_action(page, ui, PLAN, 'Rename')
#             h.answer_prompt(ui, '!!!', replace=True)
#             h.wait_notified(main, ui, 'Invalid filename')
#             dialog = ui.wait_for_modal(QInputDialog)
#             assert ui.run_on_main(dialog.textValue) == '!!!', (
#                 "The name wasn't asked again")
#             h.cancel_prompt(ui)
#             assert _row(PLAN), "An invalid name renamed the plan"
#
#         with ui.feature('Plugins/workflows/Pages/Plans/rename/name taken'):
#             h.clear_notifications(main, ui)
#             h.context_action(page, ui, PLAN, 'Rename')
#             h.answer_prompt(ui, TAKEN, replace=True)
#             h.wait_notified(main, ui, 'A plan with that name already exists.')
#             ui.wait_for_modal(QInputDialog)
#             h.cancel_prompt(ui)
#             assert _row(PLAN), "A taken name renamed the plan"
#
#         with ui.feature('Plugins/workflows/Pages/Plans/rename'):
#             h.context_action(page, ui, PLAN, 'Rename')
#             h.answer_prompt(ui, 'ZZ Plan Renamed', replace=True)
#             ui.wait_until(lambda: _row(RENAMED),
#                           message="Rename didn't save the name as a filename")
#             assert (root / agent / f'{RENAMED}.md').exists() and not (
#                 root / agent / f'{PLAN}.md').exists(), "The file wasn't renamed"
#
#         with ui.feature('Plugins/workflows/Pages/Plans/delete'):
#             h.select(page, ui, RENAMED)
#             ui.click_widget(page.tree_buttons.inner_widget.btn_delete)
#             ui.confirm(QMessageBox.Yes)
#             ui.wait_until(lambda: _row(RENAMED) is None,
#                           message="Delete didn't delete the plan")
#             assert not (root / agent / f'{RENAMED}.md').exists(), (
#                 "Delete didn't remove the plan's file")
#
#
# def test_plans_move_to_another_agent(main, ui):
#     page = h.open_page(main, ui, 'plans')
#     with temp_plans_dirs(page, ui) as root:
#         agents = list(acp_agents())
#         if len(agents) < 2:
#             raise SkipTest('Fewer than two coding agent plugins are loaded')
#         source, target = agents[:2]
#         (root / source / f'{PLAN}.md').write_text('Moving\n')
#         ui.wait_until(lambda: _row(PLAN), timeout=5,
#                       message="The plan file didn't appear in the tree")
#         with ui.feature('Plugins/workflows/Pages/Plans/move to another agent'):
#             ui.run_on_main(lambda: page.move_item(_row(PLAN)[0], kind=target))
#             ui.wait_until(lambda: (root / target / f'{PLAN}.md').exists(),
#                           timeout=5, message="The file didn't move")
#             assert not (root / source / f'{PLAN}.md').exists()
#             assert (root / target / f'{PLAN}.md').read_text() == 'Moving\n'
#             assert _row(PLAN)[1] == target
#
#
# @contextmanager
# def temp_plans_dirs(page, ui):
#     """Point every agent's plans folder at a temp dir watched by the page,
#     so no real plan file is touched."""
#     agents = list(acp_agents())
#     if not agents:
#         raise SkipTest('No coding agent plugin is loaded')
#     mgr = system.manager.plans
#     root = Path(tempfile.mkdtemp(prefix='zz_plans_'))
#     mgr.plans_dir = lambda agent: root / agent
#     try:
#         for agent in agents:
#             (root / agent).mkdir()
#         ui.run_on_main(lambda: page._watcher.addPaths(
#             [str(root / agent) for agent in agents]))
#         ui.run_on_main(lambda: page._on_dir_changed(str(root)))
#         yield root
#     finally:
#         ui.dismiss_modals()
#         sql.execute("""
#             DELETE FROM contexts WHERE id IN (
#                 SELECT json_extract(config, '$.chat_context_id')
#                 FROM plans WHERE name LIKE 'zz-%')""")
#         sql.execute("DELETE FROM plans WHERE name LIKE 'zz-%'")
#         ui.run_on_main(lambda: _unwatch(page, root))
#         del mgr.plans_dir
#         shutil.rmtree(root)
#         ui.run_on_main(lambda: page._on_dir_changed(str(root)))
#
#
# def _unwatch(page, root):
#     watcher = page._watcher
#     paths = [p for p in watcher.files() + watcher.directories()
#              if p.startswith(str(root))]
#     if paths:
#         watcher.removePaths(paths)
#
#
# def _group_of(page, name):
#     item = next(i for i in page.tree.findItems(
#         name, Qt.MatchExactly | Qt.MatchRecursive))
#     group = item.parent()
#     return (group.data(1, Qt.UserRole), group.text(0)) if group else None
#
#
# def _row(name):
#     """``(id, kind)`` of the plan ``name``."""
#     return sql.get_results("SELECT id, kind FROM plans WHERE name = ?",
#                            (name,), return_type='tuple')
#
#
# def _count(name=None):
#     if name is None:
#         return sql.get_scalar("SELECT COUNT(*) FROM plans")
#     return sql.get_scalar("SELECT COUNT(*) FROM plans WHERE name = ?", (name,))
#
#
# def _count_contexts():
#     return sql.get_scalar("SELECT COUNT(*) FROM contexts WHERE kind = 'PLAN'")
#
#
# def _plan_config(name):
#     return sql.get_scalar("SELECT config FROM plans WHERE name = ?", (name,),
#                           load_json=True) or {}
