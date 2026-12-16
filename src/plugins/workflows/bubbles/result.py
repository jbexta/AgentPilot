from gui import system as gui_system
from utils.helpers import get_json_value, blend_hex_colors
from plugins.workflows.bubbles import MessageBubble


class ResultBubble(MessageBubble):
    bubble_text_color = '#ff818365'

    def get_colors(self):
        bg_color, text_color = super().get_colors()
        config_text_color = gui_system.manager.config.get('display.text_color', '#ffcacdd5')
        return bg_color, blend_hex_colors(config_text_color, text_color, 0.5)

    def set_message(self, message):
        super().set_message(message)
        self.enable_markdown = False

    def setMarkdownText(self, text):
        display_text = get_json_value(text, 'output', 'Error parsing result')
        super().setMarkdownText(text, display_text=display_text)