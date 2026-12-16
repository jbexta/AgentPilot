import asyncio
import html
import json
import os
import sys
from typing import Optional, List, Dict, Tuple, Any
from urllib.parse import quote

import qasync

from PySide6.QtWidgets import *
from PySide6.QtCore import QSize, QTimer, QRect, QEvent, QPropertyAnimation, QEasingCurve, QDateTime, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap, QIcon, Qt, QGuiApplication, QFont, QFontMetrics

from plugins.workflows.bubbles import MessageBubble, get_bubble_attr
from plugins.workflows.bubbles.agent_tool import build_diff_rows, DIFF_ADD_COLOR, DIFF_DEL_COLOR
from gui.gui_utils.helpers import colorize_pixmap, find_main, clear_layout, find_workflow_widget, safe_single_shot
from gui.gui_utils.custom_menu import CustomMenu
from gui.gui_utils.icon_button import IconButton
from gui.gui_utils.toggle_icon_button import ToggleIconButton
from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout

from gui import system

from utils.helpers import display_message_box, display_message, block_signals, \
    path_to_pixmap, apply_alpha_to_hex, set_module_type, try_parse_json
from plugins.workflows.utils.workflows import get_member_name_from_config, get_avatar_paths_from_config
from utils import sql
from utils.filesystem import get_application_path


@set_module_type(module_type='Widgets')
class MessageCollection(QWidget):
    page_size = 30  # visible bubbles loaded per page
    important_roles = {'user', 'assistant', 'question', 'image', 'audio', 'video', 'code', 'a2ui'}

    def __init__(self, parent):
        super().__init__(parent=parent)
        self.parent = parent
        self.layout = CVBoxLayout(self)
        # self.setMinimumHeight(100)
        # self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # self.workflow = workflow  # try to avoid passing workflow
        self.chat_bubbles: List[MessageContainer] = []
        self.groups: List[MessageGroup] = []
        self.subagent_groups: Dict[str, SubagentGroup] = {}  # by parent_tool_use_id
        self.last_member_bubbles: Dict[Tuple[str, str], MessageContainer] = {}
        self.loaded_from = 0  # index of the earliest loaded message
        self.last_shown_msg_id: Optional[int] = None
        self.scroll_anchor: Optional[int] = None  # from bottom, after a prepend

        self.temp_text_size = None

        self.chat_widget = QWidget(self)
        self.chat_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.chat_scroll_layout = CVBoxLayout(self.chat_widget)
        self.chat_scroll_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        bubble_spacing = system.manager.config.get('display.bubble_spacing', 5)
        self.chat_scroll_layout.setSpacing(bubble_spacing)
        # Add stretch to push messages to the top
        self.chat_scroll_layout.addStretch(1)
        self.top_spacer = QSpacerItem(0, 0)  # stands in for unloaded bubbles
        self.chat_scroll_layout.addSpacerItem(self.top_spacer)
        self.queued_bubbles = self.QueuedBubbles(self)
        self.chat_scroll_layout.addWidget(self.queued_bubbles)

        self.scroll_area = QScrollArea(self)
        # Scroll area should expand to fill all available space
        # self.scroll_area.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.scroll_area.setWidget(self.chat_widget)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.verticalScrollBar().rangeChanged.connect(self.maybe_scroll_to_end)
        self.scroll_area.verticalScrollBar().actionTriggered.connect(self.release_scroll_pos)
        self.coupled_scroll = True
        self.load_older_timer = QTimer(self, singleShot=True, timeout=self.load_older_bubbles)
        self.scroll_area.verticalScrollBar().valueChanged.connect(lambda: self.load_older_timer.start())
        self.scroll_area.verticalScrollBar().rangeChanged.connect(lambda: self.load_older_timer.start())

        # Add scroll area with stretch factor of 1 to make it expand
        self.layout.addWidget(self.scroll_area, 1)
        # Bubbles fit the viewport, which narrows when the scrollbar appears.
        self.scroll_area.viewport().installEventFilter(self)
        self.scroll_animation = QPropertyAnimation(self.scroll_area.verticalScrollBar(), b"value")
        self.last_scroll_max = 0
        self.sticky_header = StickyGroupHeader(self)
        self.scroll_area.verticalScrollBar().valueChanged.connect(self.sticky_header.refresh)
        self.scroll_area.verticalScrollBar().rangeChanged.connect(self.sticky_header.refresh)

        self.waiting_for_bar = self.WaitingForBar(self)
        self.layout.addWidget(self.waiting_for_bar)

        system.manager.runs.signals.changed.connect(self.group_bubbles)  # approvals

        self.scroll_to_end()

    def maybe_scroll_to_end(self):
        scroll_bar = self.scroll_area.verticalScrollBar()
        from_bottom = getattr(self.parent, 'restore_scroll_pos', None)
        was_at_bottom = (self.scroll_animation.state() == QPropertyAnimation.Running
                         or scroll_bar.value() >= self.last_scroll_max - 50)
        self.last_scroll_max = scroll_bar.maximum()
        if from_bottom is None:
            from_bottom = self.scroll_anchor
        self.scroll_anchor = None
        if from_bottom is not None and from_bottom <= scroll_bar.maximum():
            self.scroll_animation.stop()  # a stale animation would undo the pin
            scroll_bar.setValue(scroll_bar.maximum() - from_bottom)
            return
        if was_at_bottom or from_bottom is not None:
            self.scroll_animation.stop()
            scroll_bar.setValue(scroll_bar.maximum())

    def release_scroll_pos(self):
        """Stop holding the restored position once the user scrolls."""
        self.parent.restore_scroll_pos = None

    def scroll_to_end(self):
        self.release_scroll_pos()
        scroll_bar = self.scroll_area.verticalScrollBar()

        if self.scroll_animation.state() == QPropertyAnimation.Running:
            self.scroll_animation.stop()

        self.scroll_animation.setDuration(100)
        self.scroll_animation.setStartValue(scroll_bar.value())
        self.scroll_animation.setEndValue(scroll_bar.maximum())
        self.scroll_animation.setEasingCurve(QEasingCurve.Linear)
        self.scroll_animation.start()

    class WaitingForBar(QWidget):
        def __init__(self, parent: QWidget):
            super().__init__(parent)
            self.parent: MessageCollection = parent
            self.layout = CHBoxLayout(self)
            self.layout.setContentsMargins(0, 5, 0, 0)
            self.member_id: Optional[str] = None
            self.member_name_label = None

        def load(self):
            next_member = self.parent.workflow.next_expected_member()
            if not next_member:
                self.hide()
                return

            member_config = next_member.config if next_member else {}

            member_type = member_config.get('_TYPE', 'agent')
            member_name = get_member_name_from_config(member_config)
            if member_type == 'user':
                member_name = 'you'

            clear_layout(self.layout)

            self.member_id = next_member.member_id
            self.member_name_label = QLabel(text=f'Waiting for {member_name}')
            self.member_name_label.setProperty("class", "bubble-name-label")
            self.layout.addWidget(self.member_name_label)

            if member_type != 'user':
                self.play_button = IconButton(
                    parent=self,
                    icon_path=':/resources/icon-run-solid.png',
                    tooltip=f'Resume with {member_name}',
                    size=18,)
                self.play_button.clicked.connect(self.on_play_click)
                self.layout.addWidget(self.play_button)

            self.layout.addStretch(1)

        def on_play_click(self):
            self.parent.parent.on_send_message()

    class QueuedBubbles(QWidget):
        """The chat's queued messages, after its bubbles. Held ones move to
        the input when clicked, ones sent to a member are read-only."""
        def __init__(self, parent: QWidget):
            super().__init__(parent.chat_widget)
            self.parent: MessageCollection = parent
            self.layout = CVBoxLayout(self)
            self.layout.setSpacing(parent.chat_scroll_layout.spacing())
            self.hide()
            system.manager.runs.signals.item_updated.connect(self.on_queued)

        def on_queued(self, context_id):
            workflow = self.parent.workflow
            if workflow and workflow.context_id == context_id:
                self.load()

        def load(self):
            clear_layout(self.layout)
            pending, held = system.manager.runs.queued(self.parent.workflow.context_id)
            for i, text in enumerate(pending + held, start=-len(pending)):
                bubble = QLabel(text, self, textFormat=Qt.PlainText, wordWrap=True)
                bubble.setProperty('class', 'queued-bubble')
                self.layout.addWidget(bubble)
                if i < 0:
                    bubble.setToolTip('Sent, waiting for the agent to take it up')
                    continue
                bubble.setToolTip('Click to edit')
                bubble.setCursor(Qt.PointingHandCursor)
                bubble.mousePressEvent = lambda event, i=i: self.parent.parent.edit_queued(i)
            self.setVisible(bool(pending or held))

    @property
    def workflow(self):
        return getattr(self.parent, 'workflow', None)

    def load(self):
        self.clear_bubbles()
        self.refresh()
        self.refresh_waiting_bar()
        self.queued_bubbles.load()

    def refresh(self, block_autorun=False):  # todo block_autorun temp
        viewport = self.scroll_area.viewport()
        viewport.setUpdatesEnabled(False)
        safe_single_shot(0, lambda: viewport.setUpdatesEnabled(True))
        with self.workflow.message_history.thread_lock:
            # A run keeps writing through its own Workflow object's history; if
            # this widget was re-pointed at the context mid-run, its history is
            # a different instance, so pull any new rows before rendering.
            self.workflow.message_history.refresh_messages()
            messages = self.workflow.message_history.messages
            self.last_shown_msg_id = next((
                msg.id for msg in reversed(messages)
                if get_bubble_attr(msg.role, 'show_bubble', True) and self.is_bubble_shown(msg)
            ), None)
            if not self.chat_bubbles and not self.subagent_groups:
                self.loaded_from = len(messages)
                self.prepend_bubbles()
            # get scroll position
            scroll_bar = self.scroll_area.verticalScrollBar()
            scroll_pos = scroll_bar.value()

            # # iterate chat_bubbles backwards and find last msg_id that != -1
            last_container = None
            last_container_index = 0
            for i in range(len(self.chat_bubbles) - 1, -1, -1):
                if self.chat_bubbles[i].bubble.msg_id != -1:
                    last_container = self.chat_bubbles[i]
                    last_container_index = i
                    break

            last_bubble_msg_id = last_container.bubble.msg_id if last_container else 0

            proc_cnt = 0
            for msg in messages[self.loaded_from:]:
                if (msg.id <= last_bubble_msg_id or not get_bubble_attr(msg.role, 'show_bubble', True)
                        or self.add_subagent_message(msg)):
                    continue
                # if msg.member_id.count('.') > 0:
                #     continue
                # get next chat bubble after last_container, or None
                proc_cnt += 1
                if last_container_index + 1 + proc_cnt < len(self.chat_bubbles):
                    self.chat_bubbles[last_container_index + 1 + proc_cnt].load_message(msg)
                else:
                    self.insert_bubble(msg)

            # iterate chat_bubbles backwards and remove any that have id = -1
            for i in range(len(self.chat_bubbles) - 1, -1, -1):
                self.chat_bubbles[i].check_and_toggle_collapse_button()  # !! #
                if self.chat_bubbles[i].bubble.msg_id == -1:
                    bubble_container = self.chat_bubbles.pop(i)
                    self.chat_scroll_layout.removeWidget(bubble_container)
                    bubble_container.hide()
                    bubble_container.deleteLater()

            self.group_bubbles()

            # if last bubble is code then start timer
            if not block_autorun:
                self.start_autorun()

            # # Update layout
            self.chat_scroll_layout.update()
            self.updateGeometry()
            scroll_bar.setValue(scroll_pos)

            self.last_member_bubbles.clear()

            self.waiting_for_bar.load()
            if self.parent.__class__.__name__ == 'Page_Chat':
                self.parent.workflow_settings.header_widget.widgets[1].load()

    def prepend_bubbles(self):
        """Load the page of bubbles before the earliest loaded message."""
        messages = self.workflow.message_history.messages
        visible_count = 0
        while self.loaded_from > 0 and visible_count < self.page_size:
            self.loaded_from -= 1
            msg = messages[self.loaded_from]
            if not get_bubble_attr(msg.role, 'show_bubble', True) or self.add_subagent_message(msg, prepend=True):
                continue
            container = MessageContainer(self, message=msg)
            self.chat_bubbles.insert(0, container)
            self.chat_scroll_layout.insertWidget(2, container)  # after the spacer
            visible_count += not container.isHidden()
        self.update_top_spacer()
        if self.chat_bubbles and self.isHidden():
            self.parent.resize_for_context()

    def add_subagent_message(self, msg, prepend=False):
        """Add a subagent's message to its group, which sits at the
        subagent's first message. Returns whether it was a subagent's."""
        subagent_id = (msg.log or {}).get('parent_tool_use_id')
        if not subagent_id or not self.is_bubble_shown(msg):
            return bool(subagent_id)
        group = self.subagent_groups.get(subagent_id)
        if group is None:
            call = next((m for m in self.workflow.message_history.messages
                         if m.role == 'agent_tool' and subagent_id in m.content[:60]), None)
            data = try_parse_json(call.content)[1] if call else None
            title = data.get('input', {}).get('description', '') if isinstance(data, dict) else ''
            group = self.subagent_groups[subagent_id] = SubagentGroup(self, html.escape(title))
            if not prepend:  # after the latest earlier bubble or group
                earlier = [(c.bubble.msg_id, c.group or c) for c in self.chat_bubbles if 0 < c.bubble.msg_id < msg.id]
                earlier += [(g.messages[0].id, g) for g in self.subagent_groups.values() if g.messages]
                anchor = max(earlier, key=lambda e: e[0], default=(0, None))[1]
                self.chat_scroll_layout.insertWidget(self.chat_scroll_layout.indexOf(anchor) + 1 if anchor else 2, group)
        if prepend:
            self.chat_scroll_layout.removeWidget(group)
            self.chat_scroll_layout.insertWidget(2, group)  # after the spacer
        group.add(msg, prepend)
        return True

    def update_top_spacer(self):
        """Size the spacer to the estimated height of the unloaded bubbles,
        so the scrollbar spans the whole chat."""
        config = system.manager.config
        font = QFont(config.get('display.text_font', ''))
        font.setPixelSize(config.get('display.text_size', 15))
        metrics = QFontMetrics(font)
        text_width = self.scroll_area.viewport().width() - 80  # avatar, buttons
        chars_per_line = max(1, text_width // metrics.averageCharWidth())
        max_height = float('inf')
        if config.get('display.collapse_large_bubbles', True):
            max_height = config.get('display.collapse_ratio', 0.5) * find_main().height()

        show_role = {}
        height = 0
        for msg in self.workflow.message_history.messages[:self.loaded_from]:
            if msg.role not in show_role:
                show_role[msg.role] = get_bubble_attr(msg.role, 'show_bubble', True)
            if not (show_role[msg.role] and self.is_bubble_shown(msg)) or (msg.log or {}).get('parent_tool_use_id'):
                continue
            lines = sum(len(line) // chars_per_line + 1 for line in msg.content.split('\n'))
            bubble_height = lines * metrics.lineSpacing() + 12  # frame, margins
            height += min(bubble_height, max_height) + self.chat_scroll_layout.spacing()
        # Qt layouts can't place widgets beyond QLAYOUTSIZE_MAX (524287px)
        self.top_spacer.changeSize(0, min(int(height), 300_000))
        self.chat_scroll_layout.invalidate()

    def is_group(self):
        """Whether members with more than 2 names show bubbles"""
        options = self.workflow.config.get('options', {})
        names = lambda wf: set().union(*(
            names(m) if options.get('show_nested_bubbles') and m.config.get('_TYPE') == 'workflow'
            else {get_member_name_from_config(m.config)}
            for m in wf.get_members()
            if options.get('show_hidden_bubbles') or not m.config.get('group.hide_bubbles')))
        return len(names(self.workflow)) > 2

    def is_bubble_shown(self, message):
        """A single-member workflow is shown as its member, so its members'
        messages aren't nested and its own copy of their output is hidden.
        Errors are always shown."""
        if message.role == 'error':
            return True
        chain = [self.workflow]
        for local_id in message.member_id.split('.'):
            if getattr(chain[-1], '_lazy', False) and not chain[-1].members:
                chain[-1].load_members()
            chain.append(getattr(chain[-1], 'members', {}).get(local_id))
        *ancestors, member = chain[1:]
        is_workflow = lambda m: m is not None and m.config.get('_TYPE') == 'workflow'
        is_single = lambda m: is_workflow(m) and sum(c.config.get('_TYPE') != 'user' for c in m.members.values()) == 1
        options = self.workflow.config.get('options', {})
        show_nested = options.get('show_nested_bubbles', False)
        hidden = any(m and m.config.get('group.hide_bubbles') for m in chain[1:]) and not options.get('show_hidden_bubbles')
        nested = not show_nested and not all(map(is_single, ancestors))
        nested_copy = message.id != -1 and is_workflow(member) and (show_nested or is_single(member))
        return not (hidden or nested or nested_copy)

    def load_older_bubbles(self):
        """Prepend older bubbles when scrolled within a page of the loaded ones."""
        scroll_bar = self.scroll_area.verticalScrollBar()
        near_loaded = scroll_bar.value() <= self.top_spacer.sizeHint().height() + scroll_bar.pageStep()
        if self.loaded_from == 0 or not near_loaded:
            return
        viewport = self.scroll_area.viewport()
        viewport.setUpdatesEnabled(False)
        safe_single_shot(0, lambda: viewport.setUpdatesEnabled(True))
        self.scroll_anchor = scroll_bar.maximum() - scroll_bar.value()
        with self.workflow.message_history.thread_lock:
            self.prepend_bubbles()
            self.group_bubbles()

    def group_bubbles(self):
        """Fold each run of unimportant bubbles from one member into a
        collapsed group, once an important bubble follows it."""
        runs, pending, run = [], [], []
        for container in self.chat_bubbles:
            if not self.is_bubble_shown(container.message):
                continue
            if container.message.role in self.important_roles:
                runs += pending + [run]
                pending, run = [], []
            elif getattr(container.bubble, 'awaiting_approval', lambda: False)():
                pending.append(run)
                run = []
            else:
                if run and run[-1].member_id != container.member_id:
                    pending.append(run)
                    run = []
                run.append(container)
        wanted = [tuple(r) for r in runs if len(r) > 1]

        for group in list(self.groups):
            if tuple(group.containers) not in wanted:
                self.ungroup(group)
        grouped = {tuple(g.containers) for g in self.groups}
        for containers in wanted:
            if containers not in grouped:
                self.groups.append(MessageGroup(self, list(containers)))

    def ungroup(self, group):
        index = self.chat_scroll_layout.indexOf(group)
        for container in reversed(group.containers):
            container.group = None
            group.body_layout.removeWidget(container)
            if container in self.chat_bubbles:
                self.chat_scroll_layout.insertWidget(index, container)
        self.groups.remove(group)
        self.chat_scroll_layout.removeWidget(group)
        group.deleteLater()

    def start_autorun(self):
        if len(self.chat_bubbles) == 0:
            return
        last_container = self.chat_bubbles[-1]
        if hasattr(last_container, 'btn_countdown'):
            autorun_secs = last_container.bubble.autorun_secs
            last_container.btn_countdown.start_timer(secs=autorun_secs)

    def insert_bubble(self, message=None):
        # show_bubble = system.manager.roles.get(message.role, {}).get('show_bubble', True)
        show_bubble = get_bubble_attr(message.role, 'show_bubble', True)
        if not show_bubble:
            return

        msg_container = MessageContainer(self, message=message)
        bubble = msg_container.bubble
        index = len(self.chat_bubbles)
        # last_bubble = self.chat_bubbles[-1] if self.chat_bubbles else None
        # if last_bubble:
        #     last_bubble.check_and_toggle_buttons()
        self.chat_bubbles.insert(index, msg_container)
        self.chat_scroll_layout.insertWidget(self.chat_scroll_layout.indexOf(self.queued_bubbles), msg_container)
        self.last_member_bubbles[(bubble.role, bubble.member_id)] = self.chat_bubbles[-1]
        self.group_bubbles()
        if self.isHidden():  # the first message of an empty chat
            self.parent.resize_for_context()
        # msg_container.check_and_toggle_buttons()
        # last_index = index - 1

    def clear_bubbles(self):
        # with self.workflow.message_history.thread_lock:
        while len(self.chat_bubbles) > 0:
            bubble_container = self.chat_bubbles.pop()
            self.chat_scroll_layout.removeWidget(bubble_container)
            # bubble_container.hide()  # can't use deleteLater() todo
            bubble_container.deleteLater()
        while self.groups:
            group = self.groups.pop()
            self.chat_scroll_layout.removeWidget(group)
            group.deleteLater()
        self.remove_subagent_groups()

    def remove_subagent_groups(self, since_msg_id=0):
        for subagent_id, group in list(self.subagent_groups.items()):
            if group.messages[0].id >= since_msg_id:
                del self.subagent_groups[subagent_id]
                self.chat_scroll_layout.removeWidget(group)
                group.deleteLater()

    def remove_messages_since(self, msg_id):
        with self.workflow.message_history.thread_lock:
            while self.chat_bubbles:
                bubble_cont = self.chat_bubbles.pop()
                bubble_msg_id = bubble_cont.bubble.msg_id
                self.chat_scroll_layout.removeWidget(bubble_cont)
                # bubble_cont.hide()  # .deleteLater()
                bubble_cont.hide()
                bubble_cont.deleteLater()
                if bubble_msg_id == msg_id:
                    break
            self.remove_subagent_groups(since_msg_id=msg_id)
            self.group_bubbles()
            self.last_member_bubbles.clear()

            index = next((i for i, msg in enumerate(self.workflow.message_history.messages) if msg.id == msg_id),
                         -1)

            if index <= len(self.workflow.message_history.messages) - 1:
                self.workflow.message_history.messages[:] = self.workflow.message_history.messages[:index]

    # def send_message(
    #     self,
    #     message: str,
    #     role: str = 'user',
    #     as_member_id: str = None,  # '1',
    #     feed_back=False,
    #     clear_input=False,
    #     run_workflow=True,
    #     alt_turn=None,
    # ):  # todo default as_mem_id
    #     if self.workflow.responding: # main.chat_threadpool.activeThreadCount() > 0:
    #         return

    #     toggle_alt_turn = False
    #     members = self.workflow.members
    #     workflow_first_member = next(iter(members.values()), None)
    #     if not workflow_first_member:
    #         return
    #     if as_member_id is None:
    #         as_member_id = workflow_first_member.member_id

    #     last_msg = self.workflow.message_history.messages[-1] if self.workflow.message_history.messages else None
    #     if as_member_id == workflow_first_member.member_id and last_msg:
    #         toggle_alt_turn = True

    #     if alt_turn:
    #         self.workflow.message_history.alt_turn_state = alt_turn
    #     elif toggle_alt_turn:
    #         state = self.workflow.message_history.alt_turn_state
    #         self.workflow.message_history.alt_turn_state = 1 - state

    #     new_msg = self.workflow.save_message(role, message, member_id=as_member_id)
    #     if not new_msg:
    #         return

    #     if clear_input:
    #         self.message_text.clear()
    #         # Reset to minimum height after clearing
    #         self.message_text.setFixedHeight(51)
    #         self.send_button.setFixedHeight(51)

    #     self.workflow.message_history.load_branches()
    #     self.refresh(block_autorun=True)

    #     # if last_msg:
    #     #     # Collapse button
    #     #     last_bubble = self.chat_bubbles[-2]
    #     #     last_bubble.check_and_toggle_buttons()

    #     if role == 'result':
    #         parsed, res_dict = try_parse_json(message)
    #         if not parsed or res_dict.get('status') == 'error':
    #             run_workflow = False

    #     scroll_bar = self.scroll_area.verticalScrollBar()
    #     scroll_bar.setValue(scroll_bar.maximum())

    #     self.refresh_waiting_bar()
    #     self.parent.workflow_settings.refresh_member_highlights()
    #     safe_single_shot(5, lambda: self.scroll_to_end())

    #     if run_workflow:
    #         self.run_workflow(from_member_id=as_member_id, feed_back=feed_back)

    def refresh_waiting_bar(self, set_visibility=None):
        """Optionally use set_visibility to show or hide, while respecting the system config"""
        if not self.workflow:
            return

        show_waiting_bar_when = system.manager.config.get('display.show_waiting_bar', 'In Group')
        show_waiting_bar = (((show_waiting_bar_when == 'In Group' and self.is_group())
                             or show_waiting_bar_when == 'Always')
                            and not system.manager.runs.is_running(self.workflow.context_id))
        if show_waiting_bar and set_visibility is not None:
            show_waiting_bar = set_visibility
        self.waiting_for_bar.setVisible(show_waiting_bar)

    def installEventFilterRecursively(self, widget):
        widget.installEventFilter(self)
        for child in widget.children():
            if isinstance(child, QWidget):
                self.installEventFilterRecursively(child)

    def eventFilter(self, watched, event):
        try:
            if event.type() == QEvent.Resize and watched is self.scroll_area.viewport():
                for container in self.chat_bubbles:  # scrollbar toggled: re-fit bubbles
                    container.bubble.updateGeometry()
                if self.loaded_from:
                    self.update_top_spacer()
                self.sticky_header.refresh()
                return False

            if event.type() == QEvent.Wheel:
                if event.modifiers() & Qt.ControlModifier:
                    # delta = event.angleDelta().y()
                    #
                    # if delta > 0:
                    #     self.temp_zoom_in()
                    # else:
                    #     self.temp_zoom_out()

                    return True  # Stop further propagation of the wheel event

            if event.type() == QEvent.KeyRelease:
                if event.key() == Qt.Key_Control:
                    # self.update_text_size()

                    return True  # Stop further propagation of the wheel event
        except Exception as e:
            print(e)

        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        for container in self.chat_bubbles:
            container.bubble.updateGeometry()
        super().resizeEvent(event)


class GroupHeader(QWidget):
    """Expand toggle and label of a group"""
    def __init__(self, parent, target, on_label_click):
        super().__init__(parent)
        layout = CHBoxLayout(self)
        layout.addSpacing(6)
        self.toggle_button = ToggleIconButton(
            parent=self,
            icon_path=':/resources/icon-arrow-left.png',
            icon_path_checked=':/resources/icon-expanded.png',
            target=target,
            tooltip='Expand',
            tooltip_checked='Collapse',
        )
        self.toggle_button.setFixedSize(32, 24)
        self.toggle_button.setProperty('class', 'plain-button')
        layout.addWidget(self.toggle_button)
        self.label = QLabel(self)
        self.label.setProperty("class", "bubble-name-label")
        self.label.mousePressEvent = lambda event: on_label_click()
        layout.addWidget(self.label)
        layout.addStretch(1)


class StickyGroupHeader(GroupHeader):
    """Header of the expanded group scrolled past, frozen over the top of the viewport"""
    def __init__(self, collection):
        super().__init__(collection.scroll_area.viewport(), self.collapse_group, self.scroll_to_group)
        self.collection = collection
        self.group = None
        self.setObjectName('stickyGroupHeader')
        self.setAttribute(Qt.WA_StyledBackground)
        self.toggle_button.setChecked(True)
        self.hide()

    def refresh(self):
        offset = self.collection.chat_widget.y()
        groups = self.collection.groups + list(self.collection.subagent_groups.values())
        self.group, top = next(
            ((g, y) for g in groups if not g.body.isHidden() and g.isVisible()
             and (y := g.y() + offset) < 0 < y + g.height()),
            (None, 0))
        if not self.group:
            self.hide()
            return
        height = self.group.header.height()
        self.label.setText(self.group.label.text())
        self.setGeometry(0, min(0, top + self.group.height() - height), self.parentWidget().width(), height)
        self.show()
        self.raise_()

    def scroll_to_group(self):
        self.collection.release_scroll_pos()
        self.collection.scroll_area.verticalScrollBar().setValue(self.group.y())

    def collapse_group(self):
        self.toggle_button.setChecked(True)
        self.group.toggle()
        self.scroll_to_group()


class MessageGroup(QWidget):
    """Collapsible group of consecutive unimportant bubbles"""
    def __init__(self, parent, containers, title=''):
        super().__init__(parent=parent.chat_widget)
        self.containers = containers
        self.title = title
        self.steps = self.adds = self.dels = 0
        self.cwd = getattr(parent.workflow, 'params', {}).get('cwd')
        self.layout = CVBoxLayout(self)

        self.header = GroupHeader(self, self.toggle, lambda: self.toggle_button.click())
        self.toggle_button, self.label = self.header.toggle_button, self.header.label
        self.layout.addWidget(self.header)

        self.body = QWidget(self)
        self.body_layout = CVBoxLayout(self.body)
        self.body_layout.setSpacing(parent.chat_scroll_layout.spacing())
        self.body.hide()
        self.layout.addWidget(self.body)

        for container in containers:
            self.count(container.message)
        self.update_label()
        if containers:
            parent.chat_scroll_layout.insertWidget(parent.chat_scroll_layout.indexOf(containers[0]), self)
        for container in containers:
            container.group = self
            parent.chat_scroll_layout.removeWidget(container)
            self.body_layout.addWidget(container)

    def count(self, message):
        self.steps += 1
        data = try_parse_json(message.content)[1]
        diff = data.get('diff') if isinstance(data, dict) and not data.get('failed') else None
        if diff and self.cwd and os.path.abspath(diff.get('path', '')).startswith(os.path.join(self.cwd, '')):
            rows = build_diff_rows(
                (diff.get('old_text') or '').splitlines(),
                (diff.get('new_text') or '').splitlines(), 1)
            self.adds += sum(r[2] == '+' for r in rows)
            self.dels += sum(r[2] == '-' for r in rows)

    def update_label(self):
        text = f'{self.title} · {self.steps} steps' if self.title else f'{self.steps} steps'
        if self.adds or self.dels:
            text += (f'&nbsp;&nbsp;<span style="color:{DIFF_ADD_COLOR}">+{self.adds}</span>'
                     f' <span style="color:{DIFF_DEL_COLOR}">-{self.dels}</span>')
        self.label.setText(text)

    def toggle(self):
        self.body.setHidden(not self.body.isHidden())
        self.toggle_button.setChecked(not self.body.isHidden())


class SubagentGroup(MessageGroup):
    """Collapsible group of one subagent's messages, whose bubbles are
    built when it's first expanded"""
    def __init__(self, parent, title):
        super().__init__(parent, [], title)
        self.collection = parent
        self.messages = []

    def add(self, message, prepend=False):
        if not prepend and self.messages and message.id <= self.messages[-1].id:
            return
        index = 0 if prepend else len(self.messages)
        self.messages.insert(index, message)
        self.count(message)
        self.update_label()
        if self.containers:
            self.build_bubble(index)

    def build_bubble(self, index):
        container = MessageContainer(self.collection, message=self.messages[index])
        container.group = self
        self.containers.insert(index, container)
        self.body_layout.insertWidget(index, container)

    def toggle(self):
        if not self.containers:
            for index in range(len(self.messages)):
                self.build_bubble(index)
        super().toggle()


class MessageContainer(QWidget):
    """Container widget for the avatar, bubble and buttons"""
    def __init__(self, parent, message):
        super().__init__(parent=parent.chat_widget)
        self.parent = parent
        self.log_windows = []
        self.setProperty("class", "message-container")
        self.layout = CHBoxLayout(self)  # Avatar / bubble_v_layout / button_v_layout

        self.member_id: str = None
        self.member_config: Dict[str, Any] = {}
        self.group: Optional[MessageGroup] = None

        from plugins.workflows.utils.messages import Message
        self.bubble: MessageBubble = None
        self.branch_msg_id: int = None
        self.child_branches = None
        self.message: Message = None

        self.profile_pic_label = None
        self.member_name_label = None
        self.collapse_button = None

        self.fade_overlay = QWidget(self)
        self.fade_overlay.setObjectName('bubbleFadeOverlay')
        self.fade_height = 75
        self.fade_overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.fade_overlay.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.fade_overlay.hide()

        with block_signals(self):
            self.load_message(message)

    def apply_stylesheet(self):
        if not self.profile_pic_label:
            return
        agent_avatar_path = get_avatar_paths_from_config(self.member_config)
        diameter = 25  # msg_role_config.get(
        #     'display.bubble_image_size', 20
        # )
        circular_pixmap = path_to_pixmap(agent_avatar_path, diameter=diameter)
        if not self.member_config:
            circular_pixmap = colorize_pixmap(circular_pixmap)
        self.profile_pic_label.setPixmap(circular_pixmap)

    def load_message(self, message):
        clear_layout(self.layout)
        for name in [n for n, v in vars(self).items() if hasattr(v, '_ap_message_button')]:
            delattr(self, name)
        self.branch_layout = self.button_layout = self.profile_pic_label = None

        workflow = self.parent.workflow
        self.member_id = message.member_id
        member = workflow.get_member_by_full_member_id(self.member_id)
        self.member_config = getattr(member, 'config') if member else {}
        self.message = message

        config = system.manager.config
        # msg_role_config = system.manager.roles.get(message.role, {})
        # role_module = msg_role_config.get('module', 'MessageBubble')

        from plugins.workflows.bubbles import MessageBubble
        bubble_class = system.manager.modules.get_module_class(
            module_type='Bubbles',
            module_name=message.role,
            default=MessageBubble,
        )
        self.bubble = bubble_class(parent=self, message=message)


        context_is_multi_member = self.parent.is_group()
        show_avatar_when = config.get('display.show_bubble_avatar', 'In Group')
        show_name_when = config.get('display.show_bubble_name', 'In Group')
        show_avatar = (show_avatar_when == 'In Group' and context_is_multi_member) or show_avatar_when == 'Always'
        show_name = (show_name_when == 'In Group' and context_is_multi_member) or show_name_when == 'Always'

        if show_avatar:
            self.profile_pic_label = QLabel(self)
            self.apply_stylesheet()
            self.profile_pic_label.setFixedSize(30, 30)
            self.profile_pic_label.mousePressEvent = lambda event: self.view_log()

            image_container = QWidget(self)
            image_container_layout = CVBoxLayout(image_container)
            image_container_layout.setContentsMargins(0, 0 if show_name else 4, 0, 0)
            image_container_layout.addWidget(self.profile_pic_label)
            image_container_layout.addStretch(1)

            self.layout.addSpacing(6)
            self.layout.addWidget(image_container)

        bubble_v_layout = CVBoxLayout()  # Name, bubble
        bubble_v_layout.setSpacing(4)

        bubble_h_layout = CHBoxLayout()

        if show_name:
            bubble_v_layout.setContentsMargins(0, 5, 0, 0)
            caller = message.role == 'user' and self.member_config.get('_TYPE') == 'live_agent' and sql.get_scalar(
                "SELECT json_extract(metadata, '$.caller') FROM contexts WHERE id = ?", (workflow.context_id,))
            member_name = caller or get_member_name_from_config(self.member_config)

            self.member_name_label = QLabel(member_name)
            self.member_name_label.setProperty("class", "bubble-name-label")
            bubble_v_layout.addWidget(self.member_name_label)

        bubble_h_layout.addWidget(self.bubble)
        bubble_v_layout.addLayout(bubble_h_layout)

        if hasattr(self.bubble, 'install_below_bubble'):
            self.bubble.install_below_bubble(bubble_v_layout)

        self.branch_msg_id = message.id

        if getattr(self.bubble, 'has_branches', False):
            branch_layout = self.branch_layout = CHBoxLayout()
            branch_layout.setSpacing(1)
            self.branch_msg_id = next(iter(self.bubble.branch_entry.keys()))
            self.child_branches = self.bubble.branch_entry[self.branch_msg_id]
            branch_count = len(self.child_branches)
            percent_codes = [int((i + 1) * 100 / (branch_count + 1)) for i in reversed(range(branch_count))]

            for _ in self.child_branches:
                if not percent_codes:
                    break

                bg_bubble = QWidget()
                bg_bubble.setProperty("class", "bubble-bg")
                # user_config = system.manager.roles.get('user', {})
                # user_bubble_bg_color = user_config.get('bubble_bg_color', '#ff11121b')
                text_color = system.manager.config.get(
                    'display.text_color', '#ffcacdd5')
                user_opacity = get_bubble_attr('user', 'bubble_bg_opacity', 1.0)
                user_bubble_bg_color = apply_alpha_to_hex(
                    text_color, user_opacity * percent_codes.pop(0) / 100)

                bg_bubble.setStyleSheet(f"background-color: {user_bubble_bg_color}; border-top-left-radius: 2px; "
                                        "border-bottom-left-radius: 2px; border-top-right-radius: 6px; "
                                        "border-bottom-right-radius: 6px;")
                bg_bubble.setFixedWidth(8)
                branch_layout.addWidget(bg_bubble)

            bubble_h_layout.addLayout(branch_layout)

        bubble_h_layout.addStretch(1)

        self.button_layout = CHBoxLayout()
        self.button_layout.setContentsMargins(0, 0, 0, 2)

        # get all class definitions in bubble_class decorated with @message_bubble
        bubble_buttons = {}
        for name, attr in type(self.bubble).__dict__.items():
            if isinstance(attr, type) and hasattr(attr, '_ap_message_button'):
                bubble_buttons[name] = attr
                # setattr(self, name, attr(self))
        bubble_extensions = {
            name: cls for name, cls in bubble_class.__dict__.items()
            if hasattr(cls, '_ap_message_extension') and isinstance(cls, type)
        }

        for button_name, bubble_button_cls in bubble_buttons.items():
            bubble_button = bubble_button_cls(self)
            button_name = bubble_button._ap_message_button
            setattr(self, button_name, bubble_button)
            is_autorun = self.bubble.autorun_button == button_name
            if is_autorun:
                btn_countdown = self.CountdownButton(self, target_button=bubble_button)
                setattr(self, 'btn_countdown', btn_countdown)
                countdown_h_layout = CHBoxLayout()
                countdown_h_layout.addWidget(btn_countdown)
                countdown_h_layout.addWidget(bubble_button)
                self.button_layout.addLayout(countdown_h_layout)
            else:
                self.button_layout.addWidget(bubble_button)

        self.collapse_button = ToggleIconButton(
            parent=self,
            icon_path=':/resources/icon-arrow-left.png',
            icon_path_checked=':/resources/icon-expanded.png',
            target=self.toggle_collapse,
            tooltip='Collapse',
            tooltip_checked='Expand',
        )
        # connect to toggle_collapse
        self.collapse_button.setFixedSize(32, 24)
        self.collapse_button.setProperty('class', 'plain-button')
        # self.collapse_button.hide()
        self.button_layout.addWidget(self.collapse_button)

        # if getattr(self.bubble, 'enable_markdown', False):
        if message.role in ('user', 'assistant', 'block'):
            self.markdown_button = ToggleIconButton(
                parent=self,
                icon_path=':/resources/icon-code.png',
                icon_path_checked=':/resources/icon-code.png',
                target=self.toggle_markdown,
                tooltip='Disable Markdown',
                tooltip_checked='Enable Markdown',
            )
            self.markdown_button.setFixedSize(32, 24)
            self.markdown_button.setProperty('class', 'plain-button')
            self.markdown_button.setChecked(not getattr(self.bubble, 'enable_markdown', False))
            self.button_layout.addWidget(self.markdown_button)

        if message.role in ('video', 'image', 'audio'):
            self.open_button = IconButton(
                parent=self,
                icon_path=':/resources/icon-push.png',
                target=self.open_media,
                tooltip='Open Media',
            )
            self.open_button.setFixedSize(32, 24)
            self.button_layout.addWidget(self.open_button)

            self.open_containing_folder_button = IconButton(
                parent=self,
                icon_path=':/resources/icon-folder.png',
                target=self.open_containing_folder,
                tooltip='Open Containing Folder',
            )
            self.open_containing_folder_button.setFixedSize(32, 24)
            self.button_layout.addWidget(self.open_containing_folder_button)

        for extension_name, bubble_extension_cls in bubble_extensions.items():
            bubble_extension = bubble_extension_cls(self)
            setattr(self, extension_name, bubble_extension)
            bubble_v_layout.addWidget(bubble_extension)

        self.layout.addLayout(bubble_v_layout)
        self.layout.addLayout(self.button_layout)
        self.layout.addStretch(1)

        self.setVisible(self.parent.is_bubble_shown(message))

        self.bubble.append_text(message.content)
        self.check_and_toggle_collapse_button()

    @property
    def hover_buttons(self):
        """Buttons shown only while the mouse is over this message."""
        named = ('markdown_button', 'open_button', 'open_containing_folder_button')
        return [b for n, b in vars(self).items() if n in named or (
            hasattr(b, '_ap_message_button') and getattr(b, 'hover_toggled', True))]

    def button_rows(self):
        """Buttons that are visible or show on hover, one list per stacked row."""
        if self.button_layout is None:
            return []
        hover = self.hover_buttons
        rows = []
        for item in map(self.button_layout.itemAt, range(self.button_layout.count())):
            sub = item.layout()
            widgets = [sub.itemAt(j).widget() for j in range(sub.count())] if sub else [item.widget()]
            if row := [w for w in widgets if w and (not w.isHidden() or w in hover)]:
                rows.append(row)
        return rows

    def reserved_width(self, stacked):
        """Width beside the bubble: avatar, branch strip and the buttons, in a
        column if stacked else a row. Hover buttons count while hidden."""
        widths = [sum(w.maximumWidth() for w in row) for row in self.button_rows()]
        avatar = 6 + self.profile_pic_label.maximumWidth() if self.profile_pic_label else 0
        branches = self.branch_layout.sizeHint().width() if self.branch_layout else 0
        return avatar + branches + (max(widths, default=0) if stacked else sum(widths))

    def buttons_height(self):
        return sum(max(w.maximumHeight() for w in row) for row in self.button_rows())

    def toggle_collapse(self):
        self.bubble.collapsed = not self.bubble.collapsed

        main = find_main()
        app_height = main.size().height()
        collapse_ratio = system.manager.config.get('display.collapse_ratio', 0.5)
        too_big_height = collapse_ratio * app_height
        self.bubble.setMaximumHeight(too_big_height if self.bubble.collapsed else 16777215)
        if hasattr(self, 'update_fade_effect'):
            self.update_fade_effect()
        self.collapse_button.setChecked(self.bubble.collapsed)

    def toggle_markdown(self):
        self.bubble.enable_markdown = not self.bubble.enable_markdown
        self.bubble.setMarkdownText(self.bubble.text)
        self.markdown_button.setChecked(not self.bubble.enable_markdown)

    def update_fade_effect(self):
        if not self.bubble.collapsed:
            self.fade_overlay.hide()
            return

        fade_h = min(self.fade_height, self.height())
        if fade_h <= 0:
             self.fade_overlay.hide()
             return

        overlay_rect = QRect(
            0,                    # x = start from left edge
            self.height() - fade_h, # y = position top of overlay 'fade_h' pixels from bottom
            self.width(),         # width = full width of bubble
            fade_h                # height = the fade height
        )
        self.fade_overlay.setGeometry(overlay_rect)


        self.fade_overlay.raise_()
        self.fade_overlay.show()

    def update_button_direction(self):
        layout = self.button_layout
        vertical = getattr(self.bubble, 'buttons_stacked', False)  # decided in its sizeHint
        layout.setDirection(
            QBoxLayout.TopToBottom if vertical else QBoxLayout.LeftToRight)
        layout.setAlignment(Qt.AlignTop if vertical else Qt.Alignment())

    def resizeEvent(self, event):
        self.update_fade_effect()
        self.update_button_direction()
        super().resizeEvent(event)

    def enterEvent(self, event):
        self.check_and_toggle_buttons()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.check_and_toggle_buttons()
        # self.check_and_toggle_collapse_button()  # !! #
        super().leaveEvent(event)

    def check_and_toggle_buttons(self):
        # For each class instance in self where _ap_message_button is set
        # bubble_buttons = {}
        # for name, attr in type(self.bubble).__dict__.items():
        #     if isinstance(attr, type) and hasattr(attr, '_ap_message_button'):
        #         bubble_buttons[name] = attr

        # self.check_and_toggle_collapse_button()  # !! #  todo

        try:
            is_under_mouse = self.underMouse()
            for btn in self.hover_buttons:
                btn.setVisible(is_under_mouse)
            if hasattr(self, 'btn_countdown'):
                self.btn_countdown.reset_countdown()

        except RuntimeError:
            pass

    def check_and_toggle_collapse_button(self):
        if self.message.id == 8875:
            pass
        if self.isHidden():
            return
        if hasattr(self, 'collapse_button'):
            enable_collapse = system.manager.config.get('display.collapse_large_bubbles', True)

            if not enable_collapse:
                self.collapse_button.setVisible(False)
                return
                
            collapse_ratio = system.manager.config.get('display.collapse_ratio', 0.5)
            height = self.bubble.sizeHint().height()

            main = find_main()
            if not main:
                pass
            app_height = main.size().height()
            too_big = height / app_height > collapse_ratio

            bubbles = self.parent.chat_bubbles
            last_bubble_id = bubbles[-1].bubble.msg_id if bubbles else None
            # container_is_last = self.parent.chat_bubbles[-1].bubble.msg_id == self if self.parent.chat_bubbles else True  # (self not in self.parent.chat_bubbles) or last_bubble_id == self.bubble.msg_id
            if self.collapse_button.isVisibleTo(self) != too_big:
                self.collapse_button.setVisible(too_big)  # is_under_mouse and too_big)
                self.bubble.updateGeometry()  # its width reserves the visible buttons
            if too_big and not self.bubble.collapsed and not getattr(self.bubble, 'is_edit_mode', False):
                container_is_last = self.bubble.msg_id in (-1, self.parent.last_shown_msg_id)
                if not container_is_last:
                    self.collapse_button.click()
            else:
                pass

    def check_to_start_a_branch(self, role, new_message, member_id):
        workflow = self.parent.workflow
        last_msg = workflow.message_history.messages[-1]
        is_last_msg = last_msg.id == self.bubble.msg_id
        if not is_last_msg:
            self.start_new_branch()
            # ~~ #
            workflow.save_message(role, new_message, member_id)

    def start_new_branch(self):
        branch_msg_id = self.branch_msg_id
        editing_msg_id = self.bubble.msg_id

        # Delete all messages from editing bubble onwards
        self.parent.remove_messages_since(editing_msg_id)

        # Create a new leaf context
        sql.execute("""
           INSERT INTO contexts (kind, parent_id, branch_msg_id)
            SELECT
				c.kind,
				cm.context_id,
				cm.id
			FROM contexts_messages cm
			LEFT JOIN contexts c
				ON cm.context_id = c.id
			WHERE cm.id = ?
        """, (branch_msg_id,))
        new_leaf_id = sql.get_scalar('SELECT MAX(id) FROM contexts')
        self.parent.workflow.leaf_id = new_leaf_id

    def view_log(self):
        if not self.bubble.log:
            return

        pretty_json = json.dumps(self.bubble.log, indent=4)

        log_window = QMainWindow()
        log_window.setWindowTitle('Message Input')
        log_window.setFixedSize(400, 750)

        text_edit = QTextEdit(text=pretty_json)

        log_window.setCentralWidget(text_edit)

        # Show the new window
        log_window.show()
        self.log_windows.append(log_window)

    def member_class(self):
        member_type = (self.bubble.log or {}).get('member_type')
        return member_type and system.manager.modules.get_module_class('Members', module_name=member_type)

    @qasync.asyncSlot()
    async def view_context(self):
        """Show the full context the model had for this message, from the
        member's ``message_context``."""
        context = await asyncio.to_thread(self.member_class().message_context, self.bubble.log)
        if not context:
            display_message(message='No logged request found for this message', icon=QMessageBox.Warning)
            return

        window = QMainWindow()
        window.setWindowTitle('Message Context')
        window.resize(900, 900)
        text_edit = QPlainTextEdit(context)
        text_edit.setReadOnly(True)
        window.setCentralWidget(text_edit)
        window.show()
        self.log_windows.append(window)

    def goto_member(self):
        full_member_id = self.bubble.log.get('member_id')
        workflow_settings = find_workflow_widget(self)
        workflow_settings.goto_member(full_member_id)
        # main = find_main()
        # page_chat = main.main_pages.get('chat')
        # if page_chat:
            # if not page_chat.workflow_settings.isVisible():
            #     page_chat.workflow_settings.header_widget.widgets[1].agent_name_clicked(None)

    def search_web(self):
        search_text = ''
        if hasattr(self.bubble, 'textCursor'):
            search_text = self.bubble.textCursor().selectedText()
        if not search_text:
            search_text = self.bubble.toPlainText()
        formatted_text = quote(search_text)
        QDesktopServices.openUrl(QUrl(f"https://www.google.com/search?q={formatted_text}"))

    def save_as_goal(self):
        """Promote this message into a goal.

        Re-roles the message to ``goal`` (so it renders as a GoalBubble) and
        creates a matching row in the ``goals`` table linked to this chat, so
        the goal appears on the Goals page.
        """
        msg_id = self.bubble.msg_id
        if msg_id == -1:
            return
        content = (self.bubble.text or '').strip()
        if not content:
            return

        workflow = self.bubble.workflow
        context_id = workflow.context_id
        name = content.splitlines()[0][:60] or 'Goal'

        sql.execute("UPDATE contexts_messages SET role = 'goal' WHERE id = ?",
                    (msg_id,))
        sql.execute("INSERT INTO goals (name, config, context_id) VALUES (?, ?, ?)",
                    (name, json.dumps({'description': content}), context_id))

        if workflow.chat_widget:
            workflow.chat_widget.load()

    def open_media(self):
        try:
            filepath = self.bubble.filepath
            if not filepath:
                display_message(f"No file found", "Error", QMessageBox.Warning)
                return

            # try open file with system default application
            if sys.platform == "win32":
                os.startfile(filepath)
            elif sys.platform == "darwin":
                os.system(f"open '{filepath}'")
            else:
                os.system(f"xdg-open '{filepath}'")

        except Exception as e:
            display_message(f"Error opening media: {e}", "Error", QMessageBox.Warning)
            return
    
    def open_containing_folder(self):
        try:
            filepath = self.bubble.filepath
            if not filepath:
                display_message(f"No file found", "Error", QMessageBox.Warning)
                return

            folderpath = os.path.dirname(filepath)
            if sys.platform == "win32":
                os.startfile(folderpath)
            elif sys.platform == "darwin":
                os.system(f"open '{folderpath}'")
            else:
                os.system(f"xdg-open '{folderpath}'")

        except Exception as e:
            display_message(f"Error opening containing folder: {e}", "Error", QMessageBox.Warning)
            return

    def delete_message(self):
        if self.bubble.msg_id == -1:
            display_message(
                message="Please wait for response to finish before deleting",
                icon=QMessageBox.Warning,
            )
            return

        if getattr(self.bubble, 'has_branches', False):
            display_message(
                message="This message has branches, deleting is not implemented yet",
                icon=QMessageBox.Warning,
            )
            return

        retval = display_message_box(
            icon=QMessageBox.Question,
            title="Delete message",
            text="Are you sure you want to delete this message?",
            buttons=QMessageBox.Yes | QMessageBox.No
        )
        if retval != QMessageBox.Yes:
            return

        sql.execute("DELETE FROM contexts_messages WHERE id = ?;", (self.bubble.msg_id,))
        main = find_main()
        main.main_pages.load_page('chat')

    def contextMenuEvent(self, event):
        menu = self.BubbleContextMenu(self)
        menu.show_popup_menu(parent=self.bubble)  # , create_standard=True)

    class BubbleContextMenu(CustomMenu):
        def __init__(self, parent):
            super().__init__(parent)
            self.schema = [
                {
                    'type': 'create_standard',
                    'widget': parent.bubble,
                },
                {
                    'text': 'Delete message',
                    'target': parent.delete_message,
                },
                {
                    'text': 'Search the web',
                    'target': parent.search_web,
                },
                # Goals disabled
                # {
                #     'text': 'Save as goal',
                #     'target': parent.save_as_goal,
                #     'visibility_predicate': lambda: parent.bubble.role == 'user',
                # },
                # {
                #     'text': 'Copy code',
                #     'target': parent.copy_code,
                # },
                {
                    'type': 'separator',
                },
                {
                    'text': 'View log',
                    'target': parent.view_log,
                    'visibility_predicate': lambda: parent.bubble.log is not None,
                },
                {
                    'text': 'View context',
                    'target': parent.view_context,
                    'visibility_predicate': lambda:
                        bool(parent.bubble.log and parent.bubble.log.get('uuid'))
                        and hasattr(parent.member_class(), 'message_context'),
                },
                {
                    'text': 'Goto member',
                    'target': parent.goto_member,
                    'visibility_predicate': lambda: 
                        parent.bubble.log is not None 
                        and 'member_id' in parent.bubble.log 
                        and find_workflow_widget(parent) is not None,
                },
            ]

    class CountdownButton(QPushButton):
        def __init__(self, parent, target_button):
            super().__init__(parent=parent)
            self.parent = parent
            self.target_button = target_button
            self.countdown_from = 5
            self.countdown = 5
            self.countdown_stopped = False
            self.setIcon(QIcon())  # Initially, set an empty icon
            self.setFixedSize(22, 22)
            self.setFlat(True)
            self.clicked.connect(self.on_clicked)
            self.timer = QTimer(self)
            self.hide()

        def start_timer(self, secs=5):
            if self.countdown_stopped:
                return
            if secs == 0:
                self.countdown_stopped = True
                QTimer.singleShot(0, self.target_button.click)
                return
            self.countdown_from = secs
            self.countdown = secs
            self.show()
            self.parent.bubble.updateGeometry()
            self.setText(f"{self.countdown}")

            self.timer.timeout.connect(self.update_countdown)
            self.timer.start(1000)  # Start countdown timer with 1-second interval

        def enterEvent(self, event):
            close_pixmap = colorize_pixmap(QPixmap(":/resources/close.png"))
            icon = QIcon(close_pixmap)
            self.setIcon(icon)
            self.setIconSize(QSize(10, 10))
            self.setText("")  # Clear the text when displaying the icon
            self.reset_countdown()
            super().enterEvent(event)

        def leaveEvent(self, event):
            self.setIcon(QIcon())  # Clear the icon
            self.setText(str(self.countdown))
            self.reset_countdown()
            super().leaveEvent(event)

        def on_clicked(self):
            self.countdown_stopped = True
            self.hide()

        def update_countdown(self):
            if not self.isVisible():
                return

            if self.countdown > 0:
                self.countdown -= 1
                self.setText(f"{self.countdown}")
            else:
                self.timer.stop()
                self.countdown_stopped = True
                self.target_button.click()
                self.hide()

        def reset_countdown(self):
            if self.countdown_stopped:
                return
            self.timer.stop()
            self.countdown = self.countdown_from
            self.setText(f"{self.countdown}")

            if not self.parent.underMouse():
                self.timer.start(1000)  # Restart the timer


class MessageButtonBar(QWidget):
    def __init__(self, parent):
        super().__init__(parent=parent)
        self.parent = parent
        self.mic_button = self.MicButton(self)
        self.edit_button = self.EditButton(self)
        self.screenshot_button = self.ScreenshotButton(self)

        self.layout = CVBoxLayout(self)
        h_layout = CHBoxLayout()
        h_layout.addWidget(self.mic_button)
        h_layout.addWidget(self.edit_button)
        self.layout.addLayout(h_layout)

        h2_layout = CHBoxLayout()
        h2_layout.addWidget(self.screenshot_button)
        self.layout.addLayout(h2_layout)

        self.hide()

    class EditButton(IconButton):
        def __init__(self, parent):
            super().__init__(parent=parent, icon_path=':/resources/icon-dots.png', size=20, opacity=0.75)
            self.setProperty("class", "send")
            self.clicked.connect(self.on_clicked)

        def on_clicked(self):
            pass

    class ScreenshotButton(IconButton):
        def __init__(self, parent):
            super().__init__(parent=parent, icon_path=':/resources/icon-screenshot.png', size=20, opacity=0.75)
            self.setProperty("class", "send")
            self.clicked.connect(self.on_clicked)

        def on_clicked(self):
            # minimize app, take screenshot, maximize app
            main = find_main()

            hide_app = QGuiApplication.keyboardModifiers() == Qt.KeyboardModifier.ControlModifier
            try:
                import pyautogui
                pyautogui.screenshot()  # check missing lib before minimizing
                if hide_app:
                    main.hide()  # showMinimized()
                screenshot = pyautogui.screenshot()
                if hide_app:
                    main.show()  # showNormal()

                app_path = get_application_path()
                base_dir = os.path.join(app_path, 'screenshots')
                os.makedirs(base_dir, exist_ok=True)
                # filename like 'Screenshot_2023-10-01_12-00-00.png'
                file_name = f"Screenshot_{QDateTime.currentDateTime().toString('yyyy-MM-dd_hh-mm-ss')}.png"
                file_path = os.path.join(base_dir, file_name)
                screenshot.save(file_path)
                page_chat = main.main_pages.get('chat')
                page_chat.attachment_bar.add_attachments(file_path)

            except Exception as e:
                display_message(f'Error taking screenshot: {e}', 'Error', QMessageBox.Warning)
            finally:
                main.show()

    class MicButton(ToggleIconButton):
        def __init__(self, parent):
            super().__init__(parent=parent, icon_path=':/resources/icon-mic.png', color_when_checked='#6aab73', size=20, opacity=0.75)
            self.setProperty("class", "send")
            self.recording = False