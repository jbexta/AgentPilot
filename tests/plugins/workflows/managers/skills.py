import json
import shutil
import tempfile
from pathlib import Path

from gui import system
from plugins.workflows.managers.skills import SkillsManager
from plugins.workflows.members.base import acp_agents
from utils import sql

AGENT = 'ZZAgentA'
OTHER_AGENT = 'ZZAgentB'
NAMES = ('ZZ Skill One', 'ZZ Row Only', 'ZZ Moving', 'zz_moving',
         'ZZ Whole Skill')


def _temp_skills(ui, root):
    """A skills manager keeping its folders under ``root``, so the Skills
    page's watchers never see them."""
    cls = type('ZZSkills', (SkillsManager,), {
        'ROOT': property(lambda self: root)})
    return ui.run_on_main(lambda: cls(system.manager))


def _fake_agent(skills_dir):
    return type('ZZAgentMember', (), {'skills_dir': skills_dir})


def test_skills_files(main, ui):
    tmp = Path(tempfile.mkdtemp())
    skills = _temp_skills(ui, tmp / 'root')
    root = skills.ROOT
    try:
        with ui.feature(
                'Plugins/workflows/Managers/skills/disposable databases'):
            real_root = system.manager.skills.ROOT
            assert real_root.parent == Path(tempfile.gettempdir()), real_root
            assert Path(sql.get_db_path()).stem in real_root.name, real_root
            assert real_root.is_dir(), f"{real_root} wasn't created"
            ui.run_on_main(system.manager.skills.sync_to_disk)
            assert not system.manager.skills.MANIFEST_PATH.exists(), (
                "A disposable database wrote a mirrors manifest")

        with ui.feature('Plugins/workflows/Managers/skills/slugs'):
            for name, slug in (('My Skill_Name!!', 'my-skill-name'),
                               ('  --A  b-- ', 'a-b'), ('!!!', ''),
                               (None, '')):
                assert skills._slug(name) == slug, (name, skills._slug(name))
            assert skills.path_for('!!!', AGENT) is None
            assert skills.path_for('ZZ Skill One', f'PROJECT:3:{AGENT}') == (
                root / AGENT / 'skills' / 'zz-skill-one' / 'SKILL.md')

        with ui.feature('Plugins/workflows/Managers/skills/write and read'):
            skills.write('ZZ Skill One', AGENT, 'Does\nthings ', 'Body\n\n')
            path = skills.path_for('ZZ Skill One', AGENT)
            assert path.read_text() == (
                '---\nname: zz-skill-one\ndescription: Does things\n---\n\n'
                'Body\n'), path.read_text()
            assert skills.read('ZZ Skill One', AGENT) == (
                'Does things', 'Body\n')
            assert skills.read('ZZ Missing', AGENT) == ('', '')
            skills.write('!!!', AGENT, 'x', 'y')
            assert skills.read('!!!', AGENT) == ('', '')
            for text in ('no frontmatter', '---\nunterminated'):
                path.write_text(text)
                assert skills.read('ZZ Skill One', AGENT) == ('', text)
            shutil.rmtree(path.parent)

        with ui.feature('Plugins/workflows/Managers/skills/add()'):
            skill_id = ui.run_on_main(
                lambda: skills.add('ZZ Skill One', kind=AGENT))
            assert skills.path_for('ZZ Skill One', AGENT).is_file(), (
                "Adding didn't create a SKILL.md")
            assert skills.read('ZZ Skill One', AGENT) == ('', '')

        with ui.feature('Plugins/workflows/Managers/skills/exists()'):
            assert skills.exists('zz skill one', AGENT), "Folder not found"
            row_id = sql.execute(
                "INSERT INTO skills (name, kind) VALUES (?, ?)",
                ('ZZ Row Only', f'PROJECT:3:{AGENT}'))
            assert skills.exists('zz_row only', AGENT), "Row not found"
            assert not skills.exists('ZZ Row Only', AGENT, exclude_id=row_id)
            assert not skills.exists('ZZ Row Only', OTHER_AGENT)

        with ui.feature('Plugins/workflows/Managers/skills/list_files()'):
            assert skills.list_files() == [(AGENT, 'zz-skill-one')], (
                skills.list_files())

        with ui.feature('Plugins/workflows/Managers/skills/delete()'):
            folder = skills.path_for('ZZ Skill One', AGENT).parent
            ui.run_on_main(lambda: skills.delete(skill_id))
            assert not folder.exists(), "Deleting kept the skill's folder"
            assert not sql.get_scalar(
                "SELECT COUNT(*) FROM skills WHERE id = ?", (skill_id,))

        with ui.feature(
                'Plugins/workflows/Managers/skills/moved between agents'):
            moving_id = ui.run_on_main(
                lambda: skills.add('ZZ Moving', kind=AGENT))
            skills.write('ZZ Moving', AGENT, 'moved', 'body')
            sql.execute("UPDATE skills SET kind = ? WHERE id = ?",
                        (OTHER_AGENT, moving_id))
            ui.run_on_main(skills.sync_to_disk)
            assert skills.read('ZZ Moving', OTHER_AGENT) == (
                'moved', 'body\n'), "The folder didn't move to the new agent"
            assert not skills.path_for('ZZ Moving', AGENT).exists(), (
                "The folder was copied, not moved")
            sql.execute("INSERT INTO skills (name, kind) VALUES (?, ?)",
                        ('zz_moving', AGENT))
            skills.write('zz_moving', AGENT, 'kept', '')
            shutil.rmtree(skills.path_for('ZZ Moving', OTHER_AGENT).parent)
            ui.run_on_main(skills.sync_to_disk)
            assert skills.read('zz_moving', AGENT)[0] == 'kept', (
                "A folder still owned by its agent was moved")
            assert not skills.path_for('ZZ Moving', OTHER_AGENT).exists()

        with ui.feature('Plugins/workflows/Managers/skills'):
            project_kind = f'PROJECT:5:{AGENT}'
            ui.run_on_main(lambda: skills.add('ZZ Whole Skill',
                                              kind=project_kind))
            path = root / AGENT / 'skills' / 'zz-whole-skill' / 'SKILL.md'
            assert path.is_file(), f"No SKILL.md at {path}"
            skills.write('ZZ Whole Skill', project_kind, 'Whole', 'Text')
            assert skills.read('ZZ Whole Skill', AGENT) == (
                'Whole', 'Text\n'), "The project skill isn't the agent's"
            assert (AGENT, 'zz-whole-skill') in skills.list_files()
    finally:
        for name in NAMES:
            sql.execute("DELETE FROM skills WHERE name = ?", (name,))
        shutil.rmtree(tmp, ignore_errors=True)


def test_skills_mirrors(main, ui):
    tmp = Path(tempfile.mkdtemp())
    skills = _temp_skills(ui, tmp / 'root')
    try:
        project_id = sql.execute(
            "INSERT INTO projects (name, config) VALUES (?, ?)",
            ('ZZ_skills_project', json.dumps({'working_dir': str(tmp)})))
        bare_project = sql.execute(
            "INSERT INTO projects (name, config) VALUES (?, '{}')",
            ('ZZ_skills_bare',))

        with ui.feature('Plugins/workflows/Managers/skills/mirror_root_for()'):
            assert skills.mirror_root_for(AGENT, {}) is None, (
                "An agent that isn't loaded has a mirror")
            for agent, cls in acp_agents().items():
                if not cls.skills_dir:
                    assert skills.mirror_root_for(agent, {}) is None
                    continue
                assert skills.mirror_root_for(
                    agent, {'app_only': True}) is None
                assert skills.mirror_root_for(agent, {}) == (
                    Path.home() / cls.skills_dir)
                assert skills.mirror_root_for(
                    f'PROJECT:{project_id}:{agent}', {}) == (
                    tmp / cls.skills_dir)
                assert skills.mirror_root_for(
                    f'PROJECT:{bare_project}:{agent}', {}) is None

        with ui.feature('Plugins/workflows/Managers/skills/external_roots()'):
            roots = skills.external_roots({
                AGENT: _fake_agent('zzskills'),
                'ZZNoDir': _fake_agent(''),
            })
            assert roots[0] == (AGENT, Path.home() / 'zzskills'), roots
            assert (f'PROJECT:{project_id}:{AGENT}',
                    tmp / 'zzskills') in roots, roots
            assert not any(kind.endswith('ZZNoDir') for kind, _ in roots)
            assert not any(kind.startswith(f'PROJECT:{bare_project}:')
                           for kind, _ in roots), roots

        with ui.feature('Plugins/workflows/Managers/skills/adopting skills'):
            external = tmp / 'external'
            for slug, has_file in (('zz-found', True), ('zz-nofile', False),
                                   ('zz-mirror', True), ('zz-known', True)):
                (external / slug).mkdir(parents=True)
                if has_file:
                    (external / slug / 'SKILL.md').write_text(
                        f'---\nname: {slug}\ndescription: d\n---\n\nb\n')
            (external / 'notes.txt').write_text('not a skill')
            sql.execute("INSERT INTO skills (name, kind) VALUES (?, ?)",
                        ('zz-known', AGENT))
            skills._adopt_skills({AGENT: _fake_agent(str(external))},
                                 mirrors={str(external / 'zz-mirror')})
            adopted = sql.get_results(
                "SELECT name, kind FROM skills WHERE kind = ? ORDER BY name",
                (AGENT,))
            assert adopted == [('zz-found', AGENT), ('zz-known', AGENT)], (
                adopted)
            assert skills.read('zz-found', AGENT) == ('d', 'b\n'), (
                "The adopted skill wasn't copied in")
    finally:
        sql.execute("DELETE FROM skills WHERE kind = ?", (AGENT,))
        sql.execute("DELETE FROM projects WHERE name LIKE 'ZZ_skills_%'")
        shutil.rmtree(tmp, ignore_errors=True)
