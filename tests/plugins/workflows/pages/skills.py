import os
import shutil
import tempfile
from pathlib import Path
from unittest import SkipTest

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog, QMessageBox

from gui import system
from gui.tests import _load_mirror
from plugins.workflows.members.base import acp_agents
from utils import sql

h = _load_mirror('plugins.workflows.pages.__init__')
SKILL = 'zz-skill'
TWO = 'zz-skill-two'
DISK = 'zz-skill-disk'
GONE = 'zz-skill-gone'
RENAMED = 'zz-skill-renamed'


def test_skills(main, ui):
    mgr = system.manager.skills
    if not mgr._is_disposable_db():
        raise SkipTest("The skills folder is only temporary on a test database")
    agents = list(acp_agents())
    if not agents:
        raise SkipTest('No coding agent plugin is loaded')
    agent = agents[0]
    page = h.open_page(main, ui, 'skills')
    editor = page.config_widget
    try:
        _clean_up(ui, page)

        with ui.feature('Plugins/workflows/Pages/Skills/new skill/file created'):
            ui.run_on_main(lambda: page.tree.setCurrentItem(None))
            h.add_item(page, ui, SKILL)
            ui.wait_until(lambda: _row(SKILL), message="Add didn't add the skill")
            assert _row(SKILL)[1] == agent, "The skill isn't the first agent's"
            assert _skill_md(agent, SKILL).read_text().startswith(
                f'---\nname: {SKILL}\ndescription: \n---\n'), (
                "The skill's SKILL.md wasn't created with its name")
            ui.wait_until(lambda: page.get_selected_item_id() == _row(SKILL)[0],
                          message="The new skill isn't selected")

        with ui.feature('Plugins/workflows/Pages/Skills/new skill/name taken'):
            h.clear_notifications(main, ui)
            h.add_item(page, ui, SKILL)
            h.wait_notified(main, ui, f'{agent} already has one with that name.')
            assert _count(SKILL) == 1, "A skill was added with a taken name"

        with ui.feature('Plugins/workflows/Pages/Skills/new skill/no coding agents'):
            h.clear_notifications(main, ui)
            before = _count()
            tree_globals = type(page).selected_kind.__globals__
            tree_globals['acp_agents'] = lambda: {}
            try:
                h.add_item(page, ui, 'zz-skill-none')
                h.wait_notified(main, ui, 'Enable a coding agent plugin first.')
            finally:
                tree_globals['acp_agents'] = acp_agents
            assert _count() == before, "A skill was added without an agent"

        with ui.feature('Plugins/workflows/Pages/Skills/disk sync/new folder'):
            _drop_folder(mgr, agent, DISK, 'From disk', 'Disk body')
            ui.wait_until(lambda: DISK in ui.tree_names(page.tree), timeout=5,
                          message="A new skill folder didn't appear in the tree")
            assert _row(DISK)[1] == agent

        with ui.feature('Plugins/workflows/Pages/Skills/disk sync/removed folder'):
            _drop_folder(mgr, agent, GONE, '', '')
            ui.wait_until(lambda: GONE in ui.tree_names(page.tree), timeout=5,
                          message="A new skill folder didn't appear in the tree")
            shutil.rmtree(_skill_md(agent, GONE).parent)
            ui.wait_until(lambda: GONE not in ui.tree_names(page.tree),
                          timeout=5, message="A deleted skill is still listed")
            assert _row(GONE) is None, "A deleted skill folder kept its row"

        with ui.feature('Plugins/workflows/Pages/Skills/new skill/selected agent'):
            group = agents[-1]
            if group != agent:
                _drop_folder(mgr, group, 'zz-skill-other', '', '')
                ui.wait_until(lambda: group in ui.tree_names(page.tree),
                              timeout=5, message=f"No {group} group shown")
            h.select(page, ui, group if group != agent else DISK)
            h.add_item(page, ui, TWO)
            ui.wait_until(lambda: _row(TWO), message="Add didn't add the skill")
            assert _row(TWO)[1] == group, (
                f"The skill wasn't added to the selected {group}")

        with ui.feature('Plugins/workflows/Pages/Skills/editor'):
            h.select(page, ui, DISK)
            ui.wait_until(lambda: (
                editor.description_wgt.get_value().strip(),
                editor.data_wgt.get_value().strip(),
            ) == ('From disk', 'Disk body'), message="The file isn't shown")
            h.type_into(ui, editor.data_wgt, 'New body')
            ui.wait_until(lambda: mgr.read(DISK, agent)[1].strip() == 'New body',
                          timeout=5, message="Editing the content didn't save")

        with ui.feature('Plugins/workflows/Pages/Skills'):
            assert _skill_md(agent, DISK).parent.name == DISK, (
                "The skill isn't in its own folder")
            group = ui.run_on_main(lambda: next(i for i in page.tree.findItems(
                DISK, Qt.MatchExactly | Qt.MatchRecursive)).parent())
            assert group is not None and ui.run_on_main(
                lambda: group.text(0)) == agent, (
                "The skill isn't grouped under its agent")

        with ui.feature('Plugins/workflows/Pages/Skills/editor/description on one line'):
            h.type_into(ui, editor.description_wgt, 'line one')
            ui.press('enter')
            ui.type_text('line two')
            ui.wait_until(lambda: 'description: line one line two\n'
                          in _skill_md(agent, DISK).read_text(), timeout=5,
                          message="The description wasn't saved on one line")

        with ui.feature('Plugins/workflows/Pages/Skills/in-app only'):
            assert not ui.run_on_main(editor.app_only_wgt.isChecked)
            ui.click_widget(editor.app_only_wgt)
            ui.wait_until(lambda: _config(DISK).get('app_only') is True,
                          message="In-app only didn't save")
            ui.click_widget(editor.app_only_wgt)
            ui.wait_until(lambda: _config(DISK).get('app_only') is False,
                          message="Turning In-app only off didn't save")

        with ui.feature('Plugins/workflows/Pages/Skills/external edits'):
            mgr.write(DISK, agent, 'Outside description', 'Outside body')
            ui.wait_until(lambda: (
                editor.description_wgt.get_value().strip(),
                editor.data_wgt.get_value().strip(),
            ) == ('Outside description', 'Outside body'), timeout=5,
                message="The editor didn't show the outside edit")

        with ui.feature('Plugins/workflows/Pages/Skills/rename/invalid name'):
            h.clear_notifications(main, ui)
            h.context_action(page, ui, DISK, 'Rename')
            h.answer_prompt(ui, '!!!', replace=True)
            h.wait_notified(main, ui, 'Invalid filename')
            dialog = ui.wait_for_modal(QInputDialog)
            assert ui.run_on_main(dialog.textValue) == '!!!', (
                "The name wasn't asked again")
            h.cancel_prompt(ui)
            assert _row(DISK), "An invalid name renamed the skill"

        with ui.feature('Plugins/workflows/Pages/Skills/rename/name taken'):
            h.clear_notifications(main, ui)
            h.context_action(page, ui, DISK, 'Rename')
            h.answer_prompt(ui, SKILL, replace=True)
            h.wait_notified(main, ui, 'A skill with that name already exists.')
            ui.wait_for_modal(QInputDialog)
            h.cancel_prompt(ui)
            assert _row(DISK), "A taken name renamed the skill"

        with ui.feature('Plugins/workflows/Pages/Skills/rename'):
            h.context_action(page, ui, DISK, 'Rename')
            h.answer_prompt(ui, 'ZZ Skill Renamed', replace=True)
            ui.wait_until(lambda: _row(RENAMED), timeout=5,
                          message="Rename didn't save the name as a filename")
            text = _skill_md(agent, RENAMED).read_text()
            assert f'name: {RENAMED}\n' in text and 'Outside body' in text, (
                "The renamed SKILL.md lost its name or content")
            assert not _skill_md(agent, DISK).parent.exists(), (
                "The old folder is still there")

        with ui.feature('Plugins/workflows/Pages/Skills/delete'):
            h.select(page, ui, RENAMED)
            ui.click_widget(page.tree_buttons.inner_widget.btn_delete)
            ui.confirm(QMessageBox.Yes)
            ui.wait_until(lambda: _row(RENAMED) is None,
                          message="Delete didn't delete the skill")
            assert not _skill_md(agent, RENAMED).parent.exists(), (
                "Delete didn't remove the skill's folder")
    finally:
        _clean_up(ui, page)


def _drop_folder(mgr, agent, slug, description, body):
    """Move a new skill folder into the agent's skills folder in one step,
    as a terminal session would."""
    staging = Path(tempfile.mkdtemp(prefix='zz_skill_'))
    (staging / slug).mkdir()
    (staging / slug / 'SKILL.md').write_text(
        mgr._format(slug, description, body))
    mgr.skills_dir(agent).mkdir(parents=True, exist_ok=True)
    os.rename(staging / slug, mgr.skills_dir(agent) / slug)
    staging.rmdir()


def _skill_md(agent, slug):
    return system.manager.skills.skills_dir(agent) / slug / 'SKILL.md'


def _row(name):
    """``(id, kind)`` of the skill ``name``."""
    return sql.get_results("SELECT id, kind FROM skills WHERE name = ?",
                           (name,), return_type='tuple')


def _config(name):
    return sql.get_scalar("SELECT config FROM skills WHERE name = ?", (name,),
                          load_json=True) or {}


def _count(name=None):
    if name is None:
        return sql.get_scalar("SELECT COUNT(*) FROM skills")
    return sql.get_scalar("SELECT COUNT(*) FROM skills WHERE name = ?", (name,))


def _clean_up(ui, page):
    ui.dismiss_modals()
    mgr = system.manager.skills
    for agent in acp_agents():
        for folder in mgr.skills_dir(agent).glob('zz-skill*'):
            shutil.rmtree(folder)
    sql.execute("DELETE FROM skills WHERE name LIKE 'zz-skill%'")
    ui.run_on_main(page.load)
