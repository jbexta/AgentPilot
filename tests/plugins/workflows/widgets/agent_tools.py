from gui.tests import _load_mirror, scratch_window

_agent = _load_mirror('plugins.workflows.widgets.agent_settings')


def test_agent_tools(main, ui):
    from plugins.workflows.widgets.agent_tools import AgentTools

    def build(window):
        tools = AgentTools(window)
        tools.load_config({})
        tools.build_schema()
        tools.load()
        return tools

    def data():
        return tools.config.get('custom_tools.data')
    with scratch_window(main, build) as tools:
        with ui.feature('Plugins/workflows/Member settings/Agent tools'):
            name = _agent._add_tool(ui, tools)
            ui.wait_until(lambda: len(data() or []) == 1,
                          message="Adding a tool didn't add it to the config")
            assert ui.tree_names(tools.tree) == [name]
            _agent._add_tool(ui, tools)
            assert len(ui.run_on_main(data)) == 1, "Adding the same tool twice added it twice"
            ui.run_on_main(lambda: tools.tree.setCurrentItem(tools.tree.topLevelItem(0)))
            ui.click_widget(tools.tree_buttons.inner_widget.btn_delete)
            ui.wait_until(lambda: data() == [],
                          message="Deleting the tool didn't remove it from the config")
