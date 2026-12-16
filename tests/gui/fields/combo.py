from gui.fields.combo import BaseCombo

SCHEMA = {'items': ('Alpha', 'Beta')}


def Scaffolded_Test(self, main, ui):
    if type(self) is not BaseCombo:
        return  # a subclass, with its own items

    def row_coords(row):
        view = self._filter_popup.list_view
        center = view.visualRect(view.model().index(row, 0)).center()
        point = view.viewport().mapToGlobal(center)
        return point.x(), point.y()

    with ui.feature('GUI/Fields/Combo'):
        assert self.get_value() == 'Alpha'
        ui.click_widget(self)
        ui.wait_until(lambda: self._filter_popup.isVisible(),
                      message="Clicking the combo didn't open its popup")
        ui.click_coords(*ui.run_on_main(lambda: row_coords(1)))
        ui.wait_until(lambda: self.parent.config.get('test') == 'Beta',
                      message="Picking an item didn't reach the config")
