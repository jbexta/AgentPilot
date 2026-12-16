def Scaffolded_Test(self, main, ui):
    with ui.feature('GUI/Fields/Float'):
        ui.click_widget(self.inner_widget)
        ui.hotkey('ctrl', 'a')
        ui.type_text('1.5')
        ui.wait_until(lambda: self.parentWidget().config.get('test') == 1.5,
                      message="Typed number didn't reach the config")
