import os
import re

import qasync
from PySide6.QtCore import QProcess, QProcessEnvironment, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QLabel, QLineEdit, QPushButton,
)

from gui.gui_utils.helpers import colorize_pixmap
from gui.gui_utils.layouts import CHBoxLayout
from gui.gui_utils.new_item_dialog import NewItemDialog
from plugins.projects.utils import github, vcs
from plugins.projects.utils.new_project_type_dialog import (
    NewProjectTypeDialog,
)


class NewProjectDialog(NewItemDialog):
    """Creates a project folder in `projects_dir`, empty or cloned from git.
    On accept, `name`, `path` and `project_type` describe the new project,
    `new_type_name` and `new_type_description` a project type to create."""

    def __init__(self, parent, projects_dir, project_types):
        super().__init__(parent, 'New Project', 'Create a new project')
        self.projects_dir = projects_dir
        self.name = ''
        self.path = ''
        self.project_type = ''
        self.new_type_name = ''
        self.new_type_description = ''
        self.new_type_index = None
        self.name_edited = False
        self.clone_output = ''

        self.empty_btn = self.mode_button('Empty project', ':/resources/icon-new.png')
        self.clone_btn = self.mode_button('Clone repository', ':/resources/icon-import.png')
        self.empty_btn.setChecked(True)
        mode_group = QButtonGroup(self)
        mode_group.addButton(self.empty_btn)
        mode_group.addButton(self.clone_btn)
        mode_group.buttonClicked.connect(self.on_mode_clicked)
        mode_row = CHBoxLayout()
        mode_row.setSpacing(8)
        mode_row.addWidget(self.empty_btn)
        mode_row.addWidget(self.clone_btn)

        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText('https://github.com/owner/repo.git')
        self.url_edit.textChanged.connect(self.on_url_changed)
        self.url_field = self.field('Repository URL', self.url_edit)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText('my-project')
        self.name_edit.textEdited.connect(self.on_name_edited)
        self.name_edit.textChanged.connect(lambda _: self.refresh())

        self.type_combo = QComboBox()
        for project_type in project_types:
            self.type_combo.addItem(project_type.capitalize(), project_type)
        self.type_combo.setCurrentIndex(max(self.type_combo.findData('general'), 0))
        self.type_combo.insertSeparator(self.type_combo.count())
        self.type_combo.addItem('< NEW >', '')
        self.type_index = self.type_combo.currentIndex()
        self.type_combo.activated.connect(self.on_type_activated)
        self.type_combo.setFixedWidth(150)
        name_row = CHBoxLayout()
        name_row.setSpacing(12)
        name_row.addWidget(self.field('Project name', self.name_edit), 1)
        name_row.addWidget(self.field('Project type', self.type_combo))

        self.location_lbl = QLabel()
        self.location_lbl.setObjectName('newProjectLocation')
        self.location_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.location_lbl.setWordWrap(True)

        self.body.addLayout(mode_row)
        self.body.addSpacing(18)
        self.body.addWidget(self.url_field)
        self.body.addLayout(name_row)
        self.body.addWidget(self.location_lbl)

        self.cancelled = False
        self.process = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert('GIT_TERMINAL_PROMPT', '0')
        self.process.setProcessEnvironment(env)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.on_clone_output)
        self.process.finished.connect(self.on_clone_finished)
        self.process.errorOccurred.connect(self.on_clone_error)

        self.set_busy(False)
        self.name_edit.setFocus()

    def mode_button(self, text, icon_path):
        btn = QPushButton(text)
        btn.setProperty('class', 'new-project-mode')
        btn.setIcon(QIcon(colorize_pixmap(QPixmap(icon_path))))
        btn.setCheckable(True)
        btn.setCursor(Qt.PointingHandCursor)
        return btn

    def is_clone(self):
        return self.clone_btn.isChecked()

    def target_path(self):
        return os.path.join(self.projects_dir, self.name_edit.text().strip())

    def on_mode_clicked(self):
        self.refresh()
        (self.url_edit if self.is_clone() else self.name_edit).setFocus()

    def on_url_changed(self, url):
        if not self.name_edited:
            repo = re.split(r'[/:]', url.strip().rstrip('/'))[-1]
            self.name_edit.setText(repo.removesuffix('.git'))
        self.refresh()

    def on_name_edited(self, text):
        self.name_edited = bool(text)

    def on_type_activated(self, index):
        if index != self.type_combo.count() - 1:
            self.type_index = index
            return
        self.type_combo.setCurrentIndex(self.type_index)
        dialog = NewProjectTypeDialog(self)
        dialog.accepted.connect(
            lambda: self.add_new_type(dialog.name, dialog.description)
        )
        dialog.open()

    def add_new_type(self, name, description):
        if self.new_type_index is not None:
            self.type_combo.removeItem(self.new_type_index)
        self.new_type_index = self.type_combo.count() - 2
        self.new_type_name = name
        self.new_type_description = description
        self.type_combo.insertItem(self.new_type_index, name or 'New type')
        self.type_combo.setCurrentIndex(self.new_type_index)
        self.type_index = self.new_type_index

    def validation_error(self):
        name = self.name_edit.text().strip()
        if self.is_clone() and not self.url_edit.text().strip():
            return ''
        if not name:
            return ''
        if '/' in name or '\\' in name or name in ('.', '..'):
            return 'The name can\'t contain slashes.'
        if os.path.exists(self.target_path()):
            return 'A folder with this name already exists.'
        return ''

    def refresh(self):
        clone = self.is_clone()
        self.url_field.setVisible(clone)
        self.create_btn.setText('Clone' if clone else 'Create')

        name = self.name_edit.text().strip()
        location = self.target_path() if name else self.projects_dir + os.sep
        home = os.path.expanduser('~')
        if location.startswith(home + os.sep):
            location = '~' + location[len(home):]
        self.location_lbl.setText(f'Location: {location}')

        error = self.validation_error()
        self.show_error(error)
        self.create_btn.setEnabled(
            bool(name) and not error
            and (not clone or bool(self.url_edit.text().strip()))
        )
        self.fit()

    def set_busy(self, busy):
        for widget in (self.empty_btn, self.clone_btn, self.url_edit, self.name_edit, self.type_combo):
            widget.setEnabled(not busy)
        self.progress_bar.setVisible(busy)
        self.status_lbl.setVisible(busy)
        if busy:
            self.create_btn.setEnabled(False)
            self.progress_bar.setRange(0, 0)
            self.status_lbl.setText('Starting clone...')
        else:
            self.refresh()

    @qasync.asyncSlot()
    async def on_create(self):
        self.name = self.name_edit.text().strip()
        self.path = self.target_path()
        self.project_type = self.type_combo.currentData()
        if self.type_combo.currentIndex() == self.new_type_index:
            self.project_type = 'general'
        else:
            self.new_type_name = self.new_type_description = ''
        if not self.is_clone():
            os.makedirs(self.path)
            self.accept()
            return

        self.clone_output = ''
        self.show_error('')
        self.set_busy(True)
        token = await github.get_token()
        auth_args = []
        if token:
            env = self.process.processEnvironment()
            env.insert('AP_GITHUB_TOKEN', token)
            self.process.setProcessEnvironment(env)
            auth_args = vcs.github_auth_args()
        self.process.start(
            'git',
            [*auth_args, 'clone', '--progress', self.url_edit.text().strip(), self.path],
        )

    def on_clone_output(self):
        text = self.process.readAllStandardOutput().data().decode(errors='replace')
        self.clone_output += text
        lines = [ln.strip() for ln in re.split(r'[\r\n]', text) if ln.strip()]
        if not lines:
            return
        status = lines[-1].removeprefix('remote: ')
        self.status_lbl.setText(status)
        percent = re.search(r'(\d+)%', status)
        if percent:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(int(percent.group(1)))
        else:
            self.progress_bar.setRange(0, 0)

    def on_clone_finished(self, exit_code, exit_status):
        if self.cancelled:
            super().reject()
            return
        if exit_status == QProcess.NormalExit and exit_code == 0:
            self.accept()
            return
        self.set_busy(False)
        lines = [ln.strip() for ln in re.split(r'[\r\n]', self.clone_output) if ln.strip()]
        fatal = [ln for ln in lines if ln.startswith(('fatal:', 'error:'))]
        message = (fatal or lines or ['git clone failed'])[-1]
        if 'terminal prompts disabled' in message:
            message = ('Repository not found, or it is private and git has '
                       'no credentials for it.')
        message = message.removeprefix('fatal: ').removeprefix('error: ')
        self.show_error(message[:1].upper() + message[1:])

    def on_clone_error(self, error):
        if error == QProcess.FailedToStart:
            self.set_busy(False)
            self.show_error('Git is not installed or not on your PATH.')

    def reject(self):
        if self.process.state() != QProcess.NotRunning:
            self.cancelled = True
            self.status_lbl.setText('Cancelling...')
            self.process.terminate()
            return
        super().reject()
