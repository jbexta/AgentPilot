from PySide6.QtCore import QSize
from PySide6.QtWidgets import QSizePolicy, QWidget

from gui import system
from gui.gui_utils.helpers import clear_layout
from gui.gui_utils.layouts import CVBoxLayout
from plugins.a2ui.utils.renderer import SurfaceView
from plugins.a2ui.utils.surface import build_surfaces, parse_messages, surface_id
from utils.helpers import set_module_type


@set_module_type(module_type='Bubbles')
class A2uiBubble(QWidget):
    """Renders a message of A2UI v1.0 messages as native widgets, one view
    per surface. A surface is locked once the user acts on it, or a later
    message shows it again."""
    bubble_bg_color = '#00000000'
    show_bubble = True
    llm_visible = False

    def __init__(self, parent, message):
        super().__init__(parent=parent)
        self.parent = parent
        self.text = ''
        self.messages = []
        self.views = {}
        self.collapsed = False
        self.layout = CVBoxLayout(self)
        self.layout.setSpacing(8)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.set_message(message)

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def set_message(self, message):
        self.msg_id = message.id
        self.member_id = message.member_id
        self.role = message.role
        self.log = message.log

    def setMarkdownText(self, text, display_text=None):
        self.text = text
        messages = parse_messages(text)
        if not messages or messages == self.messages:
            return
        self.messages = messages
        clear_layout(self.layout)
        self.views = {}
        for sid, surface in build_surfaces(messages).items():
            view = self.views[sid] = SurfaceView(self, surface)
            view.action.connect(lambda message, s=surface: system.manager.a2ui.submit(self, s, message))
            self.layout.addWidget(view)
        self.update_locks()

    def update_locks(self):
        history = self.parent.parent.workflow.message_history.messages if self.msg_id > 0 else []
        shown_later = {
            surface_id(m) for message in history
            if message.role == 'a2ui' and message.id > self.msg_id
            for m in parse_messages(message.content)
        }
        for sid, view in self.views.items():
            view.setEnabled(view.surface.action is None and sid not in shown_later)

    def append_text(self, text):
        self.setMarkdownText(self.text + text)

    def toPlainText(self):
        return self.text
