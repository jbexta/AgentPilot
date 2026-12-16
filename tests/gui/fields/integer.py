def Scaffolded_Test(self, main, ui):
    with ui.feature('GUI/Fields/Integer'):
        ui.click_widget(self.inner_widget)
        ui.hotkey('ctrl', 'a')
        ui.type_text('42')
        ui.wait_until(lambda: self.parent.config.get('test') == 42,
                      message="Typed number didn't reach the config")
