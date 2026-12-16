from gui import system as gui_system
from plugins.workflows.bubbles import MessageBubble
from utils.helpers import blend_hex_colors


class AssistantBubble(MessageBubble):
    bubble_text_color = '#ffb2bbcf'
    bubble_bg_opacity = 0.07

    def get_colors(self):
        text_color = gui_system.manager.config.get('display.text_color', '#ffcacdd5')
        accent_color = gui_system.manager.config.get('display.accent_color_1', '#ff438bb9')
        return text_color, blend_hex_colors(text_color, accent_color, 0.5)
