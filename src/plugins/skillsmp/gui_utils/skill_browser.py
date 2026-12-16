import asyncio
import html

import aiohttp
import qasync
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QSplitter, QStackedWidget,
    QWidget,
)

from gui import system
from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout
from gui.gui_utils.new_item_dialog import NewItemDialog
from plugins.skillsmp.utils import skillsmp
from plugins.workflows.members.base import acp_agents, agent_of, scope_of

WARNING = (
    '<b>⚠ These skills are not reviewed by anyone.</b><br>They come straight from '
    'public GitHub repositories. Studies of SkillsMP found about 1 in 4 skills '
    'have a security flaw, and some are deliberately malicious. A skill\'s '
    'instructions go straight to your agent, and its scripts can run with your '
    'permissions: read your files, steal keys or run commands. Only install '
    'skills from authors you trust, after reading every file.'
)
NOTE = (
    '<b>Note:</b> Current models already handle many of the tasks these skills '
    'were written for, so a skill can add little beyond extra context to read. '
    'Add one only when an agent is struggling with a specific task.'
)
FETCH_ERRORS = (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError, ValueError)


class SkillBrowserDialog(NewItemDialog):
    """Searches SkillsMP, shows every file of a chosen skill pinned to its
    current commit, and installs it for an agent in the scope of `kind`
    once the user has opened every file and confirmed they trust it.
    On accept, `item_id` is the new skill."""

    def __init__(self, parent, kind):
        super().__init__(
            parent, 'Browse SkillsMP', 'Browse SkillsMP',
            detail='Skills from public GitHub repositories, indexed by skillsmp.com',
            action='Review',
        )
        self.setFixedWidth(760)
        self.scope = scope_of(kind)
        self.item_id = None
        self.closed = False
        self.skill = None
        self.commit = ''
        self.files = {}
        self.viewed = set()
        self.query = ''
        self.page = 0
        self.has_next = False
        self.search_id = 0

        warning_lbl = QLabel(WARNING)
        warning_lbl.setObjectName('skillsmpWarning')
        warning_lbl.setWordWrap(True)
        note = QFrame()
        note.setObjectName('skillsmpNote')
        note_lbl = QLabel(NOTE)
        note_lbl.setWordWrap(True)
        ok_btn = QPushButton('OK')
        ok_btn.setProperty('class', 'dialog-button')
        ok_btn.setAutoDefault(False)
        ok_btn.clicked.connect(lambda: (note.hide(), self.fit()))
        note_layout = CHBoxLayout(note)
        note_layout.setContentsMargins(12, 10, 12, 10)
        note_layout.setSpacing(12)
        note_layout.addWidget(note_lbl, 1)
        note_layout.addWidget(ok_btn, 0, Qt.AlignVCenter)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText('Search skills, e.g. pdf, git, testing')
        self.search_timer = QTimer(self, singleShot=True, interval=400)
        self.search_timer.timeout.connect(self.new_search)
        self.search_edit.textChanged.connect(self.search_timer.start)
        self.sort_combo = QComboBox()
        self.sort_combo.addItem('Most stars', 'stars')
        self.sort_combo.addItem('Recently updated', 'recent')
        self.sort_combo.setFixedWidth(170)
        self.sort_combo.activated.connect(self.new_search)
        search_row = CHBoxLayout()
        search_row.setSpacing(8)
        search_row.addWidget(self.search_edit, 1)
        search_row.addWidget(self.sort_combo)

        self.results = QListWidget()
        self.results.setObjectName('skillsmpResults')
        self.results.setFixedHeight(320)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.results.currentItemChanged.connect(lambda *_: self.refresh())
        self.results.itemDoubleClicked.connect(lambda _: self.on_create())
        self.results.verticalScrollBar().valueChanged.connect(self.on_scrolled)

        browse_page = QWidget()
        browse_layout = CVBoxLayout(browse_page)
        browse_layout.setSpacing(10)
        browse_layout.addLayout(search_row)
        browse_layout.addWidget(self.results)

        self.title_lbl = QLabel()
        self.title_lbl.setObjectName('skillsmpSkillTitle')
        self.title_lbl.setTextFormat(Qt.PlainText)
        self.source_lbl = QLabel()
        self.source_lbl.setObjectName('newProjectLocation')
        self.source_lbl.setOpenExternalLinks(True)
        self.source_lbl.setWordWrap(True)
        self.risks_lbl = QLabel()
        self.risks_lbl.setObjectName('skillsmpRisks')
        self.risks_lbl.setWordWrap(True)
        self.risks_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)

        self.file_list = QListWidget()
        self.file_list.currentItemChanged.connect(self.show_file)
        self.viewer = QPlainTextEdit()
        self.viewer.setObjectName('skillsmpViewer')
        self.viewer.setReadOnly(True)
        splitter = QSplitter()
        splitter.addWidget(self.file_list)
        splitter.addWidget(self.viewer)
        splitter.setSizes([200, 512])
        splitter.setFixedHeight(260)

        self.agent_combo = QComboBox()
        self.agent_combo.addItems(list(acp_agents()))
        self.agent_combo.setCurrentText(agent_of(kind))
        self.agent_combo.setFixedWidth(150)
        self.trust_chk = QCheckBox()
        self.trust_chk.toggled.connect(lambda _: self.refresh())
        install_row = CHBoxLayout()
        install_row.setSpacing(12)
        install_row.addWidget(self.field('Install for', self.agent_combo))
        install_row.addWidget(self.trust_chk, 1)

        review_page = QWidget()
        review_layout = CVBoxLayout(review_page)
        review_layout.setSpacing(8)
        review_layout.addWidget(self.title_lbl)
        review_layout.addWidget(self.source_lbl)
        review_layout.addWidget(self.risks_lbl)
        review_layout.addWidget(splitter)
        review_layout.addSpacing(6)
        review_layout.addLayout(install_row)

        self.stack = QStackedWidget()
        self.stack.addWidget(browse_page)
        self.stack.addWidget(review_page)

        self.body.addWidget(warning_lbl)
        self.body.addSpacing(8)
        self.body.addWidget(note)
        self.body.addSpacing(14)
        self.body.addWidget(self.stack)

        self.set_busy(False)
        self.search_edit.setFocus()

    def is_review(self):
        return self.stack.currentIndex() == 1

    def refresh(self):
        review = self.is_review()
        self.create_btn.setText('Install' if review else 'Review')
        self.cancel_btn.setText('Back' if review else 'Cancel')
        if review:
            unread = len(self.files) - len(self.viewed)
            self.trust_chk.setEnabled(not unread)
            self.trust_chk.setText(
                f'Open every file to continue ({unread} unread)' if unread
                else 'I\'ve read every file and I trust this skill\'s author'
            )
            self.create_btn.setEnabled(self.trust_chk.isChecked())
        else:
            self.create_btn.setEnabled(self.results.currentItem() is not None)
        self.fit()

    def set_busy(self, busy, status=''):
        for widget in (self.search_edit, self.sort_combo, self.results, self.agent_combo):
            widget.setEnabled(not busy)
        self.progress_bar.setVisible(busy)
        self.progress_bar.setRange(0, 0)
        self.status_lbl.setVisible(bool(status))
        self.status_lbl.setText(status)
        if busy:
            self.create_btn.setEnabled(False)
        else:
            self.refresh()

    def new_search(self):
        self.search_timer.stop()
        self.search_id += 1
        self.has_next = False
        self.results.clear()
        self.query = self.search_edit.text().strip()
        self.page = 0
        self.show_error('')
        self.status_lbl.hide()
        if self.query:
            self.load_more()
        self.refresh()

    def on_scrolled(self, value):
        if self.has_next and value >= self.results.verticalScrollBar().maximum() - 20:
            self.load_more()

    @qasync.asyncSlot()
    async def load_more(self):
        search_id = self.search_id
        self.has_next = False
        self.page += 1
        self.status_lbl.setText('Searching...')
        self.status_lbl.show()
        try:
            skills, has_next = await skillsmp.search(
                self.query, self.page, self.sort_combo.currentData())
        except FETCH_ERRORS as e:
            if not self.closed and search_id == self.search_id:
                self.status_lbl.hide()
                self.show_error(str(e) or 'SkillsMP couldn\'t be reached.')
                self.fit()
            return
        if self.closed or search_id != self.search_id:
            return
        self.has_next = has_next
        for skill in skills:
            self.add_result(skill)
        self.status_lbl.setVisible(not self.results.count())
        self.status_lbl.setText('No skills found.')
        self.fit()

    def add_result(self, skill):
        description = ' '.join((skill.get('description') or '').split())
        name_lbl = QLabel(skill['name'])
        name_lbl.setObjectName('skillsmpResultName')
        meta_lbl = QLabel(f'{skill["author"]}  ·  ★ {skill.get("stars") or 0:,}')
        meta_lbl.setObjectName('newProjectLocation')
        description_lbl = QLabel(description)
        description_lbl.setObjectName('skillsmpResultDescription')
        for label in (name_lbl, meta_lbl, description_lbl):
            label.setTextFormat(Qt.PlainText)
        widget = QWidget()
        widget.setToolTip(html.escape(description))
        layout = CVBoxLayout(widget)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(2)
        top_row = CHBoxLayout()
        top_row.setSpacing(8)
        top_row.addWidget(name_lbl)
        top_row.addWidget(meta_lbl)
        top_row.addStretch(1)
        layout.addLayout(top_row)
        layout.addWidget(description_lbl)

        item = QListWidgetItem(self.results)
        item.setData(Qt.UserRole, skill)
        item.setSizeHint(widget.sizeHint())
        self.results.setItemWidget(item, widget)

    def on_create(self):
        if self.is_review():
            self.install()
        elif self.results.currentItem() is not None:
            self.review(self.results.currentItem().data(Qt.UserRole))

    @qasync.asyncSlot()
    async def review(self, skill):
        self.show_error('')
        self.set_busy(True, 'Downloading the skill from GitHub...')
        try:
            commit, files = await skillsmp.fetch_skill(skill['githubUrl'])
        except FETCH_ERRORS as e:
            if not self.closed:
                self.set_busy(False)
                self.show_error(str(e) or 'GitHub couldn\'t be reached.')
            return
        if self.closed:
            return
        self.skill, self.commit, self.files = skill, commit, files
        self.viewed = set()

        url = html.escape(skill['githubUrl'])
        link_color = system.manager.config.get('display.link_color', '#438BB9')
        self.title_lbl.setText(f'{skill["name"]}  ·  {skill["author"]}')
        self.source_lbl.setText(
            f'<a href="{url}" style="color:{link_color}">{url}</a><br>'
            f'Pinned to commit {commit[:10]}. '
            f'Later changes to the skill aren\'t installed.'
        )
        risks = skillsmp.find_risks(files)
        risky_paths = {path for path, _ in risks}
        lines = ''.join(
            f'<br>• <b>{html.escape(path)}</b>: {reason}' for path, reason in risks)
        self.risks_lbl.setText(f'<b>⚠ Check these closely before installing:</b>{lines}')
        self.risks_lbl.setVisible(bool(risks))

        self.file_list.setVisible(len(files) > 1)
        self.file_list.clear()
        for path in sorted(files, key=lambda p: (p != 'SKILL.md', p)):
            item = QListWidgetItem(f'⚠ {path}' if path in risky_paths else path)
            item.setData(Qt.UserRole, path)
            self.file_list.addItem(item)
        self.trust_chk.setChecked(False)
        self.stack.setCurrentIndex(1)
        self.file_list.setCurrentRow(0)
        self.set_busy(False)

    def show_file(self, item):
        if item is None:
            return
        path = item.data(Qt.UserRole)
        data = self.files[path]
        text = skillsmp.decode(data)
        self.viewer.setPlainText(
            text if text is not None
            else f'Binary file, {len(data):,} bytes. It can\'t be shown here, '
                 f'and an agent could run it.'
        )
        self.viewed.add(path)
        self.refresh()

    def install(self):
        manager = system.manager.skills
        agent = self.agent_combo.currentText()
        kind = f'{self.scope}:{agent}' if self.scope else agent
        slug = manager._slug(self.skill['name'])
        if not slug:
            self.show_error('This skill\'s name can\'t be used as a folder name.')
            return
        if manager.exists(slug, kind):
            self.show_error(f'{agent} already has a skill called "{slug}".')
            return
        folder = manager.skills_dir(agent) / slug
        for path, data in self.files.items():
            file = folder / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)
        self.item_id = manager.add(slug, kind=kind, config={'source': {
            'directory': 'SkillsMP',
            'url': self.skill['githubUrl'],
            'commit': self.commit,
        }})
        self.accept()

    def reject(self):
        if self.is_review() and self.search_edit.isEnabled():
            self.stack.setCurrentIndex(0)
            self.show_error('')
            self.refresh()
            return
        super().reject()

    def done(self, result):
        self.closed = True
        super().done(result)
