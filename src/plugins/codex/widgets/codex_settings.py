from plugins.workflows.widgets.acp_agent_settings import (
    AcpAgentSettings, AcpMessagesPage)
from utils.helpers import set_module_type


@set_module_type(module_type='Widgets')
class CodexSettings(AcpAgentSettings):
    class Page_Messages(AcpMessagesPage):
        schema = [
            {
                'text': 'Model',
                'key': 'codex_model',
                'type': 'combo',
                'query': """
                    SELECT name, model_id FROM (
                        SELECT 'Default' AS name, '' AS model_id, 0 AS grp
                        UNION ALL
                        SELECT m.name, json_extract(m.config, '$._model_name'), 1
                        FROM models m
                        JOIN apis a ON a.id = m.api_id
                        WHERE a.name = 'OpenAI' COLLATE NOCASE AND m.kind = 'CHAT'
                    )
                    ORDER BY grp, name""",
                'fetch_keys': ('name', 'model_id'),
                'default': '',
                'width': 200,
                'row_key': 0,
            },
            {
                'text': 'Effort',
                'type': ('minimal', 'low', 'medium', 'high', 'xhigh'),
                'default': 'medium',
                'width': 80,
                'has_toggle': True,
                'row_key': 0,
            },
            {
                'text': 'Approval',
                'key': 'approval_policy',
                'type': ('untrusted', 'on-request', 'never'),
                'default': 'on-request',
                'width': 100,
                'tooltip': 'When Codex asks before running a command.',
                'row_key': 1,
            },
            {
                'text': 'Sandbox',
                'key': 'sandbox',
                'type': ('read-only', 'workspace-write', 'danger-full-access'),
                'default': 'workspace-write',
                'width': 140,
                'row_key': 1,
            },
        ]

    chat_bar_page = Page_Messages
    chat_bar_keys = ('codex_model', 'approval_policy', 'effort')
