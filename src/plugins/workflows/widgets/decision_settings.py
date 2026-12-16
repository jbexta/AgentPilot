from gui.widgets.config_fields import ConfigFields
from gui.widgets.config_joined import ConfigJoined
from gui.widgets.config_json_tree import ConfigJsonTree
from utils.helpers import set_module_type


@set_module_type(module_type='Widgets')
class DecisionSettings(ConfigJoined):
    def __init__(self, parent):
        super().__init__(parent=parent)
        self.widgets = [
            self.DecisionFields(self),
            self.DecisionQuestions(self),
        ]

    class DecisionFields(ConfigFields):
        def __init__(self, parent):
            super().__init__(parent=parent)
            self.schema = [
                {
                    'text': 'Model',
                    'type': 'model',
                    'model_kind': 'DECISION',
                    'label_position': None,
                    'default': '',
                },
            ]

    class DecisionQuestions(ConfigJsonTree):
        def __init__(self, parent):
            super().__init__(
                parent=parent,
                add_item_options={'title': 'NA', 'prompt': 'NA'},
                del_item_options={'title': 'NA', 'prompt': 'NA'},
            )
            self.conf_namespace = 'questions'
            self.schema = [
                {
                    'text': 'Tag',
                    'type': str,
                    'width': 80,
                    'default': '',
                    'tooltip': 'Reference the answer from other members as output.[tag]',
                },
                {
                    'text': 'Type',
                    'type': ('Choice', 'Yes/No', 'Score'),
                    'width': 80,
                    'default': 'Choice',
                },
                {
                    'text': 'Instructions',
                    'type': str,
                    'stretch': True,
                    'multiline': True,
                    'default': '',
                },
                {
                    'text': 'Options',
                    'type': 'popup_list',
                    'width': 150,
                    'default': [],
                    'placeholder': 'Add options...',
                    'tooltip': 'Choice labels, or 2 to 10 Score levels from low to high',
                    'visibility_predicate': lambda row: row.get('type') != 'Yes/No',
                },
                {
                    'text': 'Route',
                    'type': bool,
                    'default': False,
                    'visibility_predicate': lambda row: row.get('type') != 'Score',
                    'tooltip': 'Connections from this member can branch on this question',
                },
            ]

        def refresh_visibility(self):
            super().refresh_visibility()
            defaulted = False
            for i in range(self.tree.topLevelItemCount()):
                item = self.tree.topLevelItem(i)
                options = self.tree.itemWidget(item, 3)
                if self._get_row_dict(item)['type'] == 'Score' and options and not options.get_value():
                    options.set_value(['low', 'medium', 'high'])
                    defaulted = True
            if defaulted:
                self.update_config()
