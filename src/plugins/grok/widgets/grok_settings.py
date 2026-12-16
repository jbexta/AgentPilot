from plugins.workflows.widgets.acp_agent_settings import (
    AcpAgentSettings, AcpMessagesPage)
from utils.helpers import set_module_type


@set_module_type(module_type='Widgets')
class GrokSettings(AcpAgentSettings):
    class Page_Messages(AcpMessagesPage):
        schema = [
            {
                'text': 'Model',
                'key': 'grok_model',
                'type': str,
                'default': '',
                'width': 160,
                'tooltip': "Empty uses your Grok default.",
                'row_key': 0,
            },
            {
                'text': 'Effort',
                'type': ('low', 'medium', 'high', 'xhigh'),
                'default': 'high',
                'width': 80,
                'has_toggle': True,
                'row_key': 0,
            },
        ]

    chat_bar_page = Page_Messages
    chat_bar_keys = ('grok_model', 'effort')
