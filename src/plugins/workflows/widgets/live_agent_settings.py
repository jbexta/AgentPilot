from gui.widgets.config_fields import ConfigFields
from plugins.workflows.managers.models import LIVE_MODELS
from plugins.workflows.members.conversation.live_agent import DELEGATE_PROMPT, DELEGATE_ROLES


class LiveAgentSettings(ConfigFields):
    def __init__(self, parent):
        super().__init__(parent=parent)
        self.conf_namespace = 'live'
        self.schema = [
            {
                'text': 'Model',
                'type': 'model',
                'model_kind': 'CHAT',
                'model_names': LIVE_MODELS,
                'popup_params': True,
                'width': 200,
                'default': '',
                'tooltip': 'A GPT-Live model. Voice, delegation and backend model are in its options.',
            },
            {
                'text': 'Delegate roles',
                'key': 'delegate_roles',
                'type': str,
                'width': 200,
                'default': DELEGATE_ROLES,
                'tooltip': 'Message roles of a delegate that the agent sees as it works',
            },
            {
                'text': 'Delegate prompt',
                'key': 'delegate_prompt',
                'type': str,
                'num_lines': 4,
                'default': DELEGATE_PROMPT,
                'stretch_x': True,
                'wrap_text': True,
                'label_position': 'top',
                'tooltip': 'Instructions sent to a delegate before the conversation transcript',
            },
            {
                'text': 'System message',
                'key': 'sys_msg',
                'type': str,
                'num_lines': 12,
                'default': '',
                'stretch_x': True,
                'stretch_y': True,
                'wrap_text': True,
                'label_position': 'top',
            },
        ]
