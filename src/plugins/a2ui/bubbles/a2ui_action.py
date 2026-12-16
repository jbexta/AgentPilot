import json

from plugins.a2ui.utils.surface import to_text
from plugins.workflows.bubbles import MessageBubble
from utils.helpers import set_module_type


@set_module_type(module_type='Bubbles')
class A2uiActionBubble(MessageBubble):
    """The user's action on an A2UI surface, sent to the agent as a message."""

    def setMarkdownText(self, text, display_text=None):
        if display_text is None:
            try:
                action = json.loads(text)['action']
                display_text = action.get('userMessage') or f"**{action['name']}**  " + ', '.join(
                    f'{key}: {to_text(value)}' for key, value in action.get('context', {}).items())
            except (ValueError, KeyError, TypeError):
                pass
        super().setMarkdownText(text, display_text=display_text)
