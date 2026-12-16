import html
import json
import sys
import traceback

import qasync
from PySide6.QtCore import QEasingCurve, QObject, QPropertyAnimation, QTimer, Signal
from PySide6.QtGui import Qt
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QSizePolicy, QSystemTrayIcon, QVBoxLayout, QWidget

from gui import system
from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout


NOTIFICATION_WIDTH = 400
# icon name: (severity, glyph)
SEVERITIES = {
    'Information': ('info', 'ⓘ'),
    'Warning': ('warning', '⚠'),
    'Critical': ('error', '⊗'),
}


class NotificationWidget(QWidget):
    closed = Signal(QObject)

    def __init__(self, parent=None, icon='Information', color=None, fix_task=None):
        super().__init__(parent)
        self.fix_task = fix_task
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.main = parent.main
        icon_name = icon if isinstance(icon, str) else icon.name
        severity, glyph = SEVERITIES.get(icon_name, SEVERITIES['Critical'])

        # Create the main layout
        self.outer_layout = QVBoxLayout(self)
        self.outer_layout.setContentsMargins(0, 0, 0, 0)
        self.outer_layout.setSpacing(0)

        # Create the content container
        self.content = QFrame(self)
        self.content.setObjectName('notification')

        # Inner layout for the content
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(12, 10, 8, 10)
        self.content_layout.setSpacing(0)

        self.icon_label = QLabel(glyph)
        self.icon_label.setObjectName('notificationIcon')
        self.icon_label.setProperty('severity', severity)
        self.icon_label.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.icon_label.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        # a Notification member can pick its own icon color
        if color and color.startswith('#'):
            self.icon_label.setStyleSheet(f'color: {color};')

        # Create text label with proper wrapping
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.label.setOpenExternalLinks(True)
        self.label.setObjectName('notificationLabel')
        self.label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)

        self.close_button = QPushButton('✕')
        self.close_button.setObjectName('notificationClose')
        self.close_button.setFixedSize(20, 20)
        self.close_button.setToolTip('Close')
        self.close_button.clicked.connect(self.hide_animation)

        message_row = CHBoxLayout()
        message_row.setSpacing(8)
        message_row.addWidget(self.icon_label)
        message_row.addWidget(self.label, stretch=1)
        message_row.addWidget(self.close_button, alignment=Qt.AlignTop)
        self.content_layout.addLayout(message_row)

        self.fix_button = None
        if fix_task:
            self.content_layout.setSpacing(8)
            self.fix_button = QPushButton('Fix')
            self.fix_button.setObjectName('notificationAction')
            self.fix_button.setToolTip('Create a task for an agent to fix this error')
            self.fix_button.clicked.connect(self.on_fix_clicked)
            self.content_layout.addWidget(self.fix_button, alignment=Qt.AlignRight)

        # Add content to outer layout
        self.outer_layout.addWidget(self.content)

        # Set size policies
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.setMaximumWidth(NOTIFICATION_WIDTH)

        # Initialize with zero height
        self.content.setMinimumHeight(0)
        self.content.setMaximumHeight(0)

        # Setup timer for auto-hide
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide_animation)

        # Setup animation
        self.animation = QPropertyAnimation(self.content, b"maximumHeight")
        self.animation.setEasingCurve(QEasingCurve.InOutCubic)
        self.animation.finished.connect(self.on_animation_finished)

    def show_message(self, message, duration=5000):
        # Set the message
        self.label.setText(message)

        # Calculate proper size based on text
        self.label.adjustSize()
        # applies the stylesheet's icon font size before measuring it
        self.icon_label.ensurePolished()
        icon_size = self.icon_label.sizeHint()
        # less the margins, close button, spacing and icon
        text_width = min(self.label.sizeHint().width(),
                         NOTIFICATION_WIDTH - 56 - icon_size.width())

        # Calculate target height with margins
        target_height = max(self.label.heightForWidth(text_width), icon_size.height()) + 20  # Add some padding
        if self.fix_button:
            target_height += self.fix_button.sizeHint().height() + self.content_layout.spacing()

        # Reset animation and height
        self.animation.stop()
        self.content.setMaximumHeight(0)

        # Start show animation
        self.animation.setStartValue(0)
        self.animation.setEndValue(target_height)
        self.animation.setDuration(250)
        self.animation.start()

        if not self.main.isMinimized():
            # Start timer for auto-hide
            self.timer.start(duration)

    @qasync.asyncSlot()
    async def on_fix_clicked(self):
        self.fix_button.setEnabled(False)
        self.hide_animation()
        tasks = system.manager.tasks
        result = await tasks.add_item(**self.fix_task)
        task_id = json.loads(result)['id']
        await tasks.run_scheduled(task_id)

    def hide_animation(self):
        # Start hide animation
        current_height = self.content.height()
        self.animation.stop()
        self.animation.setStartValue(current_height)
        self.animation.setEndValue(0)
        self.animation.setDuration(250)
        self.animation.start()

    def on_animation_finished(self):
        if self.content.maximumHeight() == 0:
            self.hide()
            self.closed.emit(self)

    def enterEvent(self, event):
        self.timer.stop()
        event.accept()

    def leaveEvent(self, event):
        self.timer.start(3000)
        event.accept()


class NotificationManager(QWidget):
    def __init__(self, parent):
        super().__init__(parent=parent)
        self.main = parent
        self.setFixedWidth(NOTIFICATION_WIDTH)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)

        # Main layout for stacking notifications
        self.layout = CVBoxLayout(self)
        self.layout.setSpacing(6)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setAlignment(Qt.AlignTop)

        self.notifications = []

    def show_error(self, exc):
        """Show an uncaught exception, with a Fix button carrying its traceback."""
        details = ''.join(traceback.format_exception(exc))
        if any(n.fix_task and details in n.fix_task['description'] for n in self.notifications):
            return
        self.show_notification(
            message=str(exc) or type(exc).__name__,
            title=type(exc).__name__,
            icon='Critical',
            details=details,
        )

    def show_notification(self, message, title, icon='Information', color=None, duration=5000, details=None):
        is_minimized = self.main.isMinimized()
        if is_minimized:
            icon = getattr(QSystemTrayIcon, getattr(icon, 'name', icon), QSystemTrayIcon.Information)
            self.main.tray.showMessage(
                title,
                message,
                icon,
                duration  # duration in ms
            )
            # self.tray.showMessage(message, color)
            return

        fix_task = None
        icon_name = icon if isinstance(icon, str) else icon.name
        if icon_name in ('Warning', 'Critical') and getattr(system.manager, 'tasks', None):
            description = f'Fix the cause of this error popup.\n\n{title}: {message}'
            if details:
                description += f'\n\n{details}'
            elif sys.exc_info()[1] is not None:
                description += f'\n\n{traceback.format_exc()}'
            fix_task = {'name': f'Fix: {title}', 'description': description}

        # Create new notification
        notification = NotificationWidget(self, icon=icon, color=color, fix_task=fix_task)
        notification.closed.connect(self.remove_notification)

        # Add to layout
        self.layout.addWidget(notification)
        self.notifications.append(notification)

        # Display the notification
        notification.show_message(
            f'<div style="white-space: pre-wrap">{html.escape(message)}</div>' if details else message, duration)
        # self.setVisible(True)
        self.update_position()

        print(message)

    def remove_notification(self, notification):
        if notification in self.notifications:
            self.notifications.remove(notification)
            self.layout.removeWidget(notification)
            notification.deleteLater()

        # if not self.notifications:
        #     self.hide()
        # else:
        # if self.notifications:
        self.update_position()

    def update_position(self):
        # Position in top right corner of main window with padding
        # visible = self.notifications is not None and not self.main.isMinimized()
        # self.setVisible(visible)
        # if not visible:
        #     return
        self.move(self.main.x() + self.main.width() - self.width() - 90,
                 self.main.y() + 50)
        self.adjustSize()
