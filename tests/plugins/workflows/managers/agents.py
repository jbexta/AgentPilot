import json

from gui import system
from utils import sql

TEST_AGENT = 'ZZ_test_agent'
MANAGERS = ('agents', 'contacts', 'apis', 'models', 'providers', 'blocks',
            'tools', 'skills', 'venvs', 'voices', 'gens',  # 'plans',
            'environments', 'mcp_server')


def test_managers(main, ui):
    with ui.feature('Plugins/workflows/Managers'):
        missing = [n for n in MANAGERS if getattr(system.manager, n, None)
                   is None]
        assert not missing, f"Managers not loaded on startup: {missing}"
        ui.run_on_main(lambda: (system.manager.blocks.load(),
                                system.manager.tools.load()))
        names = sql.get_results("SELECT name FROM blocks", return_type='list')
        assert {n.replace('-', '_').replace(' ', '_') for n in names} == set(
            system.manager.blocks), "The blocks manager doesn't hold its rows"
        names = sql.get_results("SELECT name FROM tools", return_type='list')
        assert set(names) == set(system.manager.tools), (
            "The tools manager doesn't hold its rows")


def test_agents(main, ui):
    agents = system.manager.agents
    contact_id = None
    agent_id = None
    try:
        with ui.feature('Plugins/workflows/Managers/agents/add()'):
            agent_id = json.loads(
                ui.run_on_main(lambda: agents.add_item(TEST_AGENT)))['id']
            kind, config = sql.get_results(
                "SELECT kind, config FROM entities WHERE id = ?",
                (agent_id,), return_type='tuple')
            assert kind == 'AGENT', f"Agent stored as {kind!r}"
            assert json.loads(config)['name'] == TEST_AGENT, (
                f"Workflow isn't named after the agent: {config}")

        with ui.feature('Plugins/workflows/Managers/agents/scoped to agents'):
            contact_id = sql.execute(
                "INSERT INTO entities (name, kind, config) "
                "VALUES (?, 'CONTACT', '{}')", (TEST_AGENT,))
            listed = json.loads(ui.run_on_main(
                lambda: agents.list_items(search=TEST_AGENT)))
            assert [i['id'] for i in listed] == [agent_id], (
                f"Agents listed a contact: {listed}")
            try:
                ui.run_on_main(lambda: agents.get_item(contact_id))
            except ValueError:
                pass
            else:
                raise AssertionError("get_item returned a contact")

        with ui.feature('Plugins/workflows/Managers/agents'):
            uuid = sql.get_scalar("SELECT uuid FROM entities WHERE id = ?",
                                  (agent_id,))
            assert agents[uuid]['name'] == TEST_AGENT, (
                f"The agent's workflow wasn't loaded: {agents.get(uuid)}")
            item = json.loads(ui.run_on_main(lambda: agents.update_item(
                agent_id, config='{"zz_flag": 1}')))
            assert item['config'] == {'name': TEST_AGENT, 'zz_flag': 1}, (
                f"Updating lost the workflow config: {item}")
            ui.run_on_main(lambda: agents.delete_item(agent_id))
            listed = json.loads(ui.run_on_main(
                lambda: agents.list_items(search=TEST_AGENT)))
            assert listed == [], f"The deleted agent is listed: {listed}"
    finally:
        sql.execute("DELETE FROM entities WHERE name = ?", (TEST_AGENT,))
        ui.run_on_main(agents.load)
