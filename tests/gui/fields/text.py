def Scaffolded_Test(self, main, ui):
    with ui.feature('GUI/Fields/Text'):
        ui.click_widget(self.widget)
        ui.type_text('hello')
        ui.wait_until(lambda: self.parent.config.get('test') == 'hello',
                      message="Typed text didn't reach the config")
