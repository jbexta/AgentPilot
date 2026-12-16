from PySide6.QtWidgets import QMenu, QPushButton

from utils import sql
from utils.helpers import set_module_type


class _StayOpenMenu(QMenu):
    def mouseReleaseEvent(self, event):
        action = self.activeAction()
        if action is None:
            return super().mouseReleaseEvent(event)
        action.trigger()


@set_module_type('Fields')
class MultiSelect(QPushButton):
    """A button naming the chosen items, its menu ticks any number of them.
    Items come from `items` ({value: text}) followed by `query` rows of (text, value)."""
    option_schema = []

    def __init__(self, parent, **kwargs):
        super().__init__(parent)
        self.parent = parent
        self.items = kwargs.get('items', {})
        self.query = kwargs.get('query')
        self.selected = []
        self.setMenu(_StayOpenMenu(self))
        self.menu().aboutToShow.connect(self.load_menu)
        self.update_text()

    def options(self):
        rows = sql.get_results(self.query) if self.query else []
        return {**self.items, **{value: text for text, value in rows}}

    def load_menu(self):
        self.menu().clear()
        for value, text in self.options().items():
            action = self.menu().addAction(text)
            action.setCheckable(True)
            action.setChecked(value in self.selected)
            action.toggled.connect(lambda checked, v=value: self.toggle(v, checked))

    def toggle(self, value, checked):
        self.selected = [v for v in self.selected if v != value] + [value] * checked
        self.update_text()
        self.parent.update_config()

    def update_text(self):
        options = self.options()
        self.setText(', '.join(options.get(v, v) for v in self.selected) or 'None')

    def get_value(self):
        return self.selected

    def set_value(self, value):
        self.selected = list(value or [])
        self.update_text()
