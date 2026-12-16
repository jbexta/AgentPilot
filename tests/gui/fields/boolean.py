def Scaffolded_Test(self, main, ui):
    with ui.feature('GUI/Fields/Boolean'):
        for checked in (True, False):
            ui.click_widget(self)
            ui.wait_until(
                lambda: self.parentWidget().config.get('test') is checked,
                message=f"Clicking didn't set the config to {checked}")
