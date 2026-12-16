import time


def Scaffolded_Test(self, main, ui):
    """Toggle fields that drive other widgets and restore them."""
    run_on_main = ui.run_on_main

    fields = self.widgets[1].pages['Workflows']

    def config_value(key):
        return run_on_main(lambda: fields.get_config().get(key))

    # Auto title shows/hides its dependent model + prompt fields
    with ui.feature('GUI/Pages/System/auto title toggle'):
        toggle = fields.auto_title_model_tgl
        orig_auto_title = run_on_main(toggle.isChecked)
        for _ in range(2):
            ui.click_widget(toggle)
            time.sleep(0.3)
            checked = run_on_main(toggle.isChecked)
            for dep in ('auto_title_model_wgt', 'auto_title_prompt_wgt'):
                hidden = run_on_main(getattr(fields, dep).isHidden)
                assert hidden != checked, (
                    f"{dep} visibility doesn't follow auto_title={checked}"
                )
            has_key = config_value('system.auto_title_model') is not None
            assert has_key == checked, (
                "auto title toggle didn't propagate to config"
            )
        assert run_on_main(toggle.isChecked) == orig_auto_title

    # has_toggle fields drop their key from config when unchecked
    with ui.feature('GUI/Pages/System/auto run toggles'):
        for key in ('auto_run_tools', 'auto_run_code'):
            toggle = getattr(fields, f'{key}_tgl')
            widget = getattr(fields, f'{key}_wgt')
            orig_checked = run_on_main(toggle.isChecked)
            for _ in range(2):
                ui.click_widget(toggle)
                time.sleep(0.3)
                checked = run_on_main(toggle.isChecked)
                assert run_on_main(widget.isHidden) != checked, (
                    f"{key} field visibility doesn't follow its toggle"
                )
                has_key = config_value(f'system.{key}') is not None
                assert has_key == checked, (
                    f"{key} config presence doesn't follow its toggle"
                )
            assert run_on_main(toggle.isChecked) == orig_checked
