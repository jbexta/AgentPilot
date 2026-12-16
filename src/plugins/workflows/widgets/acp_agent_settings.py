from gui.widgets.config_fields import ConfigFields
from gui.widgets.config_joined import ConfigJoined
from gui.widgets.config_tabs import ConfigTabs
from plugins.workflows.widgets.agent_tools import AgentTools
from utils.helpers import set_module_type

SYSTEM_MESSAGE_FIELD = {
    'text': 'System message',
    'key': 'sys_msg',
    'type': str,
    'num_lines': 12,
    'default': '',
    'stretch_x': True,
    'stretch_y': True,
    'wrap_text': True,
    'highlighter': 'xml',
    'fold_mode': 'xml',
    'format_blocks': True,
    'label_position': None,
}


class AcpMessagesPage(ConfigFields):
    """The Messages tab of a coding agent member, with the fields of its
    class ``schema`` then the system message."""
    schema = []

    def __init__(self, parent):
        super().__init__(parent=parent)
        self.conf_namespace = 'chat'
        self.schema = [dict(f) for f in self.__class__.schema + [SYSTEM_MESSAGE_FIELD]]


@set_module_type(module_type='Widgets')
class AcpAgentSettings(ConfigJoined):
    """The settings of a coding agent member. Subclasses give their
    Messages tab in ``Page_Messages``."""
    Page_Messages = AcpMessagesPage

    def __init__(self, parent):
        super().__init__(parent=parent, layout_type='vertical')
        self.widgets = [
            self.Working_Dir(parent=self),
            self.Options(parent=self),
            self.Settings_Tabs(parent=self),
        ]

    class Working_Dir(ConfigFields):
        def __init__(self, parent):
            super().__init__(parent=parent)
            self.schema = [
                {
                    'text': 'Working dir',
                    'key': 'working_dir',
                    'type': 'file_picker',
                    'mode': 'directory',
                    'default': '{{ cwd }}',
                    'stretch_x': True,
                    'tooltip': '{{ cwd }} is the working dir of the '
                               "chat's project.",
                },
            ]

    class Options(ConfigFields):
        def __init__(self, parent):
            super().__init__(parent=parent)
            self.conf_namespace = 'chat'
            self.schema = [
                {
                    'text': 'Use subscription login',
                    'key': 'force_subscription',
                    'type': bool,
                    'default': True,
                    'tooltip': 'Ignore API keys and bill your '
                               'subscription login instead.',
                    'row_key': 0,
                },
                {
                    'text': 'Share session',
                    'key': 'share_session',
                    'type': bool,
                    'default': False,
                    'tooltip': 'Use the same session as the chat\'s other '
                               'members of this agent that share theirs. '
                               'They need the same working dir.',
                    'row_key': 0,
                },
            ]

    class Settings_Tabs(ConfigTabs):
        stretch = 1

        def __init__(self, parent):
            super().__init__(parent=parent)
            self.pages = {
                'Messages': parent.Page_Messages(parent=self),
                'Tools': AgentTools(parent=self),
            }
