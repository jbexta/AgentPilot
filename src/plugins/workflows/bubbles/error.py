import re

import qasync
from PySide6.QtWidgets import QPushButton, QWidget

from gui.gui_utils.layouts import CHBoxLayout
from plugins.workflows.bubbles import MessageBubble
from plugins.workflows.utils.git import git
from utils.helpers import display_message, message_extension


class ErrorBubble(MessageBubble):
    bubble_bg_color = '#2d1e1e'
    bubble_text_color = '#ffe08a8a'
    llm_visible = False

    @message_extension('init_vcs_bar')
    class InitVcsBar(QWidget):
        """Initialize VCS button, shown under a 'not a git repository' error."""
        def __init__(self, parent):
            super().__init__(parent)
            match = re.match(r'(.+) is not a git repository\.', parent.message.content or '')
            self.path = match and match.group(1)
            self.layout = CHBoxLayout(self)
            btn_init = QPushButton('Initialize VCS', self)
            btn_init.clicked.connect(self.init_vcs)
            self.layout.addWidget(btn_init)
            self.layout.addStretch(1)
            self.setVisible(bool(self.path))

        @qasync.asyncSlot()
        async def init_vcs(self):
            try:
                await git(self.path, 'init')
            except (RuntimeError, ValueError, OSError) as e:
                display_message(str(e), 'Error')
                return
            self.hide()
