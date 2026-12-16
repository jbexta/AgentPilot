# import shutil
# import tempfile
# from pathlib import Path
# from unittest import SkipTest
#
# from gui import system
# from plugins.workflows.managers.plans import PlansManager
# from plugins.workflows.members.base import acp_agents
# from utils import sql
# from utils.filesystem import get_application_path
#
# OTHER_AGENT = 'ZZOtherAgent'
# NAMES = ('ZZ Plan One', 'ZZ Row Plan', 'ZZ Moving Plan', 'zz_moving_plan',
#          'ZZ Whole Plan')
#
#
# def _temp_plans(ui, root):
#     """A plans manager keeping its files under ``root``, so the Plans
#     page's watchers never see them."""
#     cls = type('ZZPlans', (PlansManager,), {
#         'plans_dir': staticmethod(lambda agent: root / agent)})
#     return ui.run_on_main(lambda: cls(system.manager))
#
#
# def test_plans(main, ui):
#     agents = acp_agents()
#     if not agents:
#         raise SkipTest("No coding agent plugin is loaded")
#     agent = next(iter(agents))
#     tmp = Path(tempfile.mkdtemp())
#     plans = _temp_plans(ui, tmp)
#     try:
#         with ui.feature('Plugins/workflows/Managers/plans/plans_dir()'):
#             assert PlansManager.plans_dir('ZZNoAgent') == (
#                 Path(get_application_path()) / 'app_plans' / 'ZZNoAgent')
#             for name, cls in agents.items():
#                 if cls.plans_dir:
#                     assert PlansManager.plans_dir(name) == (
#                         Path.home() / cls.plans_dir), name
#
#         with ui.feature('Plugins/workflows/Managers/plans/write and read'):
#             assert plans.path_for('ZZ Plan One', f'PROJECT:4:{agent}') == (
#                 tmp / agent / 'zz-plan-one.md')
#             assert plans.path_for('!!!', agent) is None
#             plans.write('ZZ Plan One', agent, '# Plan')
#             assert plans.read('ZZ Plan One', agent) == '# Plan\n'
#             plans.write('ZZ Plan One', agent, 'Done\n')
#             assert plans.read('ZZ Plan One', agent) == 'Done\n'
#             plans.write('ZZ Plan One', agent, None)
#             assert plans.read('ZZ Plan One', agent) == ''
#             assert plans.read('ZZ Missing Plan', agent) == ''
#             plans.write('!!!', agent, 'x')
#             assert plans.read('!!!', agent) == ''
#             plans.path_for('ZZ Plan One', agent).unlink()
#
#         with ui.feature('Plugins/workflows/Managers/plans/add()'):
#             plan_id = ui.run_on_main(
#                 lambda: plans.add('ZZ Plan One', kind=agent))
#             path = plans.path_for('ZZ Plan One', agent)
#             assert path.is_file() and path.read_text() == '', (
#                 "Adding didn't create an empty plan file")
#
#         with ui.feature('Plugins/workflows/Managers/plans/exists()'):
#             assert plans.exists('zz plan one', agent), "File not found"
#             row_id = sql.execute(
#                 "INSERT INTO plans (name, kind) VALUES (?, ?)",
#                 ('ZZ Row Plan', f'PROJECT:4:{agent}'))
#             assert plans.exists('zz_row plan', agent), "Row not found"
#             assert not plans.exists('ZZ Row Plan', agent, exclude_id=row_id)
#             assert not plans.exists('ZZ Row Plan', OTHER_AGENT)
#
#         with ui.feature('Plugins/workflows/Managers/plans/list_files()'):
#             files = plans.list_files()
#             assert (agent, 'zz-plan-one') in files, files
#             assert (agent, 'zz-row-plan') not in files, files
#
#         with ui.feature('Plugins/workflows/Managers/plans/delete()'):
#             ui.run_on_main(lambda: plans.delete(plan_id))
#             assert not path.exists(), "Deleting kept the plan's file"
#             assert not sql.get_scalar(
#                 "SELECT COUNT(*) FROM plans WHERE id = ?", (plan_id,))
#
#         with ui.feature('Plugins/workflows/Managers/plans/move_orphans()'):
#             moving_id = ui.run_on_main(
#                 lambda: plans.add('ZZ Moving Plan', kind=agent))
#             plans.write('ZZ Moving Plan', agent, 'moving')
#             sql.execute("UPDATE plans SET kind = ? WHERE id = ?",
#                         (OTHER_AGENT, moving_id))
#             plans.move_orphans()
#             assert plans.read('ZZ Moving Plan', OTHER_AGENT) == 'moving\n'
#             assert not plans.path_for('ZZ Moving Plan', agent).exists()
#             sql.execute("INSERT INTO plans (name, kind) VALUES (?, ?)",
#                         ('zz_moving_plan', agent))
#             plans.write('zz_moving_plan', agent, 'kept')
#             plans.path_for('ZZ Moving Plan', OTHER_AGENT).unlink()
#             plans.move_orphans()
#             assert plans.read('zz_moving_plan', agent) == 'kept\n', (
#                 "A file still owned by its agent was moved")
#             assert not plans.path_for('ZZ Moving Plan', OTHER_AGENT).exists()
#
#         with ui.feature('Plugins/workflows/Managers/plans'):
#             project_kind = f'PROJECT:5:{agent}'
#             ui.run_on_main(lambda: plans.add('ZZ Whole Plan',
#                                              kind=project_kind))
#             path = tmp / agent / 'zz-whole-plan.md'
#             assert path.is_file(), f"No plan file at {path}"
#             plans.write('ZZ Whole Plan', project_kind, 'Steps')
#             assert plans.read('ZZ Whole Plan', agent) == 'Steps\n', (
#                 "The project plan isn't the agent's")
#             assert (agent, 'zz-whole-plan') in plans.list_files()
#     finally:
#         for name in NAMES:
#             sql.execute("DELETE FROM plans WHERE name = ?", (name,))
#         shutil.rmtree(tmp, ignore_errors=True)
#         ui.run_on_main(system.manager.plans.load)
