import json

from gui import system
from plugins.workflows.widgets.agent_settings import AgentSettings
from utils import sql

F = 'Plugins/computer_use/Computer Use settings'
AUTO_BAKE = 'system.auto_bake'


def _find(config, key):
    """The value of ``key`` anywhere in a nested config, else None."""
    if isinstance(config, dict):
        if key in config:
            return config[key]
        children = config.values()
    elif isinstance(config, list):
        children = config
    else:
        return None
    for child in children:
        found = _find(child, key)
        if found is not None:
            return found
    return None


def _set_number(ui, field, text):
    ui.click_widget(field.inner_widget)
    ui.hotkey('ctrl', 'a')
    ui.type_text(text)


def test_computer_use_settings(main, ui):
    chat = main.main_pages.pages['chat']
    workflow_settings = chat.workflow_settings
    config = system.manager.config
    # Saving a chat can re-bake its linked entity into the source tree.
    had_auto_bake = AUTO_BAKE in config
    old_auto_bake = config.get(AUTO_BAKE)
    ui.run_on_main(lambda: config.__setitem__(AUTO_BAKE, False))
    opened = False
    try:
        ui.click_widget(main.main_pages.settings_sidebar.page_buttons['chat'])
        context_id = ui.wait_until(lambda: chat.workflow.context_id,
                                   message="The chat has no context")
        if not ui.run_on_main(workflow_settings.splitter.isVisible):
            ui.click_widget(workflow_settings.header_widget.btn_collapse)
            opened = True

        def agent_settings():
            widget = workflow_settings.member_config_widget.config_widget
            if isinstance(widget, AgentSettings) and widget.isVisible():
                return widget
            return None
        agent = ui.wait_until(agent_settings,
                              message="The chat's agent settings didn't show")
        settings = agent.pages['Computer Use']

        def saved(key):
            row = sql.get_scalar(
                "SELECT config FROM contexts WHERE id = ?", (context_id,))
            return _find(json.loads(row or '{}'), key)

        def check(key, value, what):
            full_key = f'computer_use.{key}'
            ui.wait_until(lambda: settings.config.get(full_key) == value,
                          message=f"{what} didn't reach the config")
            ui.wait_until(lambda: saved(full_key) == value, timeout=5,
                          message=f"{what} wasn't saved with the chat")

        with ui.feature(F):
            ui.click_tab(agent.content, 'Computer Use')
            ui.wait_until(lambda: agent.content.currentWidget() is settings,
                          message="The Computer Use tab didn't open")
            assert settings.conf_namespace == 'computer_use'

        with ui.feature(f'{F}/defaults'):
            values = ui.run_on_main(lambda: (
                settings.enabled_wgt.isChecked(),
                settings.grace_period_wgt.get_value(),
                settings.max_iterations_wgt.get_value(),
            ))
            assert values == (False, 3.0, 50), f"Defaults are {values}"

        with ui.feature(f'{F}/enabled'):
            ui.click_widget(settings.enabled_wgt)
            check('enabled', True, "Enabling")
            ui.click_widget(settings.enabled_wgt)
            check('enabled', False, "Disabling")

        with ui.feature(f'{F}/grace period'):
            field = settings.grace_period_wgt
            _set_number(ui, field, '4.5')
            check('grace_period', 4.5, "A grace period of 4.5")
            ui.press('up')
            check('grace_period', 5.0, "Stepping the grace period up")
            _set_number(ui, field, '15')
            value = ui.run_on_main(field.get_value)
            assert value <= 10, f"A grace period of {value} was accepted"
            check('grace_period', value, "The clamped grace period")
            _set_number(ui, field, '3')
            check('grace_period', 3.0, "Restoring the grace period")

        with ui.feature(f'{F}/max iterations'):
            field = settings.max_iterations_wgt
            _set_number(ui, field, '120')
            check('max_iterations', 120, "120 iterations")
            for text in ('500', '0'):
                _set_number(ui, field, text)
                value = ui.run_on_main(field.get_value)
                assert 1 <= value <= 200, f"{value} iterations was accepted"
            _set_number(ui, field, '50')
            check('max_iterations', 50, "Restoring the iterations")
    finally:
        if opened:
            ui.click_widget(workflow_settings.header_widget.btn_collapse)
        if had_auto_bake:
            ui.run_on_main(
                lambda: config.__setitem__(AUTO_BAKE, old_auto_bake))
        else:
            ui.run_on_main(lambda: config.__delitem__(AUTO_BAKE))
