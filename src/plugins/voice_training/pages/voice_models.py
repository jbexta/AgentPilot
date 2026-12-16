import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QFileDialog, QLabel,
    QPlainTextEdit, QProgressBar, QPushButton, QTreeWidget, QTreeWidgetItem,
)

from gui import system
from gui.gui_utils.helpers import find_ancestor_tree_item_id
from gui.gui_utils.icon_button import IconButton
from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout
from gui.widgets.config_db_tree import ConfigDBTree
from gui.widgets.config_fields import ConfigFields
from gui.widgets.config_joined import ConfigJoined
from gui.widgets.config_json_tree import ConfigJsonTree
from gui.widgets.config_tabs import ConfigTabs
from gui.widgets.config_widget import ConfigWidget
from utils.helpers import exec_non_modal, set_module_type
from utils.media import play_file

WHISPER_MODELS = (
    'large-v3-turbo', 'large-v3', 'medium', 'small', 'base', 'tiny')


class ReviewTree(ConfigJsonTree):
    """A list filled by processing: rows can be removed, not added."""
    play_key = ''

    def __init__(self, parent, **kwargs):
        super().__init__(
            parent=parent,
            extra_buttons=[{
                'text': 'Play',
                'icon_path': ':/resources/icon-run.png',
                'target': self.play_selected,
            }],
            **kwargs,
        )
        for button in self.tree_buttons.schema:
            if button['text'] == 'Add':
                button['visibility_predicate'] = False
        self.tree_buttons.reload_predicates()

    def set_height(self):
        pass

    def play_selected(self):
        item = self.tree.currentItem()
        if item is None:
            return
        rel = item.data(0, Qt.UserRole + 1)[self.play_key]
        item_id = find_ancestor_tree_item_id(self)
        play_file(os.path.join(
            system.manager.voice_training.job_dir(item_id), rel))


class SourceFiles(ConfigWidget):
    """The voice's audio files, and its links still downloading."""

    def __init__(self, parent):
        super().__init__(parent=parent)
        self.shown = None
        self.bars = {}  # url: progress bar of its download row

        toolbar = CHBoxLayout()
        for text, icon, target in (
                ('Add URLs', 'link', self.add_urls),
                ('Add files', 'files', self.add_files),
                ('Remove', 'minus', self.remove_selected)):
            toolbar.addWidget(IconButton(
                parent=self, icon_path=f':/resources/icon-{icon}.png',
                text=text, target=target))
        toolbar.addStretch(1)

        self.files = QTreeWidget(self)
        self.files.setHeaderLabels(['Name', 'Location'])
        self.files.setRootIsDecorated(False)
        self.files.setSelectionMode(QAbstractItemView.ExtendedSelection)

        self.layout = CVBoxLayout(self)
        self.layout.addLayout(toolbar)
        self.layout.addWidget(self.files)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.load)
        self.timer.start(1000)

    def load(self):
        if not self.isVisible():
            return
        item_id = find_ancestor_tree_item_id(self)
        if item_id is None:
            return
        manager = system.manager.voice_training
        sources = manager.sources(item_id)
        downloads = manager.downloads.get(item_id, {})
        shown = (item_id, [s['path'] for s in sources], list(downloads))
        if shown != self.shown:
            self.shown = shown
            self.show_rows(sources, downloads)

        for url, bar in self.bars.items():
            label, done, total = downloads[url]
            bar.setFormat(f'{label}  %p%' if total else label)
            bar.setRange(0, total and 100)
            if total:
                bar.setValue(done * 100 // total)

    def show_rows(self, sources, downloads):
        self.files.clear()
        self.bars = {}
        for source in sources:
            item = QTreeWidgetItem([source['title'], source['path']])
            item.setData(0, Qt.UserRole, source['path'])
            item.setToolTip(1, source['path'])
            self.files.addTopLevelItem(item)
        for url in downloads:
            item = QTreeWidgetItem([url, ''])
            item.setFlags(Qt.ItemIsEnabled)
            self.files.addTopLevelItem(item)
            self.bars[url] = QProgressBar(self.files)
            self.files.setItemWidget(item, 1, self.bars[url])

    def add_urls(self):
        dlg = QDialog(self)
        dlg.setObjectName('addUrlsDialog')
        dlg.setWindowTitle('Add URLs')
        dlg.setFixedWidth(520)
        title = QLabel('Add URLs', dlg)
        title.setObjectName('newItemTitle')
        label = QLabel('One link per line', dlg)
        label.setProperty('class', 'new-item-label')
        edit = QPlainTextEdit(dlg)
        edit.setPlaceholderText(
            'Anything yt-dlp can download, including playlists')
        buttons = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel, dlg)
        ok_btn = buttons.button(QDialogButtonBox.Ok)
        ok_btn.setText('Add')
        ok_btn.setEnabled(False)
        for btn in buttons.buttons():
            btn.setIcon(QIcon())
        edit.textChanged.connect(
            lambda: ok_btn.setEnabled(bool(edit.toPlainText().strip())))
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        layout = CVBoxLayout(dlg)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.addWidget(title)
        layout.addSpacing(16)
        layout.addWidget(label)
        layout.addSpacing(6)
        layout.addWidget(edit)
        layout.addSpacing(18)
        layout.addWidget(buttons)
        if exec_non_modal(dlg) != QDialog.Accepted:
            return
        urls = [line.strip() for line in edit.toPlainText().splitlines()
                if line.strip()]
        system.manager.voice_training.add_urls(
            find_ancestor_tree_item_id(self), urls)
        self.load()

    def add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, 'Add files', os.path.expanduser('~'),
            'Audio and video (*.wav *.mp3 *.flac *.ogg *.opus *.m4a *.aac '
            '*.webm *.mp4 *.mkv *.mov);;All files (*)')
        if not paths:
            return
        system.manager.voice_training.add_files(
            find_ancestor_tree_item_id(self), paths)
        self.load()

    def remove_selected(self):
        paths = {item.data(0, Qt.UserRole)
                 for item in self.files.selectedItems()}
        if not paths:
            return
        system.manager.voice_training.remove_sources(
            find_ancestor_tree_item_id(self), paths)
        self.load()


class JobStatus(ConfigWidget):
    """The voice's current stage, progress and log, refreshed while shown."""

    def __init__(self, parent):
        super().__init__(parent=parent)
        self.label = QLabel(self)
        self.bar = QProgressBar(self)
        self.text = QPlainTextEdit(self)
        self.text.setReadOnly(True)
        self.layout = CVBoxLayout(self)
        self.layout.addWidget(self.label)
        self.layout.addWidget(self.bar)
        self.layout.addWidget(self.text)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.load)
        self.timer.start(2000)

    def load(self):
        if not self.isVisible():
            return
        item_id = find_ancestor_tree_item_id(self)
        if item_id is None:
            return
        manager = system.manager.voice_training
        label, percent = manager.progress(item_id)
        self.label.setText(label)
        self.bar.setVisible(percent is not False)
        if percent is None:
            self.bar.setRange(0, 0)
        elif percent is not False:
            self.bar.setRange(0, 100)
            self.bar.setValue(percent)

        text = manager.status_text(item_id)
        if text != self.text.toPlainText():
            self.text.setPlainText(text)
            scrollbar = self.text.verticalScrollBar()
            scrollbar.setValue(scrollbar.maximum())


@set_module_type('Pages')
class Page_Voice_Training(ConfigDBTree):
    display_name = 'Voice training'
    icon_path = ':/resources/icon-mic.png'
    page_type = 'any'

    def __init__(self, parent):
        super().__init__(
            parent=parent,
            manager='voice_training',
            query="""
                SELECT
                    name,
                    id,
                    COALESCE(json_extract(metadata, '$.status'), 'new'),
                    folder_id
                FROM voice_models
                ORDER BY pinned DESC, ordr, name COLLATE NOCASE""",
            schema=[
                {
                    'text': 'Name',
                    'key': 'name',
                    'type': str,
                    'stretch': True,
                },
                {
                    'text': 'id',
                    'key': 'id',
                    'type': int,
                    'visible': False,
                },
                {
                    'text': 'Status',
                    'key': 'status',
                    'type': str,
                    'width': 80,
                },
            ],
            add_item_options={'title': 'Add Voice Model',
                              'prompt': 'Enter a name for the voice:'},
            del_item_options={'title': 'Delete Voice Model',
                              'prompt': 'Delete this voice model? Its '
                                        'files in the work directory are '
                                        'kept.'},
            readonly=False,
            layout_type='horizontal',
            folder_key='voice_models',
            config_widget=self.Voice_Model_Widget(parent=self),
            searchable=True,
        )

    class Voice_Model_Widget(ConfigTabs):
        def __init__(self, parent):
            super().__init__(parent=parent)
            self.propagate_config = True
            self.pages = {
                'Sources': self.Sources(parent=self),
                'Transcripts': self.Transcripts(parent=self),
                'Training': self.Training(parent=self),
            }

        class Sources(ConfigJoined):
            def __init__(self, parent):
                super().__init__(parent=parent)
                self.widgets = [
                    SourceFiles(parent=self),
                    self.Fields(parent=self),
                    self.Actions(parent=self),
                    JobStatus(parent=self),
                ]

            class Actions(ConfigWidget):
                def __init__(self, parent):
                    super().__init__(parent=parent)
                    process_btn = QPushButton('Process', self)
                    process_btn.setProperty('primary', True)
                    process_btn.setToolTip(
                        'Clean, split by speaker and transcribe the files. '
                        'Steps already done for a file are reused. '
                        'Replaces the speaker and transcript lists.')
                    process_btn.clicked.connect(
                        lambda: system.manager.voice_training.process(
                            find_ancestor_tree_item_id(self)))
                    stop_btn = QPushButton('Stop', self)
                    stop_btn.clicked.connect(
                        lambda: system.manager.voice_training.stop(
                            find_ancestor_tree_item_id(self)))
                    self.layout = CHBoxLayout(self)
                    self.layout.setSpacing(8)
                    self.layout.addWidget(process_btn)
                    self.layout.addWidget(stop_btn)
                    self.layout.addStretch(1)

            class Fields(ConfigFields):
                def __init__(self, parent):
                    super().__init__(parent=parent)
                    self.schema = [
                        {
                            'text': 'Isolate vocals',
                            'type': bool,
                            'default': True,
                            'tooltip': 'Remove music and background noise '
                                       'with Demucs.',
                        },
                        {
                            'text': 'Separate speakers',
                            'key': 'diarize',
                            'type': bool,
                            'default': True,
                            'tooltip': 'Split the audio by speaker with '
                                       'pyannote. Needs a "HuggingFace" API '
                                       'key.',
                        },
                        {
                            'text': 'Whisper model',
                            'type': WHISPER_MODELS,
                            'default': 'large-v3-turbo',
                        },
                        {
                            'text': 'Language',
                            'type': str,
                            'default': '',
                            'tooltip': 'Language code such as en, empty to '
                                       'detect it.',
                        },
                        {
                            'text': 'Max clip length',
                            'type': int,
                            'minimum': 5,
                            'maximum': 29,
                            'default': 15,
                            'tooltip': 'Seconds. Longer segments are '
                                       'dropped. F5-TTS skips clips over '
                                       '30 seconds.',
                        },
                    ]

        class Transcripts(ConfigJoined):
            def __init__(self, parent):
                super().__init__(parent=parent)
                self.speakers = self.Speakers(parent=self)
                self.clips = self.Clips(parent=self)
                self.widgets = [
                    self.speakers,
                    self.Filters(parent=self),
                    self.clips,
                ]

            class Speakers(ReviewTree):
                play_key = 'sample'

                def __init__(self, parent):
                    super().__init__(
                        parent=parent,
                        conf_namespace='speakers',
                        schema=[
                            {
                                'text': 'Use',
                                'key': 'include',
                                'type': bool,
                                'width': 40,
                                'default': False,
                            },
                            {
                                'text': 'Speaker',
                                'key': 'speaker',
                                'type': str,
                                'width': 100,
                                'default': '',
                            },
                            {
                                'text': 'Source',
                                'key': 'source',
                                'type': str,
                                'stretch': True,
                                'default': '',
                            },
                            {
                                'text': 'Clips',
                                'key': 'clips',
                                'type': str,
                                'width': 50,
                                'default': '',
                            },
                            {
                                'text': 'Minutes',
                                'key': 'minutes',
                                'type': str,
                                'width': 60,
                                'default': '',
                            },
                        ],
                        del_item_options={
                            'title': 'Remove Speaker',
                            'prompt': 'Remove this speaker from the list?',
                        },
                    )

                def update_config(self):
                    super().update_config()
                    self.parent.clips.show_used_speakers()

            class Filters(ConfigFields):
                def __init__(self, parent):
                    super().__init__(parent=parent)
                    self.schema = [
                        {
                            'text': 'Min clip length',
                            'type': float,
                            'minimum': 0.0,
                            'maximum': 20.0,
                            'default': 2.0,
                            'row_key': 'filters',
                        },
                        {
                            'text': 'Min confidence',
                            'type': float,
                            'minimum': 0.0,
                            'maximum': 1.0,
                            'default': 0.6,
                            'row_key': 'filters',
                        },
                        {
                            'text': 'Apply filters',
                            'type': 'button',
                            'target': self.apply_filters,
                            'label_position': None,
                            'row_key': 'filters',
                            'tooltip': 'Tick only the clips at least this '
                                       'long and confident. Untick any '
                                       'others by hand.',
                        },
                    ]

                def apply_filters(self):
                    config = self.get_config()
                    tree = self.parent.clips
                    for i in range(tree.tree.topLevelItemCount()):
                        item = tree.tree.topLevelItem(i)
                        row = item.data(0, Qt.UserRole + 1)
                        tree.tree.itemWidget(item, 0).set_value(
                            float(row['seconds']) >= config['min_clip_length']
                            and float(row['confidence'])
                            >= config['min_confidence'])
                    tree.update_config()

            class Clips(ReviewTree):
                play_key = 'file'

                def __init__(self, parent):
                    super().__init__(
                        parent=parent,
                        conf_namespace='clips',
                        schema=[
                            {
                                'text': 'Use',
                                'key': 'include',
                                'type': bool,
                                'width': 40,
                                'default': False,
                            },
                            {
                                'text': 'Transcript',
                                'key': 'text',
                                'type': str,
                                'stretch': True,
                                'default': '',
                            },
                            {
                                'text': 'Secs',
                                'key': 'seconds',
                                'type': str,
                                'width': 45,
                                'default': '',
                            },
                            {
                                'text': 'Conf',
                                'key': 'confidence',
                                'type': str,
                                'width': 45,
                                'default': '',
                            },
                        ],
                        del_item_options={
                            'title': 'Remove Clip',
                            'prompt': 'Remove this clip from the dataset?',
                        },
                    )

                def load(self):
                    super().load()
                    self.show_used_speakers()

                def show_used_speakers(self):
                    """Only list the clips of the speakers in use."""
                    speakers = {
                        row['key'] for row in self.parent.speakers
                        .get_config()['speakers.data']
                        if row['include']}
                    for i in range(self.tree.topLevelItemCount()):
                        item = self.tree.topLevelItem(i)
                        row = item.data(0, Qt.UserRole + 1)
                        item.setHidden(row['speaker'] not in speakers)

        class Training(ConfigJoined):
            def __init__(self, parent):
                super().__init__(parent=parent)
                self.widgets = [
                    self.Settings(parent=self),
                    JobStatus(parent=self),
                ]

            class Settings(ConfigFields):
                def __init__(self, parent):
                    super().__init__(parent=parent)
                    self.schema = [
                        {
                            'text': 'Epochs',
                            'type': int,
                            'minimum': 1,
                            'maximum': 10000,
                            'default': 100,
                        },
                        {
                            'text': 'Learning rate',
                            'type': str,
                            'default': '1e-5',
                        },
                        {
                            'text': 'Batch size',
                            'type': int,
                            'minimum': 500,
                            'maximum': 100000,
                            'default': 3200,
                            'tooltip': 'Audio frames per GPU batch. About '
                                       '3200 for 8GB of GPU memory, 9600 '
                                       'for 24GB.',
                        },
                        {
                            'text': 'Warmup updates',
                            'type': int,
                            'minimum': 0,
                            'maximum': 100000,
                            'default': 200,
                        },
                        {
                            'text': 'Train',
                            'type': 'button',
                            'target': lambda: system.manager.voice_training
                            .train(find_ancestor_tree_item_id(self)),
                            'label_position': None,
                            'row_key': 'actions',
                            'tooltip': 'Fine-tune F5-TTS from scratch on the '
                                       'ticked clips of the speakers in use.',
                        },
                        {
                            'text': 'Resume',
                            'type': 'button',
                            'target': lambda: system.manager.voice_training
                            .train(find_ancestor_tree_item_id(self),
                                   resume=True),
                            'label_position': None,
                            'row_key': 'actions',
                            'tooltip': 'Carry on from the last checkpoint, '
                                       'e.g. after stopping or raising the '
                                       'epochs.',
                        },
                        {
                            'text': 'Stop',
                            'type': 'button',
                            'target': lambda: system.manager.voice_training
                            .stop(find_ancestor_tree_item_id(self)),
                            'label_position': None,
                            'row_key': 'actions',
                        },
                    ]
