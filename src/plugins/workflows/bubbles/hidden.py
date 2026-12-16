from plugins.workflows.bubbles import MessageBubble


class HiddenBubble(MessageBubble):
    show_bubble = False
    llm_visible = False
