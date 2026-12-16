import asyncio
import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile
import threading
import time
from functools import partial
from typing import Any, Dict, List

import numpy as np
from PIL import Image
from moviepy import VideoFileClip, AudioFileClip

from PySide6.QtWidgets import (
    QApplication, QInputDialog, QProgressDialog, QComboBox, QHBoxLayout, QSlider, QVBoxLayout, QWidget, QSplitter, QLabel,
    QPushButton, QGraphicsView, QGraphicsScene, QGraphicsRectItem,
    QDoubleSpinBox, QFileDialog, QMessageBox, QGraphicsItem, QGraphicsLineItem,
    QGraphicsItemGroup, QGraphicsPixmapItem, QDialog, QProgressBar, QTabWidget,
    QTreeWidget, QTreeWidgetItem, QAbstractItemView,
    QListWidget, QListWidgetItem, QPlainTextEdit
)
from PySide6.QtCore import (
    QRectF, Qt, Signal, QUrl, QPointF, Slot, QTimer, QObject, QMimeData, QSize, QThread
)
from PySide6.QtGui import (
    QColor, QIcon, QImage, QKeySequence, QPen, QBrush, QPixmap, QPainter,
    QPainterPath, QLinearGradient, QDrag
)
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput

from gui.gui_utils.helpers import clear_layout, colorize_pixmap, find_main, get_member_settings_class
from gui.gui_utils.custom_menu import CustomMenu
from gui.gui_utils.layouts import CVBoxLayout, CHBoxLayout
from gui.gui_utils.icon_button import IconButton
from gui import system
from gui.widgets.config_widget import ConfigWidget
from gui.widgets.config_side_tabs import ConfigSideTabs
from utils import sql
from plugins.workflows.widgets.workflow_settings import HeaderFields
from gui.widgets.config_fields import ConfigFields
from gui.widgets.collections_widget import CollectionsWidget
from utils.helpers import set_module_type, block_signals, display_message_box, get_text
from utils.media import get_media_type_from_ext, get_ffmpeg_exe, get_media_icon_path, ALL_MEDIA_EXTS, AUDIO_EXTS, IMAGE_EXTS, VIDEO_EXTS


STUDIO_CLIPS_MIME_PREFIX = 'STUDIO_CLIPS:'
RECENT_FILES_FIELD = 'video_studio_recent_files'
TRACK_HEIGHT = 60  # height of a timeline track row, in scene units
CLIP_HEIGHT = 50

DIALOG_FLAGS = (
    Qt.Window
    | Qt.WindowTitleHint
    | Qt.WindowSystemMenuHint
    | Qt.WindowCloseButtonHint
    | Qt.WindowStaysOnTopHint
)


def confirm(title: str, text: str) -> bool:
    """Ask a yes/no question, returning whether the user answered yes."""
    reply = display_message_box(
        icon=QMessageBox.Question,
        title=title,
        text=text,
        buttons=QMessageBox.Yes | QMessageBox.No,
    )
    return reply == QMessageBox.Yes


def button_row(*buttons) -> QWidget:
    """Right-aligned row of dialog buttons, from (text, slot) pairs."""
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addStretch()
    for text, slot in buttons:
        btn = QPushButton(text)
        btn.clicked.connect(slot)
        layout.addWidget(btn)
    return row


def icon_bar(parent, buttons) -> CHBoxLayout:
    """Left-aligned row of small icon buttons, from (icon_path, tooltip, slot) tuples."""
    bar = CHBoxLayout()
    for icon_path, tooltip, slot in buttons:
        btn = IconButton(parent=parent, icon_path=icon_path, size=18)
        btn.setToolTip(tooltip)
        btn.clicked.connect(slot)
        bar.addWidget(btn)
    bar.addStretch(1)
    return bar


def format_timecode(frame: int, fps: float) -> str:
    """Format a frame as 'HH:MM:SS.CC (F###)'."""
    t = frame / fps
    return f"{int(t // 3600):02d}:{int(t % 3600 // 60):02d}:{int(t % 60):02d}.{int(t % 1 * 100):02d} (F{frame})"


def load_image_frame(filepath: str):
    """Load an image file as an RGB numpy array, or None if unreadable."""
    img = QImage(filepath)
    if img.isNull():
        return None
    img = img.convertToFormat(QImage.Format_RGB888)
    # Rows are padded to a 4-byte boundary, so stride by
    # bytesPerLine and trim the padding.
    return np.frombuffer(img.bits(), dtype=np.uint8).reshape(
        img.height(), img.bytesPerLine()
    )[:, :img.width() * 3].reshape(img.height(), img.width(), 3).copy()


# Module-level lazy-init semaphore for limiting concurrent ffmpeg thumbnail extractions
_thumbnail_semaphore = None


def _get_thumbnail_semaphore():
    """Lazy-init asyncio.Semaphore(2) for thumbnail concurrency."""
    global _thumbnail_semaphore
    if _thumbnail_semaphore is None:
        _thumbnail_semaphore = asyncio.Semaphore(2)
    return _thumbnail_semaphore


def _get_thumbnail_cache_dir():
    """Return (and create) the disk cache directory for thumbnails."""
    cache_dir = os.path.join(tempfile.gettempdir(), 'agentpilot_thumb_cache')
    os.makedirs(cache_dir, exist_ok=True)
    return cache_dir


def _thumb_cache_key(filepath, frame_num, thumb_height):
    """Return the disk cache filename for a specific thumbnail."""
    path_hash = hashlib.md5(filepath.encode()).hexdigest()[:12]
    return f'{path_hash}_{frame_num}_{thumb_height}.jpg'


def frame_to_time(frame: int, fps: float) -> float:
    """Convert frame number to time in seconds."""
    return frame / fps


def time_to_frame(time_seconds: float, fps: float) -> int:
    """Convert time in seconds to frame number."""
    return int(time_seconds * fps)


class _FileDragTree(QTreeWidget):
    """Tree whose items drag out as file URLs (droppable onto the timeline)."""

    def startDrag(self, supportedActions):
        item = self.currentItem()
        if item is None:
            return
        filepath = item.data(0, Qt.UserRole)
        if not filepath or not os.path.exists(filepath):
            return
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(filepath)])
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.CopyAction)


class MediaCollectionPanel(QWidget):
    """A global library of named items (scenes / characters), each holding
    labeled files.

    Stored purely on the filesystem under ``collections/<category>/<item>/``,
    so the same scenes / characters are available to every project. The file's
    label is its filename (``front.png`` -> label ``front``). Nothing is written
    to the ``.agpm`` project file.
    """

    def __init__(self, parent, category):
        super().__init__(parent)
        self.studio = parent
        self.category = category
        self.base_path = os.path.join('collections', category)
        os.makedirs(self.base_path, exist_ok=True)

        layout = CVBoxLayout(self)
        splitter = QSplitter(Qt.Horizontal)
        layout.addWidget(splitter)

        # --- Left: items (one directory per item) ---
        items_container = QWidget()
        items_layout = CVBoxLayout(items_container)
        items_layout.addLayout(icon_bar(self, [
            (':/resources/icon-new.png', f'Add {category[:-1]}', self.add_item),
            (':/resources/icon-minus.png', f'Delete {category[:-1]}', self.delete_item),
        ]))
        self.items_tree = QTreeWidget()
        self.items_tree.setHeaderHidden(True)
        self.items_tree.itemSelectionChanged.connect(self.load_files)
        self.items_tree.itemChanged.connect(self.on_item_renamed)
        items_layout.addWidget(self.items_tree)
        splitter.addWidget(items_container)

        # --- Right: labeled files of the selected item ---
        files_container = QWidget()
        files_layout = CVBoxLayout(files_container)
        files_layout.addLayout(icon_bar(self, [
            (':/resources/icon-new.png', 'Add file', self.add_file),
            (':/resources/icon-minus.png', 'Remove file', self.delete_file),
        ]))
        self.files_tree = _FileDragTree()
        self.files_tree.setHeaderHidden(True)
        self.files_tree.setDragEnabled(True)
        self.files_tree.setDragDropMode(QAbstractItemView.DragOnly)
        self.files_tree.itemChanged.connect(self.on_file_relabeled)
        files_layout.addWidget(self.files_tree)
        splitter.addWidget(files_container)
        splitter.setSizes([200, 400])

        self.load_items()

    def current_item_path(self):
        item = self.items_tree.currentItem()
        return item.data(0, Qt.UserRole) if item else None

    def showEvent(self, event):
        # Reload from disk whenever the tab becomes visible so external changes
        # (renames, added/removed files or folders) are reflected.
        super().showEvent(event)
        self._reload()

    def load_items(self):
        with block_signals(self.items_tree):
            self.items_tree.clear()
            self._populate_dir(self.base_path, self.items_tree.invisibleRootItem())
            self.items_tree.expandAll()
        self.files_tree.clear()

    def _populate_dir(self, dir_path, parent_node):
        """Recursively add subdirectories of ``dir_path`` as tree nodes.

        A directory containing subdirectories is shown as a folder (folder
        icon); a leaf directory is an item (no icon) whose media files appear
        in the side panel when selected.
        """
        for name in sorted(os.listdir(dir_path)):
            path = os.path.join(dir_path, name)
            if not os.path.isdir(path):
                continue
            node = QTreeWidgetItem([name])
            node.setData(0, Qt.UserRole, path)
            node.setFlags(node.flags() | Qt.ItemIsEditable)
            has_subdir = any(
                os.path.isdir(os.path.join(path, c)) for c in os.listdir(path)
            )
            if has_subdir:
                node.setIcon(0, QIcon(colorize_pixmap(QPixmap(':/resources/icon-folder.png'))))
            parent_node.addChild(node)
            self._populate_dir(path, node)

    def _find_node_by_path(self, path):
        def walk(node):
            for i in range(node.childCount()):
                child = node.child(i)
                if child.data(0, Qt.UserRole) == path:
                    return child
                found = walk(child)
                if found:
                    return found
            return None
        return walk(self.items_tree.invisibleRootItem())

    def _reload(self, select_item_path=None):
        """Rebuild the items tree from disk, restoring selection by path."""
        if select_item_path is None:
            cur = self.items_tree.currentItem()
            select_item_path = cur.data(0, Qt.UserRole) if cur else None
        self.load_items()
        if select_item_path:
            node = self._find_node_by_path(select_item_path)
            if node:
                self.items_tree.setCurrentItem(node)  # -> load_files

    def load_files(self):
        with block_signals(self.files_tree):
            self.files_tree.clear()
            folder = self.current_item_path()
            if folder and os.path.isdir(folder):
                for fname in sorted(os.listdir(folder)):
                    fpath = os.path.join(folder, fname)
                    if not os.path.isfile(fpath):
                        continue
                    ext = os.path.splitext(fname)[1].lower()
                    if ext not in ALL_MEDIA_EXTS:
                        continue
                    label = os.path.splitext(fname)[0]
                    fitem = QTreeWidgetItem([label])
                    fitem.setData(0, Qt.UserRole, fpath)
                    fitem.setFlags(fitem.flags() | Qt.ItemIsEditable | Qt.ItemIsDragEnabled)
                    fitem.setIcon(0, QIcon(colorize_pixmap(QPixmap(get_media_icon_path(ext=ext)))))
                    self.files_tree.addTopLevelItem(fitem)

    def add_item(self):
        # Create a directory under the selected node (or at the root). A new
        # leaf is an item; nesting one inside another turns the parent into a
        # folder. Either way it maps to a real directory under collections/.
        parent_path = self.current_item_path() or self.base_path
        name, ok = get_text(self, 'New', 'Name:')
        if not ok or not name:
            return
        new_path = os.path.join(parent_path, name)
        if os.path.exists(new_path):
            QMessageBox.warning(self, 'Error', 'An item with that name already exists.')
            return
        os.makedirs(new_path)
        self._reload(select_item_path=new_path)

    def delete_item(self):
        item = self.items_tree.currentItem()
        if item is None or not confirm('Delete', f"Delete '{item.text(0)}' and everything inside it?"):
            return
        shutil.rmtree(item.data(0, Qt.UserRole), ignore_errors=True)
        self.load_items()

    def on_item_renamed(self, item):
        old_path = item.data(0, Qt.UserRole)
        new_name = item.text(0).strip()
        if not old_path or not new_name or not os.path.isdir(old_path):
            QTimer.singleShot(0, self._reload)
            return
        if new_name == os.path.basename(old_path):
            return
        new_path = os.path.join(os.path.dirname(old_path), new_name)
        if os.path.exists(new_path):
            QMessageBox.warning(self, 'Error', 'An item with that name already exists.')
            QTimer.singleShot(0, self._reload)
            return
        os.rename(old_path, new_path)
        QTimer.singleShot(0, lambda: self._reload(select_item_path=new_path))

    def add_file(self):
        folder = self.current_item_path()
        if not folder:
            QMessageBox.information(self, 'Add File', f'Select a {self.category[:-1]} first.')
            return
        filters = [
            'Media Files (*.mp4 *.avi *.mov *.mkv *.webm *.png *.jpg *.jpeg '
            '*.gif *.bmp *.webp *.mp3 *.wav *.flac *.ogg *.m4a *.aac)',
            'All Files (*)',
        ]
        src, _ = QFileDialog.getOpenFileName(self, 'Add File', '', ';;'.join(filters))
        if not src:
            return
        ext = os.path.splitext(src)[1].lower()
        default_label = os.path.splitext(os.path.basename(src))[0]
        label, ok = get_text(self, 'File Label', 'Label:', text=default_label)
        if not ok or not label:
            return
        dest = os.path.join(folder, f'{label}{ext}')
        counter = 1
        while os.path.exists(dest):
            dest = os.path.join(folder, f'{label}_{counter}{ext}')
            counter += 1
        shutil.copy2(src, dest)
        self.load_files()

    def delete_file(self):
        item = self.files_tree.currentItem()
        if item is None or not confirm('Remove File', f"Remove '{item.text(0)}'?"):
            return
        try:
            os.remove(item.data(0, Qt.UserRole))
        except OSError:
            pass
        self.load_files()

    def on_file_relabeled(self, item):
        old_path = item.data(0, Qt.UserRole)
        new_label = item.text(0).strip()
        if not old_path or not new_label or not os.path.isfile(old_path):
            QTimer.singleShot(0, self.load_files)
            return
        if new_label == os.path.splitext(os.path.basename(old_path))[0]:
            return
        ext = os.path.splitext(old_path)[1]
        new_path = os.path.join(os.path.dirname(old_path), f'{new_label}{ext}')
        if os.path.exists(new_path):
            QMessageBox.warning(self, 'Error', 'A file with that label already exists.')
            QTimer.singleShot(0, self.load_files)
            return
        os.rename(old_path, new_path)
        QTimer.singleShot(0, lambda: self._reload_files(new_label))

    def _reload_files(self, select_label):
        self.load_files()
        matches = self.files_tree.findItems(select_label, Qt.MatchExactly)
        if matches:
            self.files_tree.setCurrentItem(matches[0])


class StoryboardPanel(QWidget):
    """Per-project shot list. An ordered grid of panel "cards", each
    referencing a scene from ``collections/scenes/`` plus a chosen still image
    and a free-text description.

    Panels are serialized into the ``.agpm`` project file under ``storyboard``
    (a list of ``{scene, image, description}`` dicts, in shot order). Scene /
    image references are stored relative to ``collections/scenes/`` so they
    stay valid across projects (collections are global).
    """

    THUMB_W = 160
    THUMB_H = 90
    NONE = '(none)'
    _ROLE = Qt.UserRole

    def __init__(self, parent):
        super().__init__(parent)
        self.studio = parent
        self.scenes_root = os.path.join('collections', 'scenes')
        self._loading = False

        layout = CVBoxLayout(self)
        splitter = QSplitter(Qt.Horizontal)
        layout.addWidget(splitter)

        # --- Left: toolbar + thumbnail grid ---
        grid_container = QWidget()
        grid_layout = CVBoxLayout(grid_container)
        grid_layout.addLayout(icon_bar(self, [
            (':/resources/icon-new.png', 'Add panel', self.add_panel),
            (':/resources/icon-minus.png', 'Delete panel', self.delete_panel),
            (':/resources/icon-copy.png', 'Duplicate panel', self.duplicate_panel),
        ]))

        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setIconSize(QSize(self.THUMB_W, self.THUMB_H))
        self.grid.setGridSize(QSize(self.THUMB_W + 24, self.THUMB_H + 44))
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setMovement(QListWidget.Snap)
        self.grid.setWordWrap(True)
        self.grid.setSpacing(8)
        self.grid.setDragDropMode(QAbstractItemView.InternalMove)
        self.grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid.currentItemChanged.connect(self.on_panel_selected)
        self.grid.model().rowsMoved.connect(lambda *a: self.persist())
        grid_layout.addWidget(self.grid)
        splitter.addWidget(grid_container)

        # --- Right: detail editor for the selected panel ---
        self.editor = QWidget()
        editor_layout = CVBoxLayout(self.editor)
        editor_layout.setContentsMargins(8, 8, 8, 8)
        editor_layout.setSpacing(4)

        editor_layout.addWidget(QLabel('Scene'))
        self.scene_combo = QComboBox()
        self.scene_combo.currentIndexChanged.connect(self.on_scene_changed)
        editor_layout.addWidget(self.scene_combo)

        editor_layout.addWidget(QLabel('Image'))
        self.image_combo = QComboBox()
        self.image_combo.currentIndexChanged.connect(self.on_image_changed)
        editor_layout.addWidget(self.image_combo)

        self.btn_new_scene = QPushButton('New scene from image…')
        self.btn_new_scene.clicked.connect(self.new_scene_from_image)
        editor_layout.addWidget(self.btn_new_scene)

        editor_layout.addWidget(QLabel('Description'))
        self.description_edit = QPlainTextEdit()
        self.description_edit.textChanged.connect(self.on_description_changed)
        editor_layout.addWidget(self.description_edit, 1)

        splitter.addWidget(self.editor)
        splitter.setSizes([520, 260])
        self.editor.setEnabled(False)

    # ---------- scene / image discovery ----------
    def _list_scenes(self):
        """Return relative paths of scene folders containing >=1 media file."""
        scenes = []
        if not os.path.isdir(self.scenes_root):
            return scenes
        for dirpath, _dirs, files in os.walk(self.scenes_root):
            if any(os.path.splitext(f)[1].lower() in ALL_MEDIA_EXTS for f in files):
                rel = os.path.relpath(dirpath, self.scenes_root)
                if rel != '.':
                    scenes.append(rel)
        return sorted(scenes)

    def _list_images(self, scene_rel):
        if not scene_rel:
            return []
        folder = os.path.join(self.scenes_root, scene_rel)
        if not os.path.isdir(folder):
            return []
        return sorted(
            f for f in os.listdir(folder)
            if os.path.splitext(f)[1].lower() in IMAGE_EXTS
            and os.path.isfile(os.path.join(folder, f))
        )

    def _resolve_image_path(self, panel):
        """Absolute path of the panel's thumbnail image, or None."""
        scene = panel.get('scene', '')
        if not scene:
            return None
        image = panel.get('image', '')
        if not image:
            images = self._list_images(scene)
            image = images[0] if images else ''
        if not image:
            return None
        path = os.path.join(self.scenes_root, scene, image)
        return path if os.path.isfile(path) else None

    # ---------- thumbnail rendering ----------
    def _placeholder_pixmap(self, text):
        pm = QPixmap(self.THUMB_W, self.THUMB_H)
        pm.fill(QColor(45, 45, 45))
        painter = QPainter(pm)
        painter.setPen(QColor(150, 150, 150))
        painter.drawRect(0, 0, self.THUMB_W - 1, self.THUMB_H - 1)
        painter.drawText(pm.rect(), Qt.AlignCenter, text)
        painter.end()
        return pm

    def _panel_icon(self, panel):
        scene = panel.get('scene', '')
        if scene and not os.path.isdir(os.path.join(self.scenes_root, scene)):
            return QIcon(self._placeholder_pixmap('(missing)'))
        path = self._resolve_image_path(panel)
        if path:
            pm = QPixmap(path)
            if not pm.isNull():
                return QIcon(pm.scaled(
                    self.THUMB_W, self.THUMB_H,
                    Qt.KeepAspectRatio, Qt.SmoothTransformation,
                ))
            return QIcon(self._placeholder_pixmap('(missing)'))
        return QIcon(self._placeholder_pixmap('(blank)' if not scene else 'no image'))

    def _panel_label(self, panel):
        desc = (panel.get('description', '') or '').strip()
        if desc:
            return desc.splitlines()[0][:40]
        scene = panel.get('scene', '')
        return os.path.basename(scene) if scene else '(blank)'

    def _make_item(self, panel):
        item = QListWidgetItem(self._panel_icon(panel), self._panel_label(panel))
        item.setData(self._ROLE, dict(panel))
        item.setToolTip(panel.get('description', ''))
        return item

    def _refresh_item(self, item, panel):
        item.setIcon(self._panel_icon(panel))
        item.setText(self._panel_label(panel))
        item.setToolTip(panel.get('description', ''))

    # ---------- (de)serialization ----------
    def get_panels(self):
        return [
            dict(self.grid.item(i).data(self._ROLE))
            for i in range(self.grid.count())
        ]

    def load_panels(self, panels):
        self._loading = True
        self.grid.clear()
        for panel in (panels or []):
            self.grid.addItem(self._make_item(panel))
        self._loading = False
        self.editor.setEnabled(False)
        self._clear_editor()

    def persist(self):
        if not self._loading:
            self.studio.update_config()

    # ---------- editor wiring ----------
    def _current_panel(self):
        item = self.grid.currentItem()
        return item.data(self._ROLE) if item else None

    def _update_current(self, **changes):
        """Apply changes to the selected panel and persist, returning the panel (or None)."""
        item = self.grid.currentItem()
        if item is None:
            return None
        panel = item.data(self._ROLE)
        panel.update(changes)
        item.setData(self._ROLE, dict(panel))
        self._refresh_item(item, panel)
        self.persist()
        return panel

    def _clear_editor(self):
        with block_signals(self.scene_combo, self.image_combo, self.description_edit):
            self.scene_combo.clear()
            self.image_combo.clear()
            self.description_edit.setPlainText('')

    def on_panel_selected(self, current, _previous=None):
        if current is None:
            self.editor.setEnabled(False)
            self._clear_editor()
            return
        self.editor.setEnabled(True)
        panel = current.data(self._ROLE)
        with block_signals(self.scene_combo, self.image_combo, self.description_edit):
            self.scene_combo.clear()
            self.scene_combo.addItem(self.NONE, '')
            for rel in self._list_scenes():
                self.scene_combo.addItem(rel, rel)
            idx = self.scene_combo.findData(panel.get('scene', ''))
            self.scene_combo.setCurrentIndex(idx if idx >= 0 else 0)

            self._populate_image_combo(panel.get('scene', ''), panel.get('image', ''))
            self.description_edit.setPlainText(panel.get('description', ''))

    def _populate_image_combo(self, scene, selected_image):
        self.image_combo.clear()
        self.image_combo.addItem(self.NONE, '')
        for img in self._list_images(scene):
            self.image_combo.addItem(img, img)
        idx = self.image_combo.findData(selected_image)
        self.image_combo.setCurrentIndex(idx if idx >= 0 else 0)

    def on_scene_changed(self, _index):
        scene = self.scene_combo.currentData() or ''
        if self._update_current(scene=scene, image=''):  # reset image when scene changes
            with block_signals(self.image_combo):
                self._populate_image_combo(scene, '')

    def on_image_changed(self, _index):
        self._update_current(image=self.image_combo.currentData() or '')

    def on_description_changed(self):
        self._update_current(description=self.description_edit.toPlainText())

    # ---------- panel operations ----------
    def add_panel(self):
        item = self._make_item({'scene': '', 'image': '', 'description': ''})
        self.grid.addItem(item)
        self.grid.setCurrentItem(item)
        self.persist()

    def delete_panel(self):
        row = self.grid.currentRow()
        if row < 0:
            return
        self.grid.takeItem(row)
        self.persist()

    def duplicate_panel(self):
        panel = self._current_panel()
        if panel is None:
            return
        item = self._make_item(dict(panel))
        self.grid.insertItem(self.grid.currentRow() + 1, item)
        self.grid.setCurrentItem(item)
        self.persist()

    def new_scene_from_image(self):
        if self.grid.currentItem() is None:
            return
        filters = [
            'Image Files (*.png *.jpg *.jpeg *.gif *.bmp *.webp *.tiff)',
            'All Files (*)',
        ]
        src, _ = QFileDialog.getOpenFileName(self, 'Choose Image', '', ';;'.join(filters))
        if not src:
            return
        name, ok = get_text(self, 'New Scene', 'Scene name:')
        if not ok or not name:
            return
        scene_dir = os.path.join(self.scenes_root, name)
        if os.path.exists(scene_dir):
            QMessageBox.warning(self, 'Error', 'A scene with that name already exists.')
            return
        os.makedirs(scene_dir)
        stem, ext = os.path.splitext(os.path.basename(src))
        dest_name = f'{stem}{ext.lower()}'
        shutil.copy2(src, os.path.join(scene_dir, dest_name))

        self._update_current(scene=name, image=dest_name)
        self.on_panel_selected(self.grid.currentItem())  # refresh combos


@set_module_type('Studios')
class VideoStudio(ConfigWidget):
    """
    Full-featured video editor studio similar to Kdenlive.
    """
    associated_extensions = list(VIDEO_EXTS) + list(AUDIO_EXTS)

    def __init__(self, parent=None, full_screen=True):
        super().__init__(parent)
        self.main = find_main()
        self.current_clip = None
        self.full_screen = full_screen
        self.current_file_path = None  # Track currently open .agpm file

        # # Workflow backing store — each clip becomes a member
        # self.workflow = None
        # self._init_workflow()

        # Project Settings
        self.project_width = 1920
        self.project_height = 1080
        self.project_fps = 30

        self.layout = CVBoxLayout(self)

        # self.media_bin = MediaBin()
        self.timeline = TimelineView(self)
        self.timeline_toolbar = self.TimelineContextMenu(self)
        self.track_control_panel = TrackControlPanel(self)

        self.menubar = self.MenuBar(self)
        self.preview_panel = VideoPreviewPanel(self)
        self.scenes_panel = MediaCollectionPanel(self, 'scenes')
        self.characters_panel = MediaCollectionPanel(self, 'characters')
        self.collections_tabs = QTabWidget()
        self.collections_tabs.addTab(self.characters_panel, "Characters")
        self.collections_tabs.addTab(self.scenes_panel, "Scenes")
        self.script_panel = QWidget()
        self.storyboard_panel = StoryboardPanel(self)
        self.preview_tabs = QTabWidget()
        self.preview_tabs.addTab(self.preview_panel, "Preview")
        self.preview_tabs.addTab(self.collections_tabs, "Collections")
        self.preview_tabs.addTab(self.script_panel, "Script")
        self.preview_tabs.addTab(self.storyboard_panel, "Storyboard")
        self.timeline_panel = QWidget()  # CHBoxLayout()
        timeline_layout = CVBoxLayout(self.timeline_panel)
        inner_timeline_layout = CHBoxLayout()
        timeline_layout.addWidget(self.timeline_toolbar)
        timeline_layout.addLayout(inner_timeline_layout)

        inner_timeline_layout.addWidget(self.timeline)
        inner_timeline_layout.addWidget(self.track_control_panel)

        # Left panel tabs for Collections and Properties
        self.left_panel_tabs = ConfigSideTabs(
            self,
            pages={
                "Collections": CollectionsWidget(self),
                "Properties": MemberConfigWidget(self),
            },
        )
        self.left_panel_tabs.build_schema()
        self.left_panel_tabs.sections['Properties'].hide()

        self.member_config_widget = self.left_panel_tabs.pages['Properties']
        self.collections_widget = self.left_panel_tabs.pages['Collections']

        self.upper_h_splitter = QSplitter(Qt.Horizontal)
        self.upper_h_splitter.addWidget(self.left_panel_tabs)
        self.upper_h_splitter.addWidget(self.preview_tabs)

        self.v_splitter = QSplitter(Qt.Vertical)
        self.v_splitter.addWidget(self.upper_h_splitter)
        self.v_splitter.addWidget(self.timeline_panel)

        self.layout.addWidget(self.menubar)
        self.layout.addWidget(self.v_splitter)

        self.set_fullscreen(self.full_screen)
        self.timeline.scene.selectionChanged.connect(self.on_selection_changed)

        self.camera_check = QTimer(self)
        self.camera_check.timeout.connect(self.refresh_cameras)
        self.load_config({})

    def choose_camera(self):
        from plugins.studio.utils.scene3d import read_scene
        path = QFileDialog.getOpenFileName(self, 'Link camera', '', '3D Studio (*.ap3d)')[0]
        if not path:
            return
        try:
            data = read_scene(path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Link camera', str(exc))
            return
        cameras = {f"{o['name']}  ({o['id'][:8]})": o['id']
                   for o in data['objects'] if o['kind'] == 'Camera'}
        label, ok = QInputDialog.getItem(self, 'Link camera', 'Camera', list(cameras), 0, False)
        if ok:
            self.insert_camera(path, cameras[label])

    def insert_camera(self, path, camera):
        timeline = self.timeline
        start = timeline.get_playhead_frame()
        self.preview_panel.stop_playback()
        for track in range(len(timeline.tracks)):
            if not any(c.track_index == track and c.start_frame + c.frame_count > start
                       for c in timeline.clips.values()):
                break
        else:
            track = len(timeline.tracks)
            self.track_control_panel.on_add_track()
        clip = timeline.add_clip({'_TYPE': '3d_camera', 'browse.path': path, 'camera_id': camera},
                                 start_frame=start, track_index=track)
        timeline.scene.clearSelection()
        clip.setSelected(True)
        timeline.update_scene_rect()
        self.preview_panel.request_frame(start)
        self.update_config()

    def preview_size(self):
        w, h = self.project_width, self.project_height
        ratio = min(1, 800 / max(w, h))
        return max(1, round(w * ratio)), max(1, round(h * ratio))

    def build_camera_proxy(self):
        from plugins.studio.utils.camera_source import CameraSource, Proxy, revision
        for clip in self.timeline.selected_clips():
            if clip.member_type != '3d_camera' or clip.camera_error:
                continue
            self.preview_panel.stop_playback()
            progress = QProgressDialog('Rendering camera preview…', 'Cancel', 0, 0, self)
            progress.setWindowModality(Qt.WindowModal)
            progress.setMinimumDuration(0)
            version = clip.version
            try:
                proxy = Proxy()
                source = CameraSource(clip.filepath)
                size = self.preview_size()
                if proxy.build(source, clip.member_config['camera_id'], *size, progress):
                    if version == revision(clip.filepath):
                        clip.proxy = proxy
                        clip.proxy_size = size
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, 'Camera proxy', str(exc))
            finally:
                progress.close()
                progress.deleteLater()

    def refresh_cameras(self):
        from plugins.studio.utils.camera_source import revision
        if not self.isVisible():
            return
        linked = [c for c in self.timeline.clips.values() if c.member_type == '3d_camera']
        if not linked:
            self.camera_check.stop()
            return
        changed = False
        versions = {path: revision(path) for path in {c.filepath for c in linked}}
        for clip in linked:
            if versions[clip.filepath] != clip.version:
                clip.set_source_filepath(clip.filepath)
                changed = True
        if changed:
            self.timeline.update_scene_rect()
            self.preview_panel.request_frame(self.timeline.get_playhead_frame())

    def load_config(self, json_config=None):
        if json_config is None:
            json_config = self.config

        self.timeline.tracks = json_config.get('tracks', [{'name': 'Track 1'}, {'name': 'Track 2'}])

        self.project_width = json_config.get('project_width', 1920)
        self.project_height = json_config.get('project_height', 1080)
        self.project_fps = json_config.get('project_fps', 30)

        self.timeline.clips = {}
        for clip_id, clip_dict in json_config.get('clips', {}).items():
            self.timeline.add_clip(
                member_id=clip_id,
                member_config=clip_dict.get('member_config', {}),
                start_frame=clip_dict.get('start_frame', 0),
                in_frame=clip_dict.get('in_frame', 0),
                out_frame=clip_dict.get('out_frame', 150),
                track_index=clip_dict.get('track_index', 0),
                is_locked=clip_dict.get('is_locked', False),
                is_disabled=clip_dict.get('is_disabled', False),
            )
            # self._register_clip_member(clip_id, member_config)

        self.preview_panel.update_dimensions()
        if any(c.member_type == '3d_camera' for c in self.timeline.clips.values()):
            self.preview_panel.request_frame(self.timeline.get_playhead_frame())
        self.storyboard_panel.load_panels(json_config.get('storyboard', []))

    def load(self):
        # self.load_clips()
        self.load_tracks()
    
    # def load_clips(self):
    #     for _, clip in self.timeline.clips.items():
    #         self.timeline.scene.removeItem(clip)
    #     # self.timeline.clips = {}

    #     clips_data = self.config.get('clips', [])
    #     # Iterate over the parsed 'members' data and add them to the scene
    #     for clip_info in clips_data:
    #         pass

    #     # self.view.fit_to_all()
    
    def load_tracks(self):
        self.track_control_panel.load()

        # Update scene rect and playhead height
        timeline_height = len(self.timeline.tracks) * TRACK_HEIGHT
        self.timeline.update_scene_rect()
        self.timeline.playhead_item.setLine(0, 0, 0, timeline_height)
        for flag in (self.timeline.loop_start_flag, self.timeline.loop_end_flag):
            if flag is not None:
                flag.update_height(timeline_height)

    def get_config(self):
        return {
            'tracks': self.track_control_panel.get_config(),
            'clips': {clip_id: clip.to_dict() for clip_id, clip in self.timeline.clips.items()},
            'project_width': self.project_width,
            'project_height': self.project_height,
            'project_fps': float(self.project_fps),
            'storyboard': self.storyboard_panel.get_panels(),
        }
    
    def save_config(self):
        pass

    def agent_visualisation(self):
        lines = [
            f"Video project: {self.current_file_path or '(unsaved)'}",
            f"Resolution: {self.project_width}x{self.project_height} @ {self.project_fps}fps",
            f"Playhead: frame {self.timeline.playhead_frame}",
        ]
        clips_by_track = {}
        for clip_id, clip in self.timeline.clips.items():
            clips_by_track.setdefault(clip.track_index, []).append((clip_id, clip))

        track_count = max(len(self.timeline.tracks), max(clips_by_track.keys(), default=-1) + 1)
        for track_index in range(track_count):
            track = self.timeline.tracks[track_index] if track_index < len(self.timeline.tracks) else {}
            name = track.get('track_name', track.get('name', f'Track {track_index + 1}'))
            lines.append(
                f"[Track {track_index}] \"{name}\""
                f" volume={track.get('volume', 100)} pan={track.get('pan', 0)}"
            )
            track_clips = sorted(clips_by_track.get(track_index, []), key=lambda c: c[1].start_frame)
            for clip_id, clip in track_clips:
                flags = ''.join(
                    f' {flag}' for flag, on in (
                        ('SELECTED', clip.isSelected()),
                        ('LOCKED', clip.is_locked),
                        ('DISABLED', clip.is_disabled),
                    ) if on
                )
                transform = ''
                if clip.scale != 1.0 or clip.pos_x or clip.pos_y or clip.rotation:
                    transform = (f" pos=({clip.pos_x}, {clip.pos_y})"
                                 f" scale={clip.scale} rotation={clip.rotation}")
                clip_name = clip.filename or clip.member_config.get('name', '')
                lines.append(
                    f"  [clip:{clip_id}] {clip.member_type} \"{clip_name}\""
                    f" start={clip.start_frame} in={clip.in_frame} out={clip.out_frame}"
                    f"{transform}{flags}"
                )
            if not track_clips:
                lines.append("  (no clips)")
        return '\n'.join(lines)

    # def _init_workflow(self):
    #     """Create a Workflow backing store for the studio.

    #     Each timeline clip is registered as a workflow member so that
    #     generation results can be persisted via ``save_message``.
    #     """
    #     from plugins.workflows.members.workflow import Workflow

    #     self.workflow = Workflow(
    #         main=self.main,
    #         kind='STUDIO',
    #         config={},
    #     )
    #     self.workflow.autorun = False

    # def _register_clip_member(self, clip_id, member_config):
    #     """Register a timeline clip as a workflow member.

    #     Parameters
    #     ----------
    #     clip_id : str
    #         Unique clip / member identifier.
    #     member_config : dict
    #         The clip's member configuration dict.
    #     """
    #     if self.workflow is None:
    #         return

    #     members = self.workflow.config.setdefault('members', [])
    #     # Avoid duplicates
    #     if any(m.get('id') == clip_id for m in members):
    #         return
    #     members.append({
    #         'id': clip_id,
    #         'config': member_config,
    #         'loc_x': 0,
    #         'loc_y': 0,
    #     })

    def on_selection_changed(self):
        selected_objects = self.timeline.scene.selectedItems()

        if len(selected_objects) == 1 and getattr(selected_objects[0], 'member_type', None) != '3d_camera':
            self.member_config_widget.display_member(member=selected_objects[0])
            self.left_panel_tabs.sections['Properties'].show()
            if hasattr(self.member_config_widget.config_widget, 'reposition_view'):
                self.member_config_widget.config_widget.reposition_view()
        else:
            self.left_panel_tabs.sections['Properties'].hide()

        self.timeline_toolbar.reload_predicates()

    def set_fullscreen(self, fullscreen):
        """Toggle fullscreen mode."""
        self.full_screen = fullscreen
        self.timeline_panel.setVisible(not fullscreen)
        self.track_control_panel.setVisible(not fullscreen)
        self.left_panel_tabs.setVisible(not fullscreen)
        self.menubar.setVisible(not fullscreen)
        self.preview_tabs.tabBar().setVisible(not fullscreen)
        if fullscreen:
            self.preview_tabs.setCurrentWidget(self.preview_panel)
        else:
            self.preview_panel.studio_button.hide()

    class MenuBar(CustomMenu):
        def __init__(self, parent):
            super().__init__(parent)
            self.schema = [
                {
                    'text': 'File',
                    'submenu': [
                        {
                            'text': 'New',
                            'shortcut': QKeySequence.New,
                            'target': parent.new_project,
                        },
                        {
                            'text': 'Open',
                            'shortcut': QKeySequence.Open,
                            'target': parent.open_file,
                        },
                        {
                            'text': 'Link 3D Camera…',
                            'target': parent.choose_camera,
                        },
                        {
                            'text': 'Open Recent',
                            'submenu': lambda: parent._get_recent_menu_items(),
                        },
                        {
                            'text': 'Save',
                            'shortcut': QKeySequence.Save,
                            'target': lambda: parent.save() if parent.current_file_path else parent.save_as(),
                        },
                        {
                            'text': 'Save As',
                            'shortcut': QKeySequence.SaveAs,
                            'target': parent.save_as,
                        },
                        {'type': 'separator'},
                        {
                            'text': 'Render',
                            'shortcut': 'Ctrl+Shift+R',
                            'target': parent.render_project,
                        },
                    ],
                },
                {
                    'text': 'Edit',
                    'submenu': [
                        # {
                        #     'type': 'create_standard',
                        #     'widget': lambda: next(parent.timeline.scene.selectedItems(), None),
                        # }
                        {
                            'text': 'Project Settings',
                            'target': parent.project_settings,
                        }
                    ],
                },
                {
                    'text': 'View',
                    'submenu': [
                        {
                            'text': 'Build Selected Camera Proxy',
                            'target': parent.build_camera_proxy,
                        },
                        {
                            'text': 'Zoom In',
                            'shortcut': QKeySequence.ZoomIn,
                            'target': parent.timeline.zoom_in,
                        },
                        {
                            'text': 'Zoom Out',
                            'shortcut': QKeySequence.ZoomOut,
                            'target': parent.timeline.zoom_out,
                        },
                    ],
                },
            ]
            self.create_menubar(parent)

    class TimelineContextMenu(CustomMenu):
        def __init__(self, parent):
            super().__init__(parent)
            self.schema = [
                {
                    'text': 'Add',
                    'icon_path': ':/resources/icon-new.png',
                    'target': lambda: self.show_add_context_menu(),
                },
                {
                    'type': 'separator',
                },
                {
                    'text': 'Copy',
                    'icon_path': ':/resources/icon-copy.png',
                    'target': parent.copy_clips,
                    'enabled': lambda: self.has_selected_clips(),
                },
                {
                    'text': 'Paste',
                    'icon_path': ':/resources/icon-paste.png',
                    'target': parent.paste_clips,
                },
                {
                    'text': 'Delete',
                    'icon_path': ':/resources/icon-delete-2.png',
                    # 'target': self.delete_selected_items,
                    'target': parent.delete_clip,
                    'enabled': lambda: self.has_selected_clips(),
                },
                {
                    'text': 'Split',
                    'icon_path': ':/resources/icon-split.png',
                    'target': parent.split_clip,
                    'enabled': lambda: self.has_selected_clips(),
                },
                {
                    'text': 'Set Duration',
                    'icon_path': ':/resources/icon-clock.png',
                    'target': parent.set_clip_duration,
                    'enabled': lambda: self.has_selected_clips(),
                },
                {
                    'text': 'Lock',
                    'icon_path': ':/resources/icon-pin-on.png',
                    'target': partial(self.toggle_flag, 'is_locked'),
                    'enabled': lambda: self.has_selected_clips(),
                },
                {
                    'text': 'Disable',
                    'icon_path': ':/resources/icon-minus.png',
                    'target': partial(self.toggle_flag, 'is_disabled'),
                    'enabled': lambda: self.has_selected_clips(),
                },
                {
                    'type': 'separator',
                },
                {
                    'text': 'Group',
                    'icon_path': ':/resources/icon-screenshot.png',
                    # 'target': self.group_selected_items,
                    'enabled': lambda: self.selected_clip_count() > 1,
                },
                {
                    'text': 'Volume',
                    'icon_path': ':/resources/icon-volume.png',
                    'visibility_predicate': lambda: self.selected_clip_type() in ('video', 'audio'),
                    'submenu': [
                        {
                            'text': 'Volume',
                            'widget': self._create_volume_slider_widget,
                        },
                    ],
                },
                {
                    'flatmenu': self.video_menu,
                    'prefix': 'video_',
                    'visibility_predicate': lambda: self.selected_clip_type() == 'video',
                },
                {
                    'flatmenu': self.audio_menu,
                    'prefix': 'audio_',
                    'visibility_predicate': lambda: self.selected_clip_type() == 'audio',
                },
                {
                    'flatmenu': self.image_menu,
                    'prefix': 'image_',
                    'visibility_predicate': lambda: self.selected_clip_type() == 'image',
                },
                {
                    'text': 'Loop',
                    'icon_path': ':/resources/icon-iterate.png',
                    'target': parent.timeline.toggle_loop_flags,
                },
                {
                    'type': 'stretch',
                },
                {
                    'text': 'Zoom Out',
                    'icon_path': ':/resources/icon-minus.png',
                    'target': parent.timeline.zoom_out,
                },
                {
                    'text': 'Zoom In',
                    'icon_path': ':/resources/icon-new.png',
                    'target': parent.timeline.zoom_in,
                },
            ]
            self.create_toolbar(parent)
        
        def _create_volume_slider_widget(self):
            """Create a volume slider widget for use in menus."""
            container = QWidget()
            layout = QHBoxLayout(container)
            layout.setContentsMargins(8, 4, 8, 4)

            selected = self.parent.timeline.selected_clips()
            slider = QSlider(Qt.Horizontal)
            slider.setRange(0, 200)
            slider.setFixedWidth(100)
            slider.setValue(selected[0].member_config.get('volume', 100) if selected else 100)

            value_label = QLabel(f'{slider.value()}%')
            value_label.setFixedWidth(50)

            def on_volume_changed(value):
                # Snap to 100% while dragging
                if slider.isSliderDown() and value in (99, 101):
                    slider.setValue(100)
                    return
                value_label.setText(f'{value}%')
                selected = self.parent.timeline.selected_clips()
                if selected:
                    selected[0].member_config['volume'] = value
                    selected[0].update()  # Trigger repaint to show volume indicator

            slider.valueChanged.connect(on_volume_changed)
            slider.sliderReleased.connect(self.parent.update_config)  # Save when user finishes adjusting

            layout.addWidget(slider)
            layout.addWidget(value_label)

            return container

        def _media_menu(self, clip_type, effects_submenu, extract_submenu=None):
            """Menu items for a selected clip of the given type."""
            menu = [
                {
                    'text': 'Operations',
                    'tooltip': 'AI-powered operations',
                    'icon_path': ':/resources/icon-wand.png',
                    'submenu': lambda: self.clip_operations_menu(clip_type),
                },
                {
                    'text': 'Effects',
                    'tooltip': f'Apply effects to {clip_type}',
                    'icon_path': ':/resources/icon-effects.png',
                    'submenu': effects_submenu,
                },
            ]
            if extract_submenu:
                menu.append({'text': 'Extract', 'submenu': extract_submenu})
            menu.append({
                'text': 'Add to Collection',
                'icon_path': ':/resources/icon-folder.png',
                'submenu': self.collection_folders_menu,
            })
            return menu

        @property
        def video_menu(self):
            studio = self.parent
            return self._media_menu(
                'video',
                effects_submenu=[
                    {'text': 'Video', 'tooltip': 'Apply effects to video', 'submenu': lambda: self.clip_effects_menu('image')},
                    {'text': 'Audio', 'tooltip': 'Apply effects to audio', 'submenu': lambda: self.clip_effects_menu('audio')},
                ],
                extract_submenu=[
                    {'text': 'Audio Track', 'tooltip': 'Extract audio track from video', 'target': studio.separate_audio_track},
                    {
                        'text': 'Frame',
                        'tooltip': 'Extract frame from video',
                        'submenu': [
                            {'text': 'Current Frame', 'tooltip': 'Extract current frame from video', 'target': partial(studio.extract_frame, 'current')},
                            {'text': 'First Frame', 'tooltip': 'Extract first frame from video', 'target': partial(studio.extract_frame, 'first')},
                            {'text': 'Last Frame', 'tooltip': 'Extract last frame from video', 'target': partial(studio.extract_frame, 'last')},
                        ]
                    },
                    {'text': 'Transitions', 'tooltip': 'Split at shot transitions', 'target': studio.split_at_transitions},
                ],
            )

        @property
        def audio_menu(self):
            return self._media_menu(
                'audio',
                effects_submenu=[{'flatmenu': lambda: self.clip_effects_menu('audio'), 'prefix': 'audio_'}],
                extract_submenu=[
                    {'text': 'Speech', 'tooltip': 'Extract speech from audio'},
                    {'text': 'Stems', 'tooltip': 'Extract stems from audio'},
                ],
            )

        @property
        def image_menu(self):
            return self._media_menu(
                'image',
                effects_submenu=[{'flatmenu': lambda: self.clip_effects_menu('image'), 'prefix': 'image_'}],
            )

        def _module_menu(self, module_type, target):
            """Menu items for each module of a type, calling target with the module class."""
            modules = system.manager.modules.get_modules_in_folder(
                module_type=module_type,
                fetch_keys=('name', 'class',)
            )
            menu_items = []
            for name, module_class in modules:
                item = {
                    'text': getattr(module_class, 'display_name', name.replace('_', ' ').title()),
                    'tooltip': getattr(module_class, 'description', ''),
                    'target': partial(target, module_class),
                }
                if getattr(module_class, 'icon_path', ''):
                    item['icon_path'] = module_class.icon_path
                menu_items.append(item)
            return menu_items

        def clip_effects_menu(self, clip_type):
            return self._module_menu(f'{clip_type}_effects', self.apply_effect)

        def clip_operations_menu(self, clip_type):
            return self._module_menu(f'{clip_type}_operations', self.run_operation)

        def run_operation(self, operation_class):
            """Instantiate and run an operation on selected clips."""
            clips = self.parent.timeline.selected_clips()
            if clips:
                operation_class(studio=self.parent, clips_to_modify=clips).run()

        def apply_effect(self, effect_class):
            """Apply an effect to selected clips."""
            for item in self.parent.timeline.selected_clips():
                if hasattr(item, 'apply_effect'):
                    item.apply_effect(effect_class)

        def collection_folders_menu(self):
            """Return submenu of collections."""
            collections = self.parent.collections_widget.get_collections()
            if not collections:
                return [{'text': '(No collections)', 'enabled': False}]
            return [
                {'text': name, 'target': partial(self.add_to_collection, collection_id)}
                for collection_id, name in collections
            ]

        def add_to_collection(self, collection_id):
            """Add selected clip to a collection."""
            selected = self.parent.timeline.selected_clips()
            if selected and selected[0].filepath:
                self.parent.collections_widget.add_media_item(
                    selected[0].filepath, collection_id=collection_id)
                self.parent.collections_widget.load()

        def selected_clip_count(self):
            return len(self.parent.timeline.selected_clips())

        def has_selected_clips(self):
            return self.selected_clip_count() > 0

        def selected_clip_type(self):
            selected = self.parent.timeline.selected_clips()
            return selected[0].member_type if len(selected) == 1 else None

        def toggle_flag(self, attr):
            """Toggle a boolean flag (is_locked / is_disabled) on the selected clips."""
            for clip in self.parent.timeline.selected_clips():
                setattr(clip, attr, not getattr(clip, attr))
                clip.update()
            self.parent.update_config()

        def new_member_schema(self):
            schema = [{'text': '3D Camera…', 'target': self.parent.choose_camera}]

            member_modules = system.manager.modules.get_modules_in_folder(
                module_type='Members',
                fetch_keys=('name', 'kind_folder', 'class',)
            )
            for module_name, module_kind, module_class in member_modules:
                if module_kind != 'media':
                    continue
                default_name = getattr(module_class, 'default_name', module_name.capitalize())
                workflow_insert_mode = getattr(module_class, 'workflow_insert_mode', None)
                if workflow_insert_mode == 'single':
                    schema.append({
                        'text': module_name.replace('_', ' ').title(),
                        'icon_path': getattr(module_class, 'default_avatar', None),
                        'target': partial(
                            self.parent.timeline.add_insertable_entity,
                            {"_TYPE": module_name, "name": default_name}
                        ),
                    })
                # elif workflow_insert_mode == 'list':
                #     menu.addAction(module_name.replace('_', ' ').title(), partial(self.choose_member, module_name))
            return schema

        def show_add_context_menu(self):
            self.show_popup_menu(schema=self.new_member_schema())

    def new_project(self):
        """Create new project."""
        reply = QMessageBox.question(
            self,
            "New Project",
            "Create a new project?",
            QMessageBox.Yes | QMessageBox.No
        )

        if reply == QMessageBox.Yes:
            self.clear_project()
    
    def clear_project(self):
        """Clear project."""
        self.current_file_path = None

        # Stop playback and audio before removing clips
        self.preview_panel.stop_playback()

        # Remove stale PreviewClipItems from the preview scene
        for item in self.preview_panel.preview_items():
            self.preview_panel.scene.removeItem(item)

        # Remove timeline clips
        for clip in self.timeline.clips.values():
            self.timeline.scene.removeItem(clip)
        self.timeline.clips.clear()
        self.preview_panel.seek_decode_worker.current_tasks.clear()

        # Clear storyboard panels
        self.storyboard_panel.load_panels([])

    def save_as(self):
        """Save project as (prompts for file location)."""
        default_path = self.current_file_path or ''
        filepath, _ = QFileDialog.getSaveFileName(
            self,
            "Save Project As",
            default_path,
            "AgentPilot Media Project (*.agpm)"
        )
        if not filepath:
            return

        # Ensure .agpm extension
        if not filepath.endswith('.agpm'):
            filepath += '.agpm'

        self.current_file_path = filepath
        self.save()
        self._add_to_recent_files(self.current_file_path)
    
    def update_config(self):
        self.save()

    def save(self):
        """Save project to current file, or prompt for location if none."""
        if not self.current_file_path:
            # self.save_as()
            return

        config = self.get_config()
        with open(self.current_file_path, 'w', encoding='utf-8') as f:
            json.dump(config, f, indent=2)

    def open_file(self, filepath: str = None):
        """Open a project file or media file."""
        if not filepath:
            filters = [
                "AgentPilot Media Project (*.agpm)",
                "Video Files (*.mp4 *.avi *.mov *.mkv *.webm *.wmv *.flv)",
                "Image Files (*.png *.jpg *.jpeg *.gif *.bmp *.webp *.tiff)",
                "Audio Files (*.mp3 *.wav *.flac *.ogg *.m4a *.aac *.wma)",
                "All Files (*)"
            ]
            filepath, _ = QFileDialog.getOpenFileName(
                self,
                "Open File",
                "",
                ";;".join(filters)
            )
            if not filepath:
                return

        self._open_file_path(filepath)
    
    def _open_file_path(self, filepath: str, only_load_config: bool = False):
        """Open a file by path (used by open_file and open recent)."""
        if not os.path.exists(filepath):
            QMessageBox.warning(self, "File Not Found", f"File not found: {filepath}")
            return

        ext = os.path.splitext(filepath)[1].lower()
        media_type = get_media_type_from_ext(ext)

        if ext == '.agpm':
            # Load project file
            with open(filepath, 'r', encoding='utf-8') as f:
                config = json.load(f)
            self.clear_project()
            self.load_config(config)
            if not only_load_config:
                self.load()

            self.current_file_path = filepath
            self._add_to_recent_files(filepath)

        elif media_type is not None:
            # Create new project with single clip
            self.clear_project()
            self.timeline.add_clip({
                '_TYPE': media_type,
                'name': os.path.basename(filepath),
                'browse.path': filepath,
            })
            self.preview_panel.request_frame(self.timeline.get_playhead_frame())
            self.resize_canvas(*self.get_media_dimensions(filepath))

    def get_media_dimensions(self, filepath: str):
        ext = os.path.splitext(filepath)[1].lower()
        if ext in VIDEO_EXTS:
            with VideoFileClip(filepath) as video:
                return video.size
        if ext in IMAGE_EXTS:
            with Image.open(filepath) as image:
                return image.size
        return 0, 0

    def _get_recent_files(self) -> List[str]:
        """Get recent files list from settings table."""
        value = sql.get_scalar(
            "SELECT value FROM settings WHERE field = ?", (RECENT_FILES_FIELD,), load_json=True
        )
        return value if isinstance(value, list) else []

    def _add_to_recent_files(self, filepath: str):
        """Move filepath to the front of the recent files list (max 10 items)."""
        recent = [filepath] + [f for f in self._get_recent_files() if f != filepath]
        value = json.dumps(recent[:10])
        if sql.get_scalar("SELECT 1 FROM settings WHERE field = ?", (RECENT_FILES_FIELD,)) is None:
            sql.execute("INSERT INTO settings (field, value) VALUES (?, ?)", (RECENT_FILES_FIELD, value))
        else:
            sql.execute("UPDATE settings SET value = ? WHERE field = ?", (value, RECENT_FILES_FIELD))

    def _get_recent_menu_items(self) -> List[dict]:
        """Get recent files as menu items for dynamic submenu."""
        recent = self._get_recent_files()
        if not recent:
            return [{'text': '(No recent files)', 'enabled': False}]
        return [{
            'text': os.path.basename(filepath),
            'tooltip': filepath,
            'target': partial(self._open_file_path, filepath),
        } for filepath in recent]

    def split_clip(self):
        """Split all selected clips at the playhead position."""
        playhead_frame = self.timeline.get_playhead_frame()
        for clip in self.timeline.selected_clips():
            self.timeline.split_clip_at(clip, playhead_frame)
        self.save()

    def copy_clips(self):
        """Copy the selected clips to the clipboard."""
        selected_clips = self.timeline.selected_clips()
        if not selected_clips:
            return

        # Store positions relative to the earliest clip, so paste can
        # position the group at the playhead
        min_start = min(c.start_frame for c in selected_clips)
        clips_data = []
        for clip in selected_clips:
            clip_dict = clip.to_dict()
            clip_dict['start_frame'] -= min_start
            clips_data.append(clip_dict)

        clipboard = QApplication.clipboard()
        clipboard.setText(STUDIO_CLIPS_MIME_PREFIX + json.dumps(clips_data))

    def paste_clips(self):
        """Paste copied clips, attached to the mouse for placement."""
        copied_data = QApplication.clipboard().text()
        if not copied_data.startswith(STUDIO_CLIPS_MIME_PREFIX):
            return
        try:
            clips_data = json.loads(copied_data[len(STUDIO_CLIPS_MIME_PREFIX):])
        except json.JSONDecodeError:
            return
        if not isinstance(clips_data, list) or not clips_data:
            return

        # Normalize track offsets relative to the first clip's track
        min_track = min(c.get('track_index', 0) for c in clips_data)
        for clip_dict in clips_data:
            clip_dict['track_index'] = clip_dict.get('track_index', 0) - min_track

        self.timeline.scene.clearSelection()
        self.timeline.add_insertable_clips(clips_data)

    def set_clip_duration(self):
        """Open a dialog to set the duration / end time of the selected clips."""
        selected_clips = [c for c in self.timeline.selected_clips() if not c.is_locked]
        if not selected_clips:
            return

        dialog = ClipDurationDialog(self, clip=selected_clips[0])
        if not dialog.exec_():
            return

        new_frame_count = max(1, round(dialog.get_duration() * self.project_fps))
        for clip in selected_clips:
            clip.set_out_frame(clip.in_frame + new_frame_count)

        self.timeline.update_scene_rect()
        self.save()

    def _selected_video_clip(self):
        """The first selected clip, if it is a video clip."""
        selected = self.timeline.selected_clips()
        if selected and selected[0].member_type == 'video':
            return selected[0]
        return None

    def separate_audio_track(self):
        """Separate audio track from video into a new audio clip on the track below."""
        clip = self._selected_video_clip()
        if not clip:
            return

        self.timeline.add_clip(
            {**clip.member_config, '_TYPE': 'audio'},
            start_frame=clip.start_frame,
            track_index=clip.track_index + 1,
        )
        clip.member_config['volume'] = 0
        clip.update()

    def extract_frame(self, mode='current'):
        """Extract a single frame from the selected video clip as a PNG image.

        Parameters
        ----------
        mode : str
            Which frame to extract: 'current', 'first', or 'last'.
        """
        clip = self._selected_video_clip()
        if not clip:
            return

        filepath = clip.member_config.get('browse.path', '')
        if not filepath or not os.path.isfile(filepath):
            return

        playhead_frame = self.timeline.get_playhead_frame()
        if mode == 'first':
            source_frame = clip.in_frame
        elif mode == 'last':
            source_frame = clip.out_frame - 1
        else:
            source_frame = playhead_frame - clip.start_frame + clip.in_frame
            source_frame = max(clip.in_frame, min(source_frame, clip.out_frame - 1))

        output_path = f"{os.path.splitext(filepath)[0]}_frame_{source_frame}.png"
        subprocess.run(
            [
                get_ffmpeg_exe(), '-y',
                '-ss', str(frame_to_time(source_frame, self.project_fps)),
                '-i', filepath,
                '-frames:v', '1',
                '-q:v', '1',
                '-loglevel', 'error',
                output_path,
            ],
            check=False,
        )
        if not os.path.isfile(output_path):
            return

        # Insert extracted frame as an image clip on the track below
        self.timeline.add_clip(
            {
                '_TYPE': 'image',
                'name': os.path.basename(output_path),
                'browse.path': output_path,
            },
            start_frame=playhead_frame,
            track_index=clip.track_index + 1,
        )

    def split_at_transitions(self):
        """Detect scene transitions in selected video clips and split at each transition."""
        from scenedetect import detect, ContentDetector

        for clip in self.timeline.selected_clips():
            if clip.member_type != 'video' or not clip.filepath or not os.path.exists(clip.filepath):
                continue

            try:
                scene_list = detect(clip.filepath, ContentDetector())
            except Exception:
                continue

            # Timeline frames of the transitions (start of each scene after
            # the first) that fall within the clip's in/out points
            transition_times = [scene_start.get_seconds() for scene_start, _ in scene_list[1:]]
            split_frames = sorted(
                clip.start_frame + time_to_frame(t - clip.in_point, self.project_fps)
                for t in transition_times
                if clip.in_point < t < clip.out_point
            )

            # Split from the last transition back, so `clip` stays the left-hand part
            for split_frame in reversed(split_frames):
                self.timeline.split_clip_at(clip, split_frame)

        self.save()

    def delete_clip(self):
        """Delete all selected clips from the timeline."""
        clips_to_delete = self.timeline.selected_clips()
        count = len(clips_to_delete)
        if not count or not confirm("Delete Clips", f"Delete {count} clip{'s' if count > 1 else ''}?"):
            return

        for clip in clips_to_delete:
            self.timeline.scene.removeItem(clip)
            self.timeline.clips.pop(clip.member_id, None)
            self.preview_panel.seek_decode_worker.current_tasks.pop(clip.member_id, None)
            item = self.preview_panel._preview_item(clip.member_id)
            if item:
                self.preview_panel.scene.removeItem(item)

        self.timeline.update_scene_rect()
        self.save()

    def render_project(self):
        """Open render dialog and start rendering."""
        dialog = RenderDialog(self)
        if not dialog.exec_():
            return

        render_config = dialog.get_config()

        # Create progress dialog
        progress_dialog = RenderProgressDialog(self)

        # Create worker and thread
        self._render_thread = QThread()
        self._render_worker = RenderWorker(self, render_config)
        self._render_worker.moveToThread(self._render_thread)

        # Connect signals
        self._render_worker.progress.connect(progress_dialog.set_progress)
        self._render_worker.status.connect(progress_dialog.set_status)
        self._render_worker.finished.connect(progress_dialog.on_finished)
        self._render_worker.error.connect(progress_dialog.on_error)
        self._render_worker.finished.connect(self._render_thread.quit)
        self._render_worker.error.connect(self._render_thread.quit)
        progress_dialog.cancelled.connect(self._render_worker.cancel)

        self._render_thread.started.connect(self._render_worker.run)
        self._render_thread.finished.connect(
            lambda: self._cleanup_render()
        )

        self._render_thread.start()
        progress_dialog.exec_()

    def _cleanup_render(self):
        """Clean up render thread and worker."""
        if hasattr(self, '_render_worker'):
            self._render_worker.deleteLater()
            del self._render_worker
        if hasattr(self, '_render_thread'):
            self._render_thread.deleteLater()
            del self._render_thread

    def project_settings(self):
        """Open project settings dialog."""
        dialog = ProjectSettingsDialog(self)
        if dialog.exec_():
            settings = dialog.get_config()
            self.project_fps = float(settings['fps'])

            self.resize_canvas(settings['width'], settings['height'])
    
    def resize_canvas(self, width, height):
        self.project_width = width
        self.project_height = height
        self.preview_panel.update_dimensions()
    
    def get_content_dimensions(self):
        """Size of the bounding box of all clips shown in the preview."""
        bounding_rect = QRectF()
        for item in self.preview_panel.preview_items():
            bounding_rect = bounding_rect.united(item.mapToScene(item.content_rect()).boundingRect())
        return int(bounding_rect.width()), int(bounding_rect.height())


class ProjectSettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(DIALOG_FLAGS)
        self.studio = parent
        self.setWindowTitle("Project Settings")
        self.resize(400, 300)
        self.layout = QVBoxLayout(self)
        
        # Config Fields
        self.config_fields = ConfigFields(
            self,
            schema=[
                {
                    'text': 'Width',
                    'key': 'width',
                    'type': int,
                    'default': parent.project_width,
                },
                {
                    'text': 'Height',
                    'key': 'height',
                    'type': int,
                    'default': parent.project_height,
                },
                {
                    'text': 'FPS',
                    'key': 'fps',
                    'type': (15, 23.976, 24, 25, 29.97, 30, 50, 59.94, 60),
                    'default': parent.project_fps,
                },
            ]
        )
        self.config_fields.load_config({}) # Load defaults from schema
        self.config_fields.build_schema()
        self.config_fields.load()
        self.layout.addWidget(self.config_fields)

        # Fit to contents button
        self.btn_fit_canvas = QPushButton("Fit canvas to contents")
        self.btn_fit_canvas.clicked.connect(self.fit_canvas_to_contents)
        self.layout.addWidget(self.btn_fit_canvas)
        self.layout.addWidget(button_row(("Cancel", self.reject), ("OK", self.accept)))

    def get_config(self):
        self.config_fields.update_config()
        return self.config_fields.get_config()
    
    # def on_fit_canvas(self):
    #     self.studio.fit_canvas_to_contents()
        
    def fit_canvas_to_contents(self):
        """Calculate bounding box of all preview items and update dimensions."""
        # studio = self.parent()
        # if not hasattr(studio, 'preview_panel'):
        #     return

        new_width, new_height = self.studio.get_content_dimensions()

        # # Update config fields with new dimensions
        # new_width = int(width)
        # new_height = int(height)

        self.config_fields.width_wgt.set_value(new_width)
        self.config_fields.height_wgt.set_value(new_height)

        # # Offset items so content starts at origin (0,0)
        # offset_x = bounding_rect.x()
        # offset_y = bounding_rect.y()
        # if offset_x != 0 or offset_y != 0:
        #     for item in scene.items():
        #         if isinstance(item, PreviewClipItem):
        #             item.media_member.pos_x -= offset_x
        #             item.media_member.pos_y -= offset_y
        #             item.update_from_member()


class ClipDurationDialog(QDialog):
    """Dialog to set the duration or end time of a clip numerically."""
    def __init__(self, parent=None, clip=None):
        super().__init__(parent)
        self.setWindowFlags(DIALOG_FLAGS)
        self.setWindowTitle("Set Duration")
        self.clip_start_time = clip.start_time
        min_duration = 1.0 / parent.project_fps

        layout = QVBoxLayout(self)

        self.duration_spin = QDoubleSpinBox()
        self.end_spin = QDoubleSpinBox()
        for label_text, spin, minimum, value in (
            ('Duration', self.duration_spin, min_duration, clip.duration),
            ('End time', self.end_spin, self.clip_start_time + min_duration, self.clip_start_time + clip.duration),
        ):
            spin.setDecimals(3)
            spin.setRange(minimum, 86400.0)
            spin.setSuffix(' s')
            spin.setValue(value)

            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            label = QLabel(label_text)
            label.setFixedWidth(80)
            row_layout.addWidget(label)
            row_layout.addWidget(spin)
            layout.addWidget(row)

        self.duration_spin.valueChanged.connect(self.on_duration_changed)
        self.end_spin.valueChanged.connect(self.on_end_changed)

        button_box = QWidget()
        button_layout = QHBoxLayout(button_box)
        button_layout.setContentsMargins(0, 0, 0, 0)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self.reject)

        self.btn_ok = QPushButton("OK")
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self.accept)

        button_layout.addStretch()
        button_layout.addWidget(self.btn_cancel)
        button_layout.addWidget(self.btn_ok)

        layout.addWidget(button_box)

        self.duration_spin.setFocus()
        self.duration_spin.selectAll()

    def on_duration_changed(self, value):
        with block_signals(self.end_spin):
            self.end_spin.setValue(self.clip_start_time + value)

    def on_end_changed(self, value):
        with block_signals(self.duration_spin):
            self.duration_spin.setValue(value - self.clip_start_time)

    def get_duration(self) -> float:
        return self.duration_spin.value()


FORMAT_CODEC_MAP = {
    'MP4 (H.264)': {'ext': '.mp4', 'vcodec': 'libx264', 'acodec': 'aac'},
    'MP4 (H.265)': {'ext': '.mp4', 'vcodec': 'libx265', 'acodec': 'aac'},
    'WebM (VP9)': {'ext': '.webm', 'vcodec': 'libvpx-vp9', 'acodec': 'libopus'},
    'MOV (ProRes)': {'ext': '.mov', 'vcodec': 'prores_ks', 'acodec': 'pcm_s16le'},
    'AVI': {'ext': '.avi', 'vcodec': 'libx264', 'acodec': 'mp3'},
    'MKV': {'ext': '.mkv', 'vcodec': 'libx264', 'acodec': 'aac'},
}

QUALITY_CRF_MAP = {
    'Low': 32,
    'Medium': 23,
    'High': 18,
    'Very High': 14,
    'Lossless': 0,
}

AUDIO_CODEC_MAP = {
    'AAC': 'aac',
    'MP3': 'libmp3lame',
    'PCM': 'pcm_s16le',
    'Opus': 'libopus',
    'None (no audio)': None,
}


class RenderDialog(QDialog):
    """Dialog for configuring render/export settings."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(DIALOG_FLAGS)
        self.studio = parent
        self.setWindowTitle("Render Project")
        self.resize(450, 500)
        self.layout = QVBoxLayout(self)

        self.config_fields = ConfigFields(
            self,
            schema=[
                # -- Output --
                {
                    'text': 'Output Path',
                    'key': 'output_path',
                    'type': 'file_picker',
                    'default': os.path.join(
                        os.path.expanduser('~'),
                        'render_output.mp4'
                    ),
                    'mode': 'save',
                    'file_filter': 'Video Files (*.mp4 *.webm *.mov *.avi *.mkv)',
                },
                {
                    'text': 'Format',
                    'key': 'format',
                    'type': tuple(FORMAT_CODEC_MAP.keys()),
                    'default': 'MP4 (H.264)',
                },
                # -- Video --
                {
                    'text': 'Resolution',
                    'key': 'resolution',
                    'type': ('Use Project', 'Custom'),
                    'default': 'Use Project',
                },
                {
                    'text': 'Width',
                    'key': 'custom_width',
                    'type': int,
                    'default': parent.project_width,
                    'minimum': 2,
                    'maximum': 7680,
                    'visibility_predicate': lambda fields: (
                        fields.config.get('resolution') == 'Custom'
                    ),
                },
                {
                    'text': 'Height',
                    'key': 'custom_height',
                    'type': int,
                    'default': parent.project_height,
                    'minimum': 2,
                    'maximum': 4320,
                    'visibility_predicate': lambda fields: (
                        fields.config.get('resolution') == 'Custom'
                    ),
                },
                {
                    'text': 'FPS',
                    'key': 'fps_mode',
                    'type': ('Use Project', 'Custom'),
                    'default': 'Use Project',
                },
                {
                    'text': 'Custom FPS',
                    'key': 'custom_fps',
                    'type': (15, 23.976, 24, 25, 29.97, 30, 50, 59.94, 60),
                    'default': 30,
                    'visibility_predicate': lambda fields: (
                        fields.config.get('fps_mode') == 'Custom'
                    ),
                },
                {
                    'text': 'Quality',
                    'key': 'quality',
                    'type': (
                        'Low', 'Medium', 'High',
                        'Very High', 'Lossless', 'Custom CRF'
                    ),
                    'default': 'High',
                },
                {
                    'text': 'CRF',
                    'key': 'custom_crf',
                    'type': int,
                    'default': 18,
                    'minimum': 0,
                    'maximum': 51,
                    'visibility_predicate': lambda fields: (
                        fields.config.get('quality') == 'Custom CRF'
                    ),
                },
                {
                    'text': 'Pixel Format',
                    'key': 'pix_fmt',
                    'type': (
                        'yuv420p', 'yuv444p',
                        'yuv420p10le', 'yuv444p10le'
                    ),
                    'default': 'yuv420p',
                },
                # -- Audio --
                {
                    'text': 'Audio Codec',
                    'key': 'audio_codec',
                    'type': tuple(AUDIO_CODEC_MAP.keys()),
                    'default': 'AAC',
                },
                {
                    'text': 'Sample Rate',
                    'key': 'sample_rate',
                    'type': ('44100', '48000'),
                    'default': '48000',
                    'visibility_predicate': lambda fields: (
                        fields.config.get('audio_codec')
                        != 'None (no audio)'
                    ),
                },
                {
                    'text': 'Channels',
                    'key': 'channels',
                    'type': ('Stereo', 'Mono'),
                    'default': 'Stereo',
                    'visibility_predicate': lambda fields: (
                        fields.config.get('audio_codec')
                        != 'None (no audio)'
                    ),
                },
                {
                    'text': 'Audio Bitrate',
                    'key': 'audio_bitrate',
                    'type': ('128k', '192k', '256k', '320k'),
                    'default': '192k',
                    'visibility_predicate': lambda fields: (
                        fields.config.get('audio_codec') not in (
                            'None (no audio)', 'PCM'
                        )
                    ),
                },
                # -- Range --
                {
                    'text': 'Auto Duration',
                    'key': 'auto_duration',
                    'type': bool,
                    'default': True,
                },
                {
                    'text': 'Start Frame',
                    'key': 'start_frame',
                    'type': int,
                    'default': 0,
                    'minimum': 0,
                    'visibility_predicate': lambda fields: (
                        not fields.config.get('auto_duration', True)
                    ),
                },
                {
                    'text': 'End Frame',
                    'key': 'end_frame',
                    'type': int,
                    'default': 300,
                    'minimum': 1,
                    'visibility_predicate': lambda fields: (
                        not fields.config.get('auto_duration', True)
                    ),
                },
                {
                    'text': 'Use Loop Region',
                    'key': 'use_loop_region',
                    'type': bool,
                    'default': False,
                    'visibility_predicate': lambda fields: (
                        self._has_loop_region()
                    ),
                },
            ]
        )
        self.config_fields.load_config({})
        self.config_fields.build_schema()
        self.config_fields.load()
        self.layout.addWidget(self.config_fields)
        self.layout.addWidget(button_row(("Cancel", self.reject), ("Render", self._on_render)))

    def _has_loop_region(self):
        """Check if the timeline has loop flags set."""
        return self.studio.timeline.loop_start_flag is not None

    def _on_render(self):
        """Validate settings and accept dialog."""
        self.config_fields.update_config()
        config = self.config_fields.get_config()

        output_path = config.get('output_path', '').strip()
        if not output_path:
            QMessageBox.warning(
                self, "Render", "Please specify an output path."
            )
            return

        # Auto-append extension if missing
        fmt = config.get('format', 'MP4 (H.264)')
        ext = FORMAT_CODEC_MAP[fmt]['ext']
        if not os.path.splitext(output_path)[1]:
            output_path += ext
            self.config_fields.output_path_wgt.set_value(output_path)

        if os.path.exists(output_path):
            reply = QMessageBox.question(
                self, "Render",
                f"File already exists:\n{output_path}\n\nOverwrite?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return

        self.accept()

    def get_config(self):
        """Return resolved render configuration."""
        self.config_fields.update_config()
        config = self.config_fields.get_config()

        studio = self.studio
        timeline = studio.timeline
        fmt_info = FORMAT_CODEC_MAP[config.get('format', 'MP4 (H.264)')]
        custom_resolution = config.get('resolution') == 'Custom'
        quality = config.get('quality', 'High')

        if config.get('use_loop_region') and self._has_loop_region():
            start_frame, end_frame = timeline.get_loop_start_frame(), timeline.get_loop_end_frame()
        elif config.get('auto_duration', True):
            start_frame = 0
            end_frame = max((clip.start_frame + clip.frame_count for clip in timeline.clips.values()), default=0)
        else:
            start_frame, end_frame = config.get('start_frame', 0), config.get('end_frame', 300)

        return {
            'output_path': config.get('output_path', ''),
            'vcodec': fmt_info['vcodec'],
            'ext': fmt_info['ext'],
            'width': config.get('custom_width', studio.project_width) if custom_resolution else studio.project_width,
            'height': config.get('custom_height', studio.project_height) if custom_resolution else studio.project_height,
            'fps': float(config.get('custom_fps', 30) if config.get('fps_mode') == 'Custom' else studio.project_fps),
            'crf': config.get('custom_crf', 18) if quality == 'Custom CRF' else QUALITY_CRF_MAP.get(quality, 18),
            'pix_fmt': config.get('pix_fmt', 'yuv420p'),
            'audio_codec': AUDIO_CODEC_MAP.get(config.get('audio_codec', 'AAC')),
            'sample_rate': int(config.get('sample_rate', 48000)),
            'channels': 2 if config.get('channels') == 'Stereo' else 1,
            'audio_bitrate': config.get('audio_bitrate', '192k'),
            'start_frame': start_frame,
            'end_frame': end_frame,
        }


class RenderProgressDialog(QDialog):
    """Progress dialog shown during rendering."""

    cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(DIALOG_FLAGS)
        self.setWindowTitle("Rendering")
        self.setMinimumWidth(400)
        self.setModal(True)
        layout = QVBoxLayout(self)

        self.status_label = QLabel("Preparing...")
        layout.addWidget(self.status_label)

        # Hidden until something fails: ffmpeg errors run to many lines.
        self.error_view = QPlainTextEdit()
        self.error_view.setReadOnly(True)
        self.error_view.setVisible(False)
        layout.addWidget(self.error_view)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        layout.addWidget(self.progress_bar)

        self.frame_label = QLabel("")
        layout.addWidget(self.frame_label)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.clicked.connect(self._on_cancel)
        layout.addWidget(self.btn_cancel)

    def set_progress(self, current, total):
        if total > 0:
            self.progress_bar.setValue(int(current * 100 / total))
        self.frame_label.setText(f"Frame {current} / {total}")

    def set_status(self, text):
        self.status_label.setText(text)

    def on_finished(self):
        self.status_label.setText("Render complete!")
        self._make_close_button(self.accept)

    def on_error(self, msg):
        self.status_label.setText("Error:")
        self.error_view.setPlainText(str(msg).strip())
        self.error_view.setVisible(True)
        self._make_close_button(self.reject)

    def _make_close_button(self, slot):
        self.btn_cancel.setText("Close")
        self.btn_cancel.clicked.disconnect()
        self.btn_cancel.clicked.connect(slot)

    def _on_cancel(self):
        self.cancelled.emit()
        self.reject()


class RenderWorker(QObject):
    """Background worker that performs the actual rendering."""

    progress = Signal(int, int)
    status = Signal(str)
    finished = Signal()
    error = Signal(str)

    def __init__(self, studio, render_config):
        super().__init__()
        self.config = render_config
        self.project_fps = studio.project_fps
        self._cancelled = False

        # Snapshot the timeline here, on the main thread, as `run` runs on the render thread
        self.clip_data_list = [{
            'member_id': clip.member_id,
            'filepath': clip.filepath,
            'media_type': clip.member_type,
            'camera_id': clip.member_config.get('camera_id'),
            'start_frame': clip.start_frame,
            'in_frame': clip.in_frame,
            'out_frame': clip.out_frame,
            'frame_count': clip.frame_count,
            'track_index': clip.track_index,
            'is_disabled': clip.is_disabled,
            'scale': clip.scale,
            'pos_x': clip.pos_x,
            'pos_y': clip.pos_y,
            'rotation': clip.rotation,
            'volume': clip.member_config.get('volume', 100),
        } for clip in studio.timeline.clips.values()]
        self.track_configs = studio.track_control_panel.get_config()

    def cancel(self):
        self._cancelled = True

    @Slot()
    def run(self):
        try:
            self._do_render()
        except Exception as e:
            self.error.emit(str(e))

    def _do_render(self):
        from plugins.workflows.utils.media_export import (
            build_audio_clip_infos, render_timeline_audio,
            render_timeline_video,
        )

        cfg = self.config
        fps = self.project_fps
        start_frame = cfg['start_frame']
        end_frame = cfg['end_frame']
        total_frames = end_frame - start_frame

        if total_frames <= 0:
            self.error.emit("No frames to render.")
            return

        def progress_callback(current, total):
            self.progress.emit(current, total)
            return not self._cancelled

        output_path = cfg['output_path']
        temp_audio = None
        try:
            sources = {}
            for clip in self.clip_data_list:
                if (clip['media_type'] == '3d_camera' and not clip['is_disabled']
                        and clip['start_frame'] < end_frame
                        and clip['start_frame'] + clip['frame_count'] > start_frame):
                    path = clip['filepath']
                    if path not in sources:
                        from plugins.studio.utils.camera_source import CameraSource
                        sources[path] = CameraSource(path)
                    clip['frame_provider'] = partial(sources[path].frame, clip['camera_id'],
                                                     width=cfg['width'], height=cfg['height'])
            # Phase 1: Audio
            if cfg['audio_codec'] is not None:
                self.status.emit("Rendering audio...")
                temp_audio = os.path.join(tempfile.gettempdir(), '_render_audio.wav')
                render_timeline_audio(
                    build_audio_clip_infos(self.clip_data_list, self.track_configs, fps),
                    start_frame / fps, total_frames / fps, fps, temp_audio
                )

            if self._cancelled:
                return

            # Phase 2: Video
            self.status.emit("Rendering video...")
            render_timeline_video(
                clip_data_list=self.clip_data_list,
                start_frame=start_frame,
                end_frame=end_frame,
                fps=cfg['fps'],
                project_fps=fps,
                width=cfg['width'],
                height=cfg['height'],
                output_path=output_path,
                vcodec=cfg['vcodec'],
                crf=cfg['crf'],
                pix_fmt=cfg['pix_fmt'],
                audio_path=temp_audio,
                audio_codec=cfg['audio_codec'],
                audio_bitrate=cfg['audio_bitrate'],
                sample_rate=cfg['sample_rate'],
                channels=cfg['channels'],
                progress_callback=progress_callback,
            )
        finally:
            if temp_audio and os.path.exists(temp_audio):
                try:
                    os.remove(temp_audio)
                except OSError:
                    pass

        if self._cancelled:
            # Remove partial output
            if os.path.exists(output_path):
                os.remove(output_path)
            return

        self.finished.emit()


class TimelineScene(QGraphicsScene):
    """Scene that paints track backgrounds dynamically."""

    def __init__(self, timeline_view, parent=None):
        super().__init__(parent)
        self.timeline_view = timeline_view

    def drawBackground(self, painter, rect):
        super().drawBackground(painter, rect)
        from gui.gui_utils.style import TEXT_COLOR, SECONDARY_COLOR
        border_color = QColor(TEXT_COLOR)
        border_color.setAlphaF(0.3)
        painter.setPen(QPen(border_color))
        painter.setBrush(QBrush(QColor(SECONDARY_COLOR)))
        for i in range(len(self.timeline_view.tracks)):
            y = i * TRACK_HEIGHT
            if rect.y() - TRACK_HEIGHT <= y <= rect.bottom():
                painter.drawRect(QRectF(rect.x(), y, rect.width(), TRACK_HEIGHT))


class TimelineView(QGraphicsView):
    """Timeline view for video editing with multiple tracks."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.studio = parent
        self.scene = TimelineScene(self)
        self.setScene(self.scene)
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setAcceptDrops(True)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)

        # self.members_in_view: Dict[str, self.timeline.MediaMember] = {}
        self.new_members = None
    
        self.clips = {}
        self.tracks = []
        self.playhead_frame = 0  # Current playhead position in frames
        self.units_per_frame = 3  # Base scale factor (units per frame)
        self._updating_playhead = False  # Flag to prevent feedback loop

        # Throttle timer for frame requests during scrubbing
        self._scrub_timer = QTimer()
        self._scrub_timer.setSingleShot(True)
        self._scrub_timer.timeout.connect(self._perform_frame_request)
        self._pending_frame = None  # Pending frame number for scrubbing
        self._scrub_throttle_ms = 30  # 30ms = ~33fps max during scrubbing

        # Scrubbing state (dragging on empty area to move playhead)
        self._is_scrubbing = False

        # Loop flags
        self.loop_start_flag = None
        self.loop_end_flag = None

        self.scene.setSceneRect(0, 0, 3000, 600)

        # Draggable playhead, sized to the tracks by `VideoStudio.load_tracks`
        self.playhead_item = self.PlayheadItem(self, 0)
        self.scene.addItem(self.playhead_item)

    def set_playhead_frame(self, frame_number: int):
        """Set playhead position in frames."""
        self.playhead_frame = frame_number
        self._updating_playhead = True  # Set flag before programmatic update
        self.playhead_item.setPos(frame_number * self.units_per_frame, 0)
        self._updating_playhead = False

    def get_playhead_frame(self) -> int:
        """Get current playhead position in frames from playhead's actual position."""
        return int(self.playhead_item.pos().x() / self.units_per_frame)

    def get_playhead_time(self) -> float:
        """Get current playhead position in seconds (convenience method)."""
        return frame_to_time(self.get_playhead_frame(), self.studio.project_fps)

    def toggle_loop_flags(self):
        """Toggle loop start/end flags on the timeline."""
        if self.loop_start_flag is not None:
            self.scene.removeItem(self.loop_start_flag)
            self.scene.removeItem(self.loop_end_flag)
            self.loop_start_flag = None
            self.loop_end_flag = None
            return

        # Loop the 5 seconds from the playhead
        start_frame = self.get_playhead_frame()
        end_frame = start_frame + int(self.studio.project_fps * 5)
        self.loop_start_flag = self.LoopFlagItem(self, start_frame, is_start=True)
        self.loop_end_flag = self.LoopFlagItem(self, end_frame, is_start=False)
        self.scene.addItem(self.loop_start_flag)
        self.scene.addItem(self.loop_end_flag)

    def get_loop_start_frame(self):
        """Get loop start position in frames."""
        return self.loop_start_flag.frame if self.loop_start_flag else 0

    def get_loop_end_frame(self):
        """Get loop end position in frames."""
        return self.loop_end_flag.frame if self.loop_end_flag else 0

    def _on_playhead_moved(self):
        """Only render frame manually if not playing (scrub)."""
        frame = self.get_playhead_frame()
        self.playhead_frame = frame

        # Auto-pan when playhead is within 100px of viewport edge
        playhead_scene_x = frame * self.units_per_frame
        playhead_view_x = self.mapFromScene(playhead_scene_x, 0).x()
        view_width = self.viewport().width()
        edge_margin = 100
        h_bar = self.horizontalScrollBar()
        if playhead_view_x < edge_margin:
            h_bar.setValue(h_bar.value() - (edge_margin - int(playhead_view_x)))
        elif playhead_view_x > view_width - edge_margin:
            h_bar.setValue(h_bar.value() + (int(playhead_view_x) - (view_width - edge_margin)))

        if not self.studio.preview_panel.is_playing:
            # Store pending frame and start/restart timer
            self._pending_frame = max(0, frame)
            self._scrub_timer.stop()
            self._scrub_timer.start(self._scrub_throttle_ms)

    def _perform_frame_request(self):
        """Actually perform the frame request after throttle delay."""
        if self._pending_frame is not None:
            self.studio.preview_panel.request_frame(self._pending_frame)
            self._pending_frame = None

    def zoom_in(self):
        """Zoom in on timeline."""
        self.scale((1.0 / 0.98), 1.0)
        self.update_scene_rect()

    def zoom_out(self):
        """Zoom out on timeline."""
        self.scale(0.98, 1.0)
        self.update_scene_rect()

    def update_scene_rect(self):
        """Recalculate scene rect to fit content plus padding."""
        edges = [clip.pos().x() + clip.rect().width() for clip in self.clips.values()]
        edges.append(self.playhead_frame * self.units_per_frame)
        if self.loop_end_flag is not None:
            edges.append(self.loop_end_flag.pos().x())
        # Pad by one viewport width, in scene units
        zoom = self.transform().m11()
        padding = self.viewport().width() / zoom if zoom > 0 else self.viewport().width()
        self.scene.setSceneRect(0, 0, max(edges) + padding, max(1, len(self.tracks)) * TRACK_HEIGHT)

    def add_clip(self, member_config, start_frame=0, track_index=0, in_frame=0, out_frame=None,
                 member_id=None, is_locked=False, is_disabled=False):
        """Create a clip on the timeline and return it."""
        member_id = member_id or self.next_available_member_id()
        clip = self.MediaMember(
            timeline_view=self,
            member_id=member_id,
            member_config=member_config,
            start_frame=start_frame,
            in_frame=in_frame,
            out_frame=out_frame,
            track_index=track_index,
        )
        clip.is_locked = is_locked
        clip.is_disabled = is_disabled
        self.scene.addItem(clip)
        self.clips[member_id] = clip
        return clip

    def split_clip_at(self, clip, frame: int):
        """Split a clip at a timeline frame, returning the new right-hand clip,
        or None if the frame isn't inside the clip."""
        if not clip.start_frame < frame < clip.start_frame + clip.frame_count:
            return None
        split_media_frame = clip.in_frame + frame - clip.start_frame
        new_clip = self.add_clip(
            clip.member_config.copy(),
            start_frame=frame,
            track_index=clip.track_index,
            in_frame=split_media_frame,
            out_frame=clip.out_frame,
        )
        clip.out_frame = split_media_frame
        clip.update_rect()
        return new_clip

    def selected_clips(self):
        return [item for item in self.scene.selectedItems() if isinstance(item, self.MediaMember)]

    def clips_at_frame(self, frame: int):
        """Enabled clips spanning the timeline frame."""
        return [
            clip for clip in self.clips.values()
            if not clip.is_disabled and clip.start_frame <= frame < clip.start_frame + clip.frame_count
        ]

    def clips_at_time(self, time_seconds: float):
        return self.clips_at_frame(time_to_frame(time_seconds, self.studio.project_fps))

    def add_insertable_entity(self, item):
        self.add_insertable_clips([{'member_config': item}])

    def add_insertable_clips(self, clips_data):
        """Attach clips to the mouse for placement (used for new clips and paste).

        ``clips_data`` is a list of clip dicts (as from ``MediaMember.to_dict``);
        ``start_frame`` / ``track_index`` are treated as offsets relative to the
        first clip, preserved when the group is placed.
        """
        if self.new_members:
            return

        self.new_members = []
        for clip_dict in clips_data:
            offset = QPointF(
                clip_dict.get('start_frame', 0) * self.units_per_frame,
                clip_dict.get('track_index', 0) * TRACK_HEIGHT,
            )
            entity = self.MediaMember(
                timeline_view=self,
                member_id=None,
                member_config=clip_dict.get('member_config', {}),
                start_frame=clip_dict.get('start_frame', 0),
                in_frame=clip_dict.get('in_frame', 0),
                out_frame=clip_dict.get('out_frame', None),
                track_index=clip_dict.get('track_index', 0),
            )
            entity.is_disabled = clip_dict.get('is_disabled', False)
            self.new_members.append((offset, entity))
            self.scene.addItem(entity)

        self.setFocus()

    def add_entity(self):
        """Place the clips attached to the mouse at their current positions."""
        for _, entity in self.new_members:
            pos = entity.pos()
            self.add_clip(
                entity.member_config,
                start_frame=max(0, int(pos.x() / self.units_per_frame)),
                track_index=max(0, int(pos.y() / TRACK_HEIGHT)),
                in_frame=entity.in_frame,
                out_frame=entity.out_frame,
                is_disabled=entity.is_disabled,
            )
            # set z
            # member.setZValue(1)

        self.cancel_new_entity()
        self.update_scene_rect()
        self.studio.save()

    def cancel_new_entity(self):
        # Remove the new entity from the scene and delete it
        for _, entity in self.new_members or []:
            self.scene.removeItem(entity)

        self.new_members = None
        # self.del_pairs = None
        self.update()

    def next_available_member_id(self) -> str:
        return str(max(map(int, self.clips), default=0) + 1)

    def contextMenuEvent(self, event):
        studio_menu = self.studio.timeline_toolbar
        schema = [item.copy() for item in studio_menu.schema]
        schema[0].pop('target')
        schema[0]['submenu'] = studio_menu.new_member_schema()
        menu = CustomMenu(parent=self, schema=schema)
        menu.show_popup_menu()
    
    def wheelEvent(self, event):
        """Handle mouse wheel event for zooming with Ctrl."""
        if event.modifiers() == Qt.ControlModifier:
            if event.angleDelta().y() > 0:
                self.zoom_in()
            else:
                self.zoom_out()
            event.accept()
        else:
            super().wheelEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, event):
        """Add dropped media files (from the file manager or Collections) to
        the timeline, one after another from the drop position."""
        pos = self.mapToScene(event.pos())
        start_frame = max(0, int(pos.x() / self.units_per_frame))
        track_index = min(max(0, int(pos.y() / TRACK_HEIGHT)), len(self.tracks) - 1)

        added = False
        for url in event.mimeData().urls():
            filepath = url.toLocalFile()
            media_type = get_media_type_from_ext(os.path.splitext(filepath)[1].lower())
            if media_type is None or not os.path.exists(filepath):
                continue
            clip = self.add_clip(
                {
                    "_TYPE": media_type,
                    "name": os.path.basename(filepath),
                    "mode": "Browse",
                    "browse.path": filepath,
                },
                start_frame=start_frame,
                track_index=track_index,
            )
            start_frame += clip.frame_count
            added = True

        if not added:
            event.ignore()
            return

        self.update_scene_rect()
        self.studio.save()
        event.acceptProposedAction()

    def _get_snap_candidates(self):
        """Start and end x positions of the unselected clips."""
        snap_points = []
        for clip in self.clips.values():
            if not clip.isSelected():
                snap_points.extend([clip.pos().x(), clip.pos().x() + clip.rect().width()])
        return snap_points

    def mouseReleaseEvent(self, event):
        self._is_scrubbing = False
        super().mouseReleaseEvent(event)

    def mousePressEvent(self, event):
        if self.new_members:
            self.add_entity()
            return

        pos = self.mapToScene(event.pos())
        item = self.scene.itemAt(pos, self.transform())

        # If click in empty area (not on a clip), seek playhead to clicked position
        # Ctrl+click draws selection instead
        is_loop_flag = (item is not None
                        and isinstance(item.group(), self.LoopFlagItem))
        if not isinstance(item, self.MediaMember) and not is_loop_flag:
            is_ctrl_held = event.modifiers() & Qt.ControlModifier
            is_left = event.button() == Qt.LeftButton
            is_right = event.button() == Qt.RightButton

            if (is_left and not is_ctrl_held) or is_right:
                self.scene.clearSelection()
                frame = max(0, int(pos.x() / self.units_per_frame))
                self.studio.preview_panel.stop_playback()
                self.set_playhead_frame(frame)
                self._on_playhead_moved()
                # Start scrubbing mode for left button drag
                if is_left:
                    self._is_scrubbing = True

        # Only allow rubber band selection when Ctrl is held
        if event.modifiers() & Qt.ControlModifier:
            self.setDragMode(QGraphicsView.RubberBandDrag)
        else:
            self.setDragMode(QGraphicsView.NoDrag)

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        mouse_point = self.mapToScene(event.pos())

        # Handle scrubbing (dragging playhead)
        if self._is_scrubbing:
            frame = max(0, int(mouse_point.x() / self.units_per_frame))
            self.set_playhead_frame(frame)
            self._on_playhead_moved()
            event.accept()
            return

        if self.new_members:
            # Anchor the first clip centred on the mouse; the rest keep
            # their relative offsets
            first_entity = self.new_members[0][1]
            base_x = mouse_point.x() - first_entity.rect().width() / 2
            base_y = (mouse_point.y() // TRACK_HEIGHT) * TRACK_HEIGHT
            for offset, entity in self.new_members:
                entity.setPos(
                    max(0, base_x + offset.x()),
                    max(0, base_y + offset.y()),
                )

            self.scene.update()
            self.update()

        super().mouseMoveEvent(event)

    def keyPressEvent(self, event):
        key = event.key()
        ctrl = event.modifiers() == Qt.ControlModifier
        if key in (Qt.Key_Delete, Qt.Key_Escape) and self.new_members:
            self.cancel_new_entity()
        elif key == Qt.Key_Delete:
            self.studio.delete_clip()
        elif key == Qt.Key_Escape:
            self.scene.clearSelection()
        elif ctrl and key == Qt.Key_C:
            self.studio.copy_clips()
        elif ctrl and key == Qt.Key_V:
            self.studio.paste_clips()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    class PlayheadItem(QGraphicsLineItem):
        """Draggable playhead indicator for the timeline."""

        def __init__(self, timeline_view, height):
            super().__init__(0, 0, 0, height)
            self.timeline_view = timeline_view
            pen = QPen(QColor(255, 0, 0), 2)
            pen.setCosmetic(True)  # fixed width regardless of zoom
            self.setPen(pen)
            self.setFlag(QGraphicsItem.ItemIsMovable, True)
            self.setFlag(QGraphicsItem.ItemIsSelectable, False)
            self.setFlag(QGraphicsItem.ItemSendsGeometryChanges, True)
            self.setZValue(100)  # Ensure playhead is on top

        def itemChange(self, change, value):
            """Constrain playhead to horizontal movement at x >= 0."""
            if change == QGraphicsItem.ItemPositionChange:
                self.timeline_view.scene.clearSelection()
                return QPointF(max(0.0, QPointF(value).x()), 0)
            # Only notify timeline if this is a user-initiated drag, not a programmatic update
            if change == QGraphicsItem.ItemPositionHasChanged and not self.timeline_view._updating_playhead:
                self.timeline_view.studio.preview_panel.stop_playback()
                self.timeline_view._on_playhead_moved()
            return super().itemChange(change, value)

    class LoopFlagItem(QGraphicsItemGroup):
        """Loop start/end flag, dragged by a small handle and snapped to frames."""

        def __init__(self, timeline_view, frame, is_start=True):
            super().__init__()
            from gui.gui_utils.style import TEXT_COLOR
            self.timeline_view = timeline_view
            self.frame = frame
            self._is_start = is_start
            self._dragging = False
            self._drag_offset = 0

            color = QColor(TEXT_COLOR)
            pen = QPen(color, 1)
            pen.setCosmetic(True)

            # Vertical line spanning full timeline height
            self._line = QGraphicsLineItem(0, 0, 0, len(timeline_view.tracks) * TRACK_HEIGHT)
            self._line.setPen(pen)
            self.addToGroup(self._line)

            # 10x10 handle, outside the loop region
            self._handle = QGraphicsRectItem(-10 if is_start else 0, 0, 10, 10)
            self._handle.setBrush(QBrush(color))
            self._handle.setPen(QPen(Qt.NoPen))
            self.addToGroup(self._handle)

            self.setZValue(99)
            self.setFlag(QGraphicsItem.ItemIsMovable, False)
            self.setPos(frame * timeline_view.units_per_frame, 0)

        def update_height(self, h):
            """Resize the vertical line when tracks change."""
            self._line.setLine(0, 0, 0, h)

        def mousePressEvent(self, event):
            handle_rect = self._handle.mapToScene(self._handle.boundingRect()).boundingRect()
            if handle_rect.contains(event.scenePos()):
                self._dragging = True
                self._drag_offset = event.scenePos().x() - self.pos().x()
                event.accept()
            else:
                event.ignore()

        def mouseMoveEvent(self, event):
            if not self._dragging:
                event.ignore()
                return
            self.setPos(max(0.0, event.scenePos().x() - self._drag_offset), 0)
            event.accept()

        def mouseReleaseEvent(self, event):
            if not self._dragging:
                event.ignore()
                return
            self._dragging = False

            # Snap to nearest frame, keeping start < end
            tv = self.timeline_view
            upf = tv.units_per_frame
            frame = max(0, round(self.pos().x() / upf))
            other = tv.loop_end_flag if self._is_start else tv.loop_start_flag
            if other is not None:
                other_frame = round(other.pos().x() / upf)
                frame = min(frame, other_frame - 1) if self._is_start else max(frame, other_frame + 1)
            self.frame = frame
            self.setPos(frame * upf, 0)
            event.accept()

    class MediaMember(QGraphicsRectItem):  # akin to DraggableMember
        (NoHandle, Left, Right) = range(3)
        """Represents a media clip on the timeline."""

        def __init__(
            self,
            timeline_view,
            member_id: str,
            member_config: Dict[str, Any],
            start_frame: int = 0,
            in_frame: int = 0,
            out_frame: int = None,
            track_index: int = 0
    ):
            super().__init__()
            from gui.gui_utils.style import TEXT_COLOR
            color = QColor(TEXT_COLOR)
            color.setAlphaF(0.1)
            self.setBrush(QBrush(color))

            self.timeline_view = timeline_view
            self.member_id = member_id
            self.member_config = member_config
            self.member_type = member_config.get('_TYPE', 'video')

            self.filepath = None  # member_config.get('browse.path', '')
            self.filename = None  # os.path.basename(self.filepath)
            self.source_frame_count = 150

            self.track_index = track_index or 0

            # Frame-based positioning
            self.start_frame = start_frame
            self.in_frame = in_frame
            self.out_frame = out_frame

            # Lazy preview loader (handles both waveform and video previews)
            self.waveform_loader = self.WaveformLazyLoader(self)
            self.thumbnail_loader = self.ThumbnailLazyLoader(self)

            self.set_source_filepath(member_config.get('browse.path', ''))
            self.setPos(self.start_frame * self.timeline_view.units_per_frame, self.track_index * TRACK_HEIGHT)

            # Transformation attributes for video preview
            self.scale = member_config.get('scale', 1.0)
            self.pos_x = member_config.get('pos_x', 0.0)
            self.pos_y = member_config.get('pos_y', 0.0)
            self.rotation = member_config.get('rotation', 0.0)

            # --- State for lock and resizing logic ---
            self.is_locked = False
            self.is_disabled = False
            self.is_resizing = False
            self.current_resize_handle = self.NoHandle
            self.setFlag(QGraphicsItem.ItemIsMovable)
            self.setFlag(QGraphicsItem.ItemIsSelectable)
            self.setFlag(QGraphicsItem.ItemSendsGeometryChanges)
            self.setAcceptHoverEvents(True)

        @property
        def duration(self) -> float:
            """Duration in seconds of the clip after any trimming."""
            fps = self.timeline_view.studio.project_fps
            return (self.out_frame - self.in_frame) / fps

        @property
        def frame_count(self) -> int:
            """Number of frames in the trimmed portion of the clip."""
            return max(0, self.out_frame - self.in_frame)

        @property
        def start_time(self) -> float:
            """Start time in seconds (for compatibility with preview/decode)."""
            return frame_to_time(self.start_frame, self.timeline_view.studio.project_fps)

        @property
        def in_point(self) -> float:
            """In point in seconds (for compatibility with preview/decode)."""
            return frame_to_time(self.in_frame, self.timeline_view.studio.project_fps)

        @property
        def out_point(self) -> float:
            """Out point in seconds (for compatibility with preview/decode)."""
            return frame_to_time(self.out_frame, self.timeline_view.studio.project_fps)

        def to_dict(self) -> dict:
            """Serialize clip to dictionary with frame-based values."""
            return {
                'member_config': self.member_config,
                'start_frame': self.start_frame,
                'in_frame': self.in_frame,
                'out_frame': self.out_frame,
                'track_index': self.track_index,
                'is_locked': self.is_locked,
                'is_disabled': self.is_disabled,
            }

        def calculate_visible_frames(self):
            """Returns (start_frame, end_frame) in source media coords, or None."""
            timeline = self.timeline_view
            upf = timeline.units_per_frame

            # Viewport bounds in frames
            vp = timeline.mapToScene(timeline.viewport().rect()).boundingRect()
            view_start = int(vp.x() / upf)
            view_end = int((vp.x() + vp.width()) / upf)

            # Clip bounds on timeline
            clip_start = self.start_frame
            clip_end = clip_start + self.frame_count

            # Intersection
            vis_start = max(clip_start, view_start)
            vis_end = min(clip_end, view_end)
            if vis_start >= vis_end:
                return None

            # Convert to source media frames + padding
            PADDING_FRAMES = 50
            src_start = vis_start - clip_start + self.in_frame  # - PADDING_FRAMES
            src_end = vis_end - clip_start + self.in_frame  # + PADDING_FRAMES

            return (max(self.in_frame, src_start), min(self.out_frame, src_end))
        
        def max_out_frame(self):
            """Media clips can't extend beyond their source duration (images can)."""
            if self.member_type != 'image' and self.filepath and os.path.isfile(self.filepath):
                return self.source_frame_count
            return math.inf

        def update_rect(self):
            """Resize the clip to its frame count."""
            self.setRect(0, 0, self.frame_count * self.timeline_view.units_per_frame, CLIP_HEIGHT)

        def invalidate_previews(self):
            self.waveform_loader.invalidate_cache()
            self.thumbnail_loader.invalidate_cache()

        def set_out_frame(self, new_out_frame: int):
            """Set out_frame with the same constraints as drag-resize, and update geometry."""
            self.out_frame = max(min(self.max_out_frame(), new_out_frame), self.in_frame + 1)
            self.update_rect()
            self.invalidate_previews()

        def set_source_filepath(self, filepath: str):
            self.filepath = filepath
            self.filename = os.path.basename(self.filepath)
            studio = self.timeline_view.studio
            if self.member_type == '3d_camera':
                from plugins.studio.utils.camera_source import revision
                from plugins.studio.utils.scene3d import read_scene
                self.proxy = None
                self.version = revision(filepath)
                studio.camera_check.start(800)
                try:
                    data = read_scene(filepath)
                    camera = next(o for o in data['objects'] if o['id'] == self.member_config['camera_id']
                                  and o['kind'] == 'Camera')
                    self.member_config['name'] = self.filename + ' · ' + camera['name']
                    self.source_frame_count = math.ceil(data['frames'] * studio.project_fps / data['fps'])
                    self.camera_error = False
                except (OSError, ValueError, StopIteration, KeyError):
                    self.source_frame_count = self.out_frame or self.in_frame + 1
                    self.camera_error = True
                # Keep existing edits intact when a linked scene gets shorter.
                self.source_frame_count = max(self.source_frame_count, self.out_frame or 0)
                self.update()
            else:
                self.source_frame_count = int(get_media_duration(self.filepath) * studio.project_fps)

            if self.out_frame is None:
                self.out_frame = self.source_frame_count
            else:
                self.out_frame = min(self.out_frame, self.max_out_frame())

            self.update_rect()
            self.invalidate_previews()

        def effective_volume(self) -> float:
            """Clip volume scaled by its track's volume, in percent."""
            tracks = self.timeline_view.studio.track_control_panel.get_config()
            track_volume = tracks[self.track_index].get('volume', 100) if self.track_index < len(tracks) else 100
            return self.member_config.get('volume', 100) * track_volume / 100

        def itemChange(self, change, value):
            if change == QGraphicsItem.ItemPositionChange:
                new_pos = QPointF(value)

                # Snap Y to track rows, clamped to valid range
                max_track = len(self.timeline_view.tracks) - 1
                new_pos.setY(max(0, min(max_track * TRACK_HEIGHT, round(new_pos.y() / TRACK_HEIGHT) * TRACK_HEIGHT)))

                # Lock: prevent horizontal movement
                if self.is_locked:
                    new_pos.setX(self.pos().x())
                else:
                    # Snap X to other clips, then constrain to non-negative
                    new_pos.setX(self._apply_snapping(max(0, new_pos.x())))

                # Update clip properties (frame-based)
                self.start_frame = int(new_pos.x() / self.timeline_view.units_per_frame)
                self.track_index = int(new_pos.y() / TRACK_HEIGHT)
                self.timeline_view.update_scene_rect()

                return new_pos
            elif change == QGraphicsItem.ItemSelectedHasChanged:
                self.setZValue(1 if value else 0)
            return super().itemChange(change, value)

        def _apply_snapping(self, x_pos, snap_threshold=15):
            """Snap the clip's start or end to the first nearby edge of another clip."""
            for snap_point in self.timeline_view._get_snap_candidates():
                for clip_edge in (x_pos, x_pos + self.rect().width()):
                    if abs(clip_edge - snap_point) < snap_threshold:
                        return x_pos + (snap_point - clip_edge)
            return x_pos

        def get_handle_at(self, pos: QPointF):
            """Left or right resize handle at pos, with a fixed screen-pixel size."""
            rect = self.boundingRect()
            zoom = self.timeline_view.transform().m11()
            handle_size = 15 / zoom if zoom > 0 else 15

            if pos.x() - rect.left() < handle_size:
                return self.Left
            if rect.right() - pos.x() < handle_size:
                return self.Right
            return self.NoHandle

        def mousePressEvent(self, event):
            handle = self.NoHandle if self.is_locked else self.get_handle_at(event.pos())
            if handle != self.NoHandle and self.isSelected():
                self.is_resizing = True
                self.current_resize_handle = handle
                self._resize_start = (self.pos(), event.scenePos().x(), self.in_frame, self.out_frame)
                self.setFlag(QGraphicsItem.ItemIsMovable, False)
                event.accept()
            else:
                super().mousePressEvent(event)

        def mouseMoveEvent(self, event):
            if not self.is_resizing:
                super().mouseMoveEvent(event)
                return

            start_pos, start_mouse_x, in_frame, out_frame = self._resize_start
            ppf = self.timeline_view.units_per_frame
            delta_frames = int((event.scenePos().x() - start_mouse_x) / ppf)

            # # Calculate source frame count (can't extend beyond source duration)
            # source_frame_count = time_to_frame(self.duration, fps)

            if self.current_resize_handle == self.Left:
                # Can't extend before the source start, and must leave at least 1 frame
                self.in_frame = min(max(0, in_frame + delta_frames), out_frame - 1)
                self.setPos(start_pos.x() + (self.in_frame - in_frame) * ppf, start_pos.y())
            else:
                self.out_frame = max(min(self.max_out_frame(), out_frame + delta_frames), in_frame + 1)
            self.update_rect()
            event.accept()

        def mouseReleaseEvent(self, event):
            if self.is_resizing:
                self.is_resizing = False
                self.current_resize_handle = self.NoHandle
                self.setFlag(QGraphicsItem.ItemIsMovable, True)
                self.invalidate_previews()  # trim points changed
                self.timeline_view.update_scene_rect()
                event.accept()
            else:
                super().mouseReleaseEvent(event)
            self.timeline_view.studio.save()

        # # def save_pos(self):
        # #     new_loc_x = max(0, int(self.x()))
        # #     new_loc_y = max(0, int(self.y()))

        # #     current_size = self.member_proxy.size() # * self.member_proxy.scale()

        # #     members = self.workflow_settings.config.get('members', [])
        # #     member = next((m for m in members if m['id'] == self.id), None)

        # #     if member:
        # #         pos_changed = new_loc_x != member.get('loc_x') or new_loc_y != member.get('loc_y')
        # #         size_changed = not math.isclose(current_size.width(), member.get('width', 0)) or \
        # #                     not math.isclose(current_size.height(), member.get('height', 0))
        # #         if not pos_changed and not size_changed:
        # #             return

        # #     self.workflow_settings.update_config()

        def hoverMoveEvent(self, event):
            on_handle = (not self.is_resizing and self.isSelected()  # or self.workflow_settings.view.mini_view:
                         and self.get_handle_at(event.pos()) != self.NoHandle)
            self.setCursor(Qt.SizeHorCursor if on_handle else Qt.ArrowCursor)
            super().hoverMoveEvent(event)

        def hoverLeaveEvent(self, event):
            self.setCursor(Qt.ArrowCursor)
            super().hoverLeaveEvent(event)

        def paint(self, painter, option, widget):
            if self.is_disabled:
                painter.setOpacity(0.2)
            # Draw base rectangle
            super().paint(painter, option, widget)
            rect = self.rect()

            if self.member_type == '3d_camera':
                painter.save()
                painter.setClipRect(rect)
                painter.setPen(QColor('#ff9977' if self.camera_error else '#77caff'))
                label = 'Missing scene or camera' if self.camera_error else self.member_config['name']
                painter.drawText(rect.adjusted(6, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, '3D  ' + label)
                painter.restore()
            elif self.member_type == 'audio':
                # Audio: waveform fills full height
                self._draw_waveform(painter, rect)
            else:
                # Video: top half thumbnails, bottom half waveform
                half_height = rect.height() / 2
                self._draw_thumbnails(painter, QRectF(rect.x(), rect.y(), rect.width(), half_height))
                self._draw_waveform(painter, QRectF(rect.x(), rect.y() + half_height, rect.width(), half_height))

            if self.is_locked:
                self._draw_lock_indicator(painter, rect)

            if system.manager.gens.is_clip_unread(self.timeline_view.studio, self.member_id):
                self._draw_unread_indicator(painter, rect)

        def mouseDoubleClickEvent(self, event):
            if self.member_type != '3d_camera':
                return super().mouseDoubleClickEvent(event)
            event.accept()
            timeline = self.timeline_view
            timeline.studio.preview_panel.stop_playback()
            offset = timeline.get_playhead_frame() - self.start_frame
            frame = self.in_frame + (offset if 0 <= offset < self.frame_count else 0)
            from plugins.studio.utils.scene3d import show_page
            show_page('three_d').open_file(self.filepath, self.member_config['camera_id'],
                                           frame / timeline.studio.project_fps)

        def _draw_unread_indicator(self, painter, rect):
            """Draw an accent dot in the clip's top-right corner to indicate an
            unseen generation result."""
            painter.save()
            from gui.gui_utils.style import ACCENT_COLOR_1
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(ACCENT_COLOR_1))
            radius = 4
            painter.drawEllipse(
                QPointF(rect.right() - radius - 3, rect.top() + radius + 3),
                radius, radius,
            )
            painter.restore()

        def _draw_lock_indicator(self, painter, rect):
            """Draw a white line at the bottom of the clip to indicate lock."""
            painter.save()
            from gui.gui_utils.style import TEXT_COLOR
            lock_color = QColor(TEXT_COLOR)
            lock_color.setAlphaF(0.6)
            painter.setPen(QPen(lock_color, 1))
            y = rect.bottom() - 1
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            painter.restore()

        def _draw_waveform(self, painter, rect):
            """Draw waveform visualization in the given rect using lazy-loaded data."""
            waveform_result = self.waveform_loader.get_visible_waveform()
            if not waveform_result or not waveform_result[0]:
                return
            waveform_data, start_frame, end_frame = waveform_result

            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setClipRect(rect)

            # The data spans source frames start..end; place it in clip-local coordinates
            upf = self.timeline_view.units_per_frame
            x_start = rect.x() + (start_frame - self.in_frame) * upf
            waveform_width = (end_frame - start_frame) * upf
            sample_width = waveform_width / len(waveform_data)
            center_y = rect.y() + rect.height() / 2
            max_amplitude = rect.height() * 0.4

            # Upper half left to right, then the mirrored lower half back
            path = QPainterPath()
            path.moveTo(x_start, center_y)
            for i, peak in enumerate(waveform_data):
                path.lineTo(x_start + i * sample_width, center_y - peak * max_amplitude)
            path.lineTo(x_start + waveform_width, center_y)
            for i in reversed(range(len(waveform_data))):
                path.lineTo(x_start + i * sample_width, center_y + waveform_data[i] * max_amplitude)
            path.closeSubpath()

            from gui.gui_utils.style import TEXT_COLOR, PRIMARY_COLOR
            text_color = QColor(TEXT_COLOR)
            primary_color = QColor(PRIMARY_COLOR)
            midway_color = QColor(
                (text_color.red() + primary_color.red()) // 2,
                (text_color.green() + primary_color.green()) // 2,
                (text_color.blue() + primary_color.blue()) // 2,
            )

            # Below 100% volume fades the waveform out, above 100% tints it
            # green (200% = full tint)
            volume = self.effective_volume()
            alpha = min(volume, 100) / 100.0
            green_factor = max(volume - 100, 0) / 100.0

            def apply_volume_color(color):
                g = min(255, int(color.green() + (255 - color.green()) * green_factor * 0.6))
                result = QColor(color.red(), g, color.blue())
                result.setAlphaF(alpha)
                return result

            # Draw center line
            center_line_color = apply_volume_color(midway_color)
            center_line_color.setAlphaF(max(alpha, 0.4))
            painter.setPen(QPen(center_line_color, 1))
            painter.drawLine(QPointF(rect.x(), center_y), QPointF(rect.x() + rect.width(), center_y))

            # Fill with gradient (with volume-based coloring)
            gradient = QLinearGradient(0, center_y - max_amplitude, 0, center_y + max_amplitude)
            gradient.setColorAt(0, apply_volume_color(text_color))
            gradient.setColorAt(0.5, apply_volume_color(midway_color))
            gradient.setColorAt(1, apply_volume_color(text_color))

            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(gradient))
            painter.drawPath(path)

            painter.restore()

        def _draw_thumbnails(self, painter, rect):
            """Draw video thumbnails in the given rect using lazy-loaded previews."""
            thumbnail_result = self.thumbnail_loader.get_visible_previews()
            if not thumbnail_result or not thumbnail_result[0]:
                return
            preview_cache, _, _, frame_stride = thumbnail_result

            painter.save()
            painter.setClipRect(rect)

            # Each thumbnail is stretched over the frame_stride frames it represents
            upf = self.timeline_view.units_per_frame
            for frame_num, pixmap in preview_cache.items():
                x = rect.x() + (frame_num - self.in_frame) * upf
                painter.drawPixmap(QRectF(x, rect.y(), frame_stride * upf, pixmap.height()).toRect(), pixmap)

            painter.restore()

        class WaveformLazyLoader:
            """Lazy loads waveform data for visible portions."""
            SAMPLES_PER_FRAME = 4
            MAX_DISPLAY_SAMPLES = 2000

            def __init__(self, media_member):
                self.member = media_member
                self._waveform_range = None  # (start_frame, end_frame)
                self._waveform_data = None   # waveform list
                self._waveform_loading = False
                self._generation = 0  # bumped on invalidate, so stale loads are dropped

            def get_visible_waveform(self):
                """Returns (waveform_data, start_frame, end_frame) or None if off-screen."""
                visible = self.member.calculate_visible_frames()
                if visible is None:
                    return None
                start, end = visible

                # Trigger async load if cache doesn't cover visible region
                cached = self._waveform_range and self._waveform_data
                covered = cached and self._waveform_range[0] <= start and self._waveform_range[1] >= end
                if not covered and not self._waveform_loading:
                    self._waveform_loading = True
                    asyncio.ensure_future(self._load_waveform(start, end, self._generation))

                # Return cached data if available (even if stale, while loading)
                if cached:
                    return (self._get_display_samples(), *self._waveform_range)
                return None

            def _get_display_samples(self):
                """Return cached data, interpolated to at most MAX_DISPLAY_SAMPLES."""
                num_samples = len(self._waveform_data)
                if num_samples <= self.MAX_DISPLAY_SAMPLES:
                    return self._waveform_data
                indices = np.linspace(0, num_samples - 1, self.MAX_DISPLAY_SAMPLES)
                return np.interp(indices, np.arange(num_samples), self._waveform_data).tolist()

            async def _load_waveform(self, start_frame, end_frame, generation):
                """Extract waveform for frame range using ffmpeg fast seeking."""
                member = self.member
                filepath = member.filepath
                fps = member.timeline_view.studio.project_fps

                def _extract():
                    try:
                        # Use ffmpeg with fast seeking (-ss before -i)
                        cmd = [
                            get_ffmpeg_exe(), '-ss', str(start_frame / fps),
                            '-i', filepath,
                            '-t', str((end_frame - start_frame) / fps),
                            '-vn',  # No video
                            '-ac', '1',  # Mono
                            '-ar', '8000',  # Low sample rate (enough for waveform)
                            '-f', 's16le',  # Raw PCM
                            '-loglevel', 'error',
                            'pipe:1'
                        ]
                        result = subprocess.run(cmd, capture_output=True)
                        if result.returncode != 0:
                            return []

                        audio = np.abs(np.frombuffer(result.stdout, dtype=np.int16).astype(np.float32))
                        if len(audio) == 0:
                            return []

                        # Peak of each chunk, downsampled to the target resolution and normalized
                        num_samples = (end_frame - start_frame) * self.SAMPLES_PER_FRAME
                        chunk_size = max(1, len(audio) // num_samples)
                        peaks = np.maximum.reduceat(audio, np.arange(0, len(audio), chunk_size))
                        max_peak = peaks.max()
                        return (peaks / max_peak if max_peak > 0 else peaks).tolist()
                    except Exception as e:
                        print(f"Error extracting waveform: {e}")
                        return []

                waveform = await asyncio.to_thread(_extract)
                if generation != self._generation:
                    return
                self._waveform_loading = False

                if waveform:
                    self._waveform_range = (start_frame, end_frame)
                    self._waveform_data = waveform
                    member.update()

            def invalidate_cache(self):
                """Clear all caches when clip changes."""
                self._waveform_range = None
                self._waveform_data = None
                self._waveform_loading = False
                self._generation += 1

        class ThumbnailLazyLoader:
            """Lazy loads video preview data for visible portions."""

            def __init__(self, media_member):
                self.member = media_member
                self.aspect_ratio = None

                # Preview cache
                self._preview_cache = {}      # {frame_num: QPixmap}
                self._preview_range = None    # (start_frame, end_frame, frame_stride)
                self._preview_loading = False

                # Stale cache fallback (shown while fresh data loads)
                self._stale_cache = {}
                self._stale_range = None

                # Debounce state
                self._pending_load_args = None
                self._load_generation = 0

            def get_visible_previews(self):
                """Returns (preview_dict, start_frame, end_frame, frame_stride) or None.

                preview_dict maps frame numbers to thumbnails.
                frame_stride: number of source frames each thumbnail represents.
                """
                if self.member.member_type == 'audio':
                    return None

                visible_frames = self.member.calculate_visible_frames()
                if visible_frames is None:
                    return None
                start_frame, end_frame = visible_frames
                frame_span = end_frame - start_frame

                # Thumbnails are half the clip height (minus padding), at the
                # video's aspect ratio (default 16:9). Fit as many as the
                # on-screen width of the visible span allows.
                thumb_height = int(self.member.rect().height() / 2) - 2
                thumb_width = int(thumb_height * (self.aspect_ratio or 16 / 9))
                timeline = self.member.timeline_view
                vp_rect = timeline.viewport().rect()
                pixels_per_unit = vp_rect.width() / timeline.mapToScene(vp_rect).boundingRect().width()
                visible_span_in_screen = frame_span * timeline.units_per_frame * pixels_per_unit
                num_thumbnails = max(1, int(visible_span_in_screen / thumb_width))
                # Frame stride: how many frames each thumbnail represents
                frame_stride = max(1, int(frame_span / num_thumbnails))
                # num_thumbnails += 1

                cache_valid = False
                zoom_changed = False
                if self._preview_range is not None:
                    cs, ce, _ = self._preview_range
                    if ce - cs != frame_span:
                        zoom_changed = True
                    elif cs <= start_frame and ce >= end_frame:
                        cache_valid = True

                # Keep showing the old zoom level's thumbnails while the new ones load
                if zoom_changed:
                    if self._preview_cache:
                        self._stale_cache = self._preview_cache
                        self._stale_range = self._preview_range
                    self._preview_cache = {}
                    self._preview_range = None

                # Trigger debounced async load if needed, with 300% overscan on each side for panning
                if not cache_valid and not self._preview_loading:
                    overscan = frame_span * 3
                    self._pending_load_args = (
                        max(self.member.in_frame, start_frame - overscan),
                        min(self.member.out_frame, end_frame + overscan),
                        frame_stride, thumb_height,
                    )
                    self._load_generation += 1
                    gen = self._load_generation
                    QTimer.singleShot(150 if zoom_changed else 50, lambda g=gen: self._on_debounce_fire(g))

                # Return fresh cache if available, falling back to stale cache while loading
                if self._preview_cache and self._preview_range:
                    return (self._preview_cache, *self._preview_range)
                if self._stale_cache and self._stale_range:
                    return (self._stale_cache, *self._stale_range)
                return None

            def _on_debounce_fire(self, generation):
                """Fire load only if this is still the latest request."""
                args = self._pending_load_args
                if generation != self._load_generation or self._preview_loading or args is None:
                    return
                self._pending_load_args = None
                self._preview_loading = True
                asyncio.ensure_future(self._load_previews(*args, generation))

            async def _load_previews(self, start_frame, end_frame, frame_stride, thumb_height, generation):
                """Extract video previews for the visible frame range.

                frame_stride: number of source frames each thumbnail represents.
                Uses a global semaphore to limit concurrent ffmpeg processes,
                and a disk cache to avoid re-extracting known frames.
                """
                async with _get_thumbnail_semaphore():
                    # Early exit if a newer load was requested while waiting
                    if self._pending_load_args is not None:
                        self._preview_loading = False
                        return

                    member = self.member
                    filepath = member.filepath
                    fps = member.timeline_view.studio.project_fps

                    def _extract():
                        try:
                            expected_frames = list(range(start_frame, end_frame, frame_stride))
                            cache_dir = _get_thumbnail_cache_dir()

                            def cache_path(frame_num):
                                return os.path.join(cache_dir, _thumb_cache_key(filepath, frame_num, thumb_height))

                            # Load already-extracted frames from the disk cache
                            previews = {}
                            for fn in expected_frames:
                                if os.path.exists(cache_path(fn)):
                                    image = QImage(cache_path(fn))
                                    if not image.isNull():
                                        previews[fn] = image
                            if len(previews) == len(expected_frames):
                                return previews

                            cmd = [get_ffmpeg_exe(), '-ss', str(start_frame / fps)]
                            if frame_stride >= 30:
                                cmd.extend(['-skip_frame', 'nokey'])
                            cmd.extend([
                                '-i', filepath,
                                '-t', str((end_frame - start_frame) / fps),
                                '-vf', f'fps={fps / frame_stride},scale=-1:{thumb_height}',
                                '-f', 'image2pipe',
                                '-vcodec', 'mjpeg',
                                '-q:v', '5',
                                '-loglevel', 'error',
                                'pipe:1'
                            ])
                            result = subprocess.run(cmd, capture_output=True)
                            if result.returncode != 0 or not result.stdout:
                                return previews

                            # Split the concatenated JPEGs at their start markers
                            data = result.stdout
                            starts = []
                            idx = data.find(b'\xff\xd8\xff')
                            while idx != -1:
                                starts.append(idx)
                                idx = data.find(b'\xff\xd8\xff', idx + 1)
                            ends = starts[1:] + [len(data)]

                            for fn, start, end in zip(expected_frames, starts, ends):
                                if fn in previews:
                                    continue
                                image = QImage()
                                image.loadFromData(data[start:end])
                                if not image.isNull():
                                    previews[fn] = image
                                    image.save(cache_path(fn), 'JPEG', 85)

                            return previews
                        except Exception as e:
                            print(f"Error extracting thumbnails: {e}")
                            return {}

                    images = await asyncio.to_thread(_extract)
                    if generation != self._load_generation:
                        return  # invalidated while loading
                    self._preview_loading = False

                    if images:
                        previews = {fn: QPixmap.fromImage(img) for fn, img in images.items()}
                        # Merge if stride matches existing cache
                        if self._preview_range and self._preview_range[2] == frame_stride:
                            self._preview_cache.update(previews)
                        else:
                            self._preview_cache = previews
                        self._preview_range = (start_frame, end_frame, frame_stride)
                        self._stale_cache = {}
                        self._stale_range = None
                        first = next(iter(images.values()))
                        self.aspect_ratio = first.width() / first.height()
                        member.update()

            def invalidate_cache(self):
                """Clear all caches when clip changes."""
                self._preview_cache = {}
                self._preview_range = None
                self._preview_loading = False
                self._stale_cache = {}
                self._stale_range = None
                self._pending_load_args = None
                self._load_generation += 1


class MemberConfigWidget(ConfigWidget):  # todo dedupe
    def __init__(self, parent):
        super().__init__(parent=parent)
        self.layout = CVBoxLayout(self)
        # self.object = None
        self.config_widget = None
        self.member_header_widget = HeaderFields(self)
        self.layout.addWidget(self.member_header_widget)
        self.hide()
    
    def load_config(self, json_config=None):
        super().load_config(json_config)
        self.member_header_widget.load_config(json_config)

    def get_config(self):
        if not self.config_widget:
            return {}
        header_config = self.member_header_widget.get_config()
        config = self.config_widget.get_config()
        return config | header_config

    def update_config(self):
        self.save_config()

    def save_config(self):
        if not self.config_widget:
            return
        config = self.get_config()

        studio = self.parent
        member_id = self.config_widget.member_id
        clip = studio.timeline.clips[member_id]
        old_filepath = clip.filepath

        config['_TYPE'] = clip.member_type
        clip.member_config = config

        # Update clip properties from config
        new_filepath = config.get('browse.path', '')
        if new_filepath != old_filepath:
            clip.set_source_filepath(new_filepath)

            # Refresh preview
            current_frame = studio.timeline.get_playhead_frame()
            studio.preview_panel.request_frame(current_frame)

        studio.update_config()

    def display_member(self, member):
        clear_layout(self.layout, skip_count=1)
        member_settings_class = get_member_settings_class(member.member_type)

        self.member_header_widget.setVisible(member_settings_class is not None)
        if not member_settings_class:
            return

        self.config_widget = member_settings_class(self)
        self.config_widget.member_id = member.member_id
        self.rebuild_member(config=member.member_config)

        self.show()

    def rebuild_member(self, config):
        clear_layout(self.layout, skip_count=1)  # 
        member_type = config.get('_TYPE', 'video')

        member_class = system.manager.modules.get_module_class('Members', module_name=member_type)
        if member_class:
            default_avatar = getattr(member_class, 'default_avatar', '')
            self.member_header_widget.widgets[0].schema[0]['default'] = default_avatar
            self.member_header_widget.build_schema()

        self.member_header_widget.load_config(config)
        self.member_header_widget.load()
        
        self.config_widget.load_config(config)
        self.config_widget.build_schema()
        self.config_widget.load()
        self.layout.addWidget(self.config_widget)

        if hasattr(self.config_widget, 'reposition_view'):
            self.config_widget.reposition_view()


class TrackControlPanel(ConfigWidget):
    """Panel containing controls for timeline tracks"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.studio = parent
        self.track_controls = []
        
        self.layout = CVBoxLayout(self)

        # Container for track controls
        self.tracks_container = QWidget()
        self.tracks_layout = CVBoxLayout(self.tracks_container)

        # Add track button at bottom
        self.add_track_btn = QPushButton("+ Add Track")
        self.add_track_btn.clicked.connect(self.on_add_track)

        # Layout assembly
        self.layout.addWidget(self.tracks_container)
        self.layout.addStretch(1)
        self.layout.addWidget(self.add_track_btn)
    
    def load(self):
        for track_control in self.track_controls:
            self.tracks_layout.removeWidget(track_control)
            track_control.deleteLater()
        self.track_controls = []

        tracks = self.studio.timeline.tracks
        for track_index, track_config in enumerate(tracks):
            track_control = self.TrackControl(self, track_index, track_config)
            self.track_controls.append(track_control)
            self.tracks_layout.addWidget(track_control)
    
    def get_config(self):
        return [track_control.get_config() for track_control in self.track_controls]

    def on_add_track(self):
        self.studio.timeline.tracks.append({})
        self.studio.load()
    
    def remove_track(self, track_index):
        self.studio.timeline.tracks.pop(track_index)
        self.studio.load()
    
    class TrackControl(ConfigFields):
        def __init__(self, parent, track_index, track_config):
            super().__init__(parent)
            self.track_index = track_index
            self.setFixedHeight(60)
            #
            self.setProperty('class', 'track-control')  # Set CSS class for styling
            self.schema = [
                {
                    'type': str,
                    'text': 'Track Name',
                    'transparent': True,
                    'default': 'Track 1',
                    'stretch_x': True,
                    'label_position': None,
                    'row_key': 0,
                },
                # {
                #     'text': 'M',
                #     'type': 'button_toggle',
                #     'label_position': None,
                #     'default': False,
                #     'tooltip': 'Mute track',
                #     'row_key': 0,
                # },
                # {
                #     'text': 'S',
                #     'type': 'button_toggle',
                #     'label_position': None,
                #     'default': False,
                #     'tooltip': 'Solo track',
                #     'row_key': 0,
                # },
                {
                    'text': '',
                    'icon_path': ':/resources/icon-dots.png',
                    'type': 'button',
                    'target': self.show_options_context_menu, # partial(parent.remove_track, self.track_index),
                    'label_position': None,
                    'default': False,
                    'tooltip': 'Remove track',
                    'row_key': 0,
                },
                {
                    'text': 'Volume',
                    'type': int,
                    'style': 'slider',
                    'minimum': 0,
                    'maximum': 100,
                    'default': 100,
                    'width': 50,
                    'label_position': None,
                    'row_key': 1,
                },
                {
                    'text': 'Pan',
                    'type': int,
                    'style': 'slider',
                    'minimum': -100,
                    'maximum': 100,
                    'default': 0,
                    'width': 50,
                    'left_label': 'L',
                    'right_label': 'R',
                    'show_slider_fill': False,
                    'slider_snap_to': 20,
                    'label_position': None,
                    'row_key': 1,
                },
            ]
            self.load_config(track_config)
            self.build_schema()
            self.load()
            volume_slider_widget = getattr(self, 'volume_wgt', None)
            if volume_slider_widget:
                volume_slider_widget.inner_widget.valueChanged.connect(lambda: QTimer.singleShot(50, self.redraw_clips_in_track))
        
        def redraw_clips_in_track(self):
            for clip in self.parent.studio.timeline.clips.values():
                if clip.track_index == self.track_index:
                    clip.update()

        def show_options_context_menu(self):
            CustomMenu(parent=self, schema=[
                {
                    'text': 'Delete Track',
                    'target': partial(self.parent.remove_track, self.track_index)
                },
                # {
                #     'text': ' Track',
                # }
            ]).show_popup_menu()

class PreviewClipItem(QGraphicsPixmapItem):
    """
    A transformable graphics item for the video preview.
    Wraps the video frame and provides handles for moving, resizing, and rotating.
    """
    NoHandle, TopLeft, TopRight, BottomLeft, BottomRight = range(5)
    OPPOSITE_CORNER = {
        TopLeft: QRectF.bottomRight,
        TopRight: QRectF.bottomLeft,
        BottomLeft: QRectF.topRight,
        BottomRight: QRectF.topLeft,
    }

    def __init__(self, preview_panel, media_member):
        super().__init__()
        self.preview_panel = preview_panel
        self.media_member = media_member
        self.camera_rect = QRectF()
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)
        self.setShapeMode(QGraphicsPixmapItem.BoundingRectShape)

        from gui.gui_utils.style import TEXT_COLOR, PRIMARY_COLOR
        self.handle_size = 10
        self.handle_brush = QBrush(QColor(TEXT_COLOR))
        self.handle_pen = QPen(QColor(PRIMARY_COLOR), 1)

        self.is_resizing = False
        self.is_rotating = False
        self.start_mouse_pos = QPointF()
        self.start_rotation = 0.0
        self.start_scale = 1.0

        self.update_from_member()

    def update_from_member(self):
        """Sync visual state from MediaMember data."""
        self.setPos(self.media_member.pos_x, self.media_member.pos_y)
        self.setRotation(self.media_member.rotation)
        self.setScale(self.media_member.scale)
        self.update_transform_origin()
        self.update()

    def update_transform_origin(self):
        """Set transform origin to center of content."""
        rect = self.content_rect()
        self.setTransformOriginPoint(rect.center())

    def set_pixmap(self, pixmap):
        if self.media_member.member_type == '3d_camera':
            studio = self.preview_panel.studio
            rect = QRectF(0, 0, studio.project_width, studio.project_height)
            if self.camera_rect != rect:
                self.prepareGeometryChange()
                self.camera_rect = rect
        self.setPixmap(pixmap)
        self.update_transform_origin()

    def boundingRect(self):
        base = self.content_rect()
        if base.isEmpty():
            return base
        margin = self.handle_size
        return base.adjusted(-margin, -margin, margin, margin)

    def content_rect(self):
        return self.camera_rect if not self.camera_rect.isEmpty() else super().boundingRect()

    def shape(self):
        if self.camera_rect.isEmpty():
            return super().shape()
        path = QPainterPath()
        path.addRect(self.camera_rect)
        return path

    def _store(self, **values):
        """Set transform values (pos_x, scale, ...) on the clip and its member config."""
        for key, value in values.items():
            setattr(self.media_member, key, value)
            self.media_member.member_config[key] = value

    def _handle_rects(self):
        """(handle, rect) for each corner handle, in local coordinates."""
        rect = self.content_rect()
        hs = self.handle_size
        return [
            (handle, QRectF(pt.x() - hs / 2, pt.y() - hs / 2, hs, hs))
            for handle, pt in (
                (self.TopLeft, rect.topLeft()),
                (self.TopRight, rect.topRight()),
                (self.BottomLeft, rect.bottomLeft()),
                (self.BottomRight, rect.bottomRight()),
            )
        ]

    def paint(self, painter, option, widget):
        pm = self.pixmap()
        if not pm or pm.isNull():
            return

        content = self.content_rect()
        inside = self.mapRectFromScene(self.preview_panel.canvas_rect.rect()).intersected(content)

        painter.save()
        if inside != content:
            # Only construct a clipping path when the item extends off canvas.
            outside = QPainterPath()
            outside.addRect(content)
            outside.addRect(inside)
            painter.setClipPath(outside, Qt.IntersectClip)
            painter.setOpacity(0.1)
            painter.drawPixmap(content, pm, QRectF(pm.rect()))
            painter.restore()
            painter.save()
            painter.setClipRect(inside, Qt.IntersectClip)
        painter.drawPixmap(content, pm, QRectF(pm.rect()))
        painter.restore()

        # Draw selection border and corner handles
        if self.isSelected():
            # painter.setPen(self.border_pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(content)

            painter.setPen(self.handle_pen)
            painter.setBrush(self.handle_brush)
            for _, rect in self._handle_rects():
                painter.drawRect(rect)

            # Rotation handle removed

    def get_handle_at(self, pos):
        if self.isSelected():
            for handle, rect in self._handle_rects():
                if rect.contains(pos):
                    return handle
        return self.NoHandle

    def mousePressEvent(self, event):
        # Ctrl+drag rotates
        if event.modifiers() & Qt.ControlModifier:
            self.is_rotating = True
            self.start_mouse_pos = event.scenePos()
            self.start_rotation = self.rotation()
            self.setFlag(QGraphicsItem.ItemIsMovable, False)  # Disable move while rotating
            event.accept()
            return

        handle = self.get_handle_at(event.pos())
        if handle == self.NoHandle:
            super().mousePressEvent(event)
            return

        self.is_resizing = True
        self.start_mouse_pos = event.scenePos()
        self.start_scale = self.scale()
        # Anchor the corner opposite the dragged handle, in scene coordinates
        self.opposite_corner_local = self.OPPOSITE_CORNER[handle](self.content_rect())
        self.opposite_corner_scene = self.mapToScene(self.opposite_corner_local)
        event.accept()

    def mouseMoveEvent(self, event):
        if self.is_resizing:
            # Scale uniformly by the change in distance from the anchored corner
            start_dist = (self.start_mouse_pos - self.opposite_corner_scene).manhattanLength()
            if start_dist > 0:
                current_dist = (event.scenePos() - self.opposite_corner_scene).manhattanLength()
                new_scale = self.start_scale * current_dist / start_dist
                self.setScale(new_scale)

                # Shift the item so the anchored corner stays where it was
                self.setPos(self.pos() + self.opposite_corner_scene - self.mapToScene(self.opposite_corner_local))
                self._store(scale=new_scale, pos_x=self.pos().x(), pos_y=self.pos().y())

        elif self.is_rotating:
            center = self.mapToScene(self.transformOriginPoint())
            current_pos = event.scenePos()
            angle = math.degrees(math.atan2(current_pos.y() - center.y(), current_pos.x() - center.x()))
            start_angle = math.degrees(math.atan2(self.start_mouse_pos.y() - center.y(), self.start_mouse_pos.x() - center.x()))
            new_rotation = self.start_rotation + angle - start_angle
            self.setRotation(new_rotation)
            self._store(rotation=new_rotation)

        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self.is_resizing = False
        self.is_rotating = False
        self.setFlag(QGraphicsItem.ItemIsMovable, True)  # Re-enable move
        self.preview_panel.hide_snap_lines()
        super().mouseReleaseEvent(event)
        self.preview_panel.studio.save()

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionChange and self.scene():
            new_pos = QPointF(value)
            if not self.is_resizing and not self.is_rotating:
                new_pos, active_lines = self.preview_panel.calculate_snap(self, new_pos)
                self.preview_panel.show_snap_lines(active_lines)

            self._store(pos_x=new_pos.x(), pos_y=new_pos.y())
            return new_pos

        return super().itemChange(change, value)

    def hoverMoveEvent(self, event):
        handle = self.get_handle_at(event.pos())
        if event.modifiers() & Qt.ControlModifier:
            self.setCursor(Qt.PointingHandCursor)  # Rotation cursor
        elif handle in (self.TopLeft, self.BottomRight):
            self.setCursor(Qt.SizeFDiagCursor)
        elif handle in (self.TopRight, self.BottomLeft):
            self.setCursor(Qt.SizeBDiagCursor)
        else:
            self.setCursor(Qt.SizeAllCursor if self.isSelected() else Qt.ArrowCursor)
        super().hoverMoveEvent(event)


class VideoPreviewPanel(QWidget):
    """Enhanced video preview panel with playback controls."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.studio = parent
        self.playback_workers = {}  # clip_id -> (thread, worker)
        self._retiring = set()  # prevent GC of fire-and-forget workers

        # Snap lines for preview items
        self.snap_lines = []  # List of QGraphicsLineItem for visual feedback
        self.snap_threshold_percent = 0.05  # 5% of canvas dimension
        
        # Owned by the app so garbage collecting a discarded panel
        # can't destroy the running thread.
        self.seek_decode_thread = QThread(QApplication.instance())
        self.seek_decode_worker = VideoDecodeWorker()
        self.seek_decode_worker.moveToThread(self.seek_decode_thread)
        self.seek_decode_worker.decode_request.connect(
            self.seek_decode_worker._on_decode_request, Qt.QueuedConnection)
        self.seek_decode_worker.frame_decoded.connect(self._on_seek_frame_decoded)
        self.seek_decode_thread.finished.connect(self.seek_decode_worker.close_cameras, Qt.DirectConnection)
        self.seek_decode_thread.start()
        QApplication.instance().aboutToQuit.connect(self.stop_threads)
        self.destroyed.connect(self.seek_decode_thread.quit)

        # Master timeline clock
        self.timeline_worker = None
        self.timeline_thread = None

        # state
        self.is_playing = False
        self.playback_speed = 1.0
        self._prev_video_active_ids = None
        self._prev_video_upcoming_ids = None
        self.audio_player = _AudioPlayer(studio=self.studio)

        # Floating "Open in studio" button
        self.studio_button = QPushButton("Open in studio", self)
        self.studio_button.setObjectName('videoStudioOpenButton')
        self.studio_button.setCursor(Qt.PointingHandCursor)
        self.studio_button.clicked.connect(lambda: self.studio.set_fullscreen(False))
        self.studio_button.hide()

        # Graphics View for Preview
        self.scene = QGraphicsScene(self)
        self.preview_view = QGraphicsView(self.scene)
        self.preview_view.setRenderHint(QPainter.Antialiasing)
        self.preview_view.setRenderHint(QPainter.SmoothPixmapTransform)
        self.preview_view.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        from gui.gui_utils.style import PRIMARY_COLOR
        self.preview_view.setBackgroundBrush(QBrush(QColor(PRIMARY_COLOR)))
        self.preview_view.setAlignment(Qt.AlignCenter)

        # Canvas background (the rendered area), contrasting with the view background
        from gui.gui_utils.style import SECONDARY_COLOR
        self.canvas_rect = self.scene.addRect(0, 0, 0, 0, QPen(Qt.NoPen), QBrush(QColor(SECONDARY_COLOR)))
        self.canvas_rect.setZValue(-100)  # Behind everything

        self.setup_ui()
        self.update_dimensions()

        # Enable mouse tracking to detect hover
        self.setMouseTracking(True)

    def setup_ui(self):
        """Build the preview panel UI."""
        layout = CVBoxLayout(self)

        # Frame preview widget
        layout.addWidget(self.preview_view)

        # Control panel
        controls = CHBoxLayout()
        
        # Play/Pause button
        self.play_button = QPushButton("▶")
        self.play_button.setFixedSize(25, 25)
        self.play_button.setProperty('class', 'icon-button')
        self.play_button.clicked.connect(self.toggle_playback)
        controls.addWidget(self.play_button)
        
        self.time_label = QLabel("00:00:00.00")
        self.time_label.setObjectName('videoStudioTimeLabel')
        controls.addWidget(self.time_label)

        controls.addStretch()

        # Speed control
        controls.addWidget(QLabel("Speed:"))
        self.speed_combo = QComboBox()
        self.speed_combo.addItems(["0.25x", "0.5x", "1x", "1.5x", "2x"])
        self.speed_combo.setCurrentText("1x")
        controls.addWidget(self.speed_combo)
        
        # Mute button for audio
        self.mute_button = QPushButton("🔊")
        self.mute_button.setFixedSize(25, 25)
        self.mute_button.setProperty('class', 'icon-button')
        self.mute_button.setCheckable(True)
        self.mute_button.setToolTip("Mute audio")
        self.mute_button.clicked.connect(self.toggle_mute)
        controls.addWidget(self.mute_button)

        layout.addLayout(controls)

    def update_dimensions(self):
        """Update scene dimensions and canvas indicator based on project settings."""
        width = self.studio.project_width
        height = self.studio.project_height

        # Scene rect is larger than canvas to allow off-canvas positioning
        margin = max(width, height)
        self.scene.setSceneRect(-margin, -margin, width + 2 * margin, height + 2 * margin)
        self.canvas_rect.setRect(0, 0, width, height)
        self.fit_canvas_in_view()
    
    # ---------- Playback control ----------
    def start_playback(self):
        """Start playback using master timeline worker."""
        if self.is_playing:
            return

        start_frame = self.studio.timeline.get_playhead_frame()
        fps = self.studio.project_fps

        # Start master clock (frame-based)
        self.timeline_thread = QThread()
        self.timeline_worker = TimelinePlaybackWorker(start_frame=start_frame, fps=fps)
        self.timeline_worker.moveToThread(self.timeline_thread)
        self.timeline_thread.started.connect(self.timeline_worker.run)
        self.timeline_worker.frame_updated.connect(self.on_frame_updated)
        self.timeline_worker.finished.connect(self.timeline_thread.quit)
        self.timeline_thread.start()

        # Start audio playback (still uses time)
        self.audio_player.play(frame_to_time(start_frame, fps))

        self.is_playing = True
        self.play_button.setText("⏸")

    def stop_playback(self):
        """Stop playback and terminate all workers."""
        self.is_playing = False
        self.play_button.setText("▶")
        self.audio_player.stop()

        # Stop master clock
        if self.timeline_worker:
            self.timeline_worker.stop()
        if self.timeline_thread and self.timeline_thread.isRunning():
            self.timeline_thread.quit()
            self.timeline_thread.wait()
        self.timeline_worker = None
        self.timeline_thread = None

        # Stop all clip workers
        for thread, worker in self.playback_workers.values():
            worker.stop()
            worker._ready.set()  # unblock if pre-warming
            if thread.isRunning():
                thread.quit()
                thread.wait()
        self.playback_workers.clear()
        self._prev_video_active_ids = None
        self._prev_video_upcoming_ids = None
        self._drain_retiring()

    def _drain_retiring(self):
        """Wait for workers retired by previous sync cycles to stop."""
        for thread, _ in list(self._retiring):
            if thread.isRunning():
                thread.quit()
                thread.wait()
        self._retiring.clear()

    def _retire_worker(self, clip_id):
        """Stop a clip's decode worker without blocking, deleting it once its thread finishes."""
        thread, worker = self.playback_workers.pop(clip_id)
        try:
            worker.frame_decoded.disconnect()
        except RuntimeError:
            pass
        worker.stop()
        worker._ready.set()  # unblock if pre-warming
        pair = (thread, worker)
        self._retiring.add(pair)
        thread.finished.connect(
            lambda p=pair: (
                self._retiring.discard(p),
                p[1].deleteLater(),
                p[0].deleteLater(),
            )
        )
        thread.quit()

    def _retire_all_video_workers(self):
        """Retire all video decode workers so they are recreated on
        the next ``sync_playback_workers`` call."""
        for clip_id in list(self.playback_workers):
            self._retire_worker(clip_id)
        self._prev_video_active_ids = None
        self._prev_video_upcoming_ids = None

    def on_frame_updated(self, current_frame: int):
        """Called by master clock every frame."""
        if not self.is_playing:
            return
        fps = self.studio.project_fps
        timeline = self.studio.timeline
        timeline.set_playhead_frame(current_frame)

        # Jump back to the loop start at the loop end
        if timeline.loop_start_flag is not None and current_frame >= timeline.get_loop_end_frame():
            start_frame = timeline.get_loop_start_frame()
            timeline.set_playhead_frame(start_frame)
            self.timeline_worker.seek(start_frame)
            self.audio_player.seek(frame_to_time(start_frame, fps))
            self._retire_all_video_workers()
            return

        # Auto-pan timeline to keep playhead centered
        playhead_scene_x = current_frame * timeline.units_per_frame
        if timeline.mapFromScene(playhead_scene_x, 0).x() > timeline.viewport().width() / 2:
            center_y = timeline.mapToScene(0, timeline.viewport().height() // 2).y()
            timeline.centerOn(playhead_scene_x, center_y)

        self.time_label.setText(format_timecode(current_frame, fps))

        current_time = frame_to_time(current_frame, fps)
        self.sync_playback_workers(current_time)
        self.audio_player.sync(current_time)

    def sync_playback_workers(self, current_time: float):
        """Start/stop decode workers based on active clips at current_time."""
        timeline = self.studio.timeline
        active_clips = timeline.clips_at_frame(round(current_time * self.studio.project_fps))
        upcoming_clips = timeline.clips_at_time(current_time + 1.0)
        active_ids = {c.member_id for c in active_clips}
        upcoming_ids = {c.member_id for c in upcoming_clips}

        for clip in active_clips:
            if clip.member_type == '3d_camera':
                self.request_camera(clip, current_time - clip.start_time + clip.in_point)
        # Skip redundant work if the clip set hasn't changed
        if active_ids == self._prev_video_active_ids and upcoming_ids == self._prev_video_upcoming_ids:
            return
        self._prev_video_active_ids = active_ids
        self._prev_video_upcoming_ids = upcoming_ids

        for item in self.preview_items():
            if item.media_member.member_type == '3d_camera' and item.media_member.member_id not in active_ids:
                self.scene.removeItem(item)
        # 1. Retire workers, and remove preview items, of clips no longer active or upcoming
        for clip_id in list(self.playback_workers):
            if clip_id not in active_ids | upcoming_ids:
                self._retire_worker(clip_id)
                item = self._preview_item(clip_id)
                if item:
                    self.scene.removeItem(item)

        # 2. Start workers for active clips, activating pre-warmed ones
        for clip in active_clips:
            entry = self.playback_workers.get(clip.member_id)
            if entry is None:
                self._start_worker(clip, max(0.0, current_time - clip.start_time + clip.in_point))
            elif entry[1]._prewarm:
                worker = entry[1]
                worker._prewarm = False
                worker.frame_decoded.connect(self._on_playback_frame_decoded)
                # Directly inject pre-decoded frame from main thread (zero latency)
                if worker._first_frame is not None:
                    self.show_frame(worker._first_frame[1], clip.member_id)
                    worker._first_frame_consumed = True
                worker._ready.set()

        # 3. Pre-warm workers for upcoming clips, parked at their in point
        for clip in upcoming_clips:
            if clip.member_id not in self.playback_workers and clip.member_id not in active_ids:
                self._start_worker(clip, clip.in_point, prewarm=True)

    def _start_worker(self, clip, start_time, prewarm=False):
        """Start a decode worker for a visual clip, from start_time in its media."""
        filepath = clip.filepath
        if clip.member_type == '3d_camera':
            return
        if not os.path.exists(filepath) or os.path.splitext(filepath)[1].lower() in AUDIO_EXTS:
            return

        thread = QThread()
        worker = VideoDecodeWorker(
            filepath=filepath, start_time=start_time,
            fps=self.studio.project_fps, clip_id=clip.member_id,
            prewarm=prewarm,
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(thread.quit)
        if not prewarm:
            worker.frame_decoded.connect(self._on_playback_frame_decoded)
        thread.start()
        self.playback_workers[clip.member_id] = (thread, worker)

    @Slot(np.ndarray, float, str)
    def _on_seek_frame_decoded(self, frame, _time, clip_id):
        clip = self.studio.timeline.clips.get(clip_id)
        if clip and clip.member_type == '3d_camera':
            task = self.seek_decode_worker.current_tasks.get(clip_id)
            if frame.shape[2] != 4 or not task or (not self.is_playing and task[1] != _time):
                return
            offset = self.studio.timeline.get_playhead_frame() - clip.start_frame
            if clip.camera_error or clip.is_disabled or not 0 <= offset < clip.frame_count:
                return
        self.show_frame(frame, clip_id)

    @Slot(np.ndarray, float, str)
    def _on_playback_frame_decoded(self, frame, _time, clip_id):
        if clip_id in self.playback_workers:  # else the worker was retired; ignore stale queued signal
            self.show_frame(frame, clip_id)

    def preview_items(self):
        return [item for item in self.scene.items() if isinstance(item, PreviewClipItem)]

    def _preview_item(self, clip_id):
        return next((item for item in self.preview_items() if item.media_member.member_id == clip_id), None)

    def show_frame(self, frame, clip_id):
        """Show a decoded frame in the clip's preview item, creating it if needed."""
        clip = self.studio.timeline.clips.get(clip_id)
        if frame is None or not clip:
            return

        frame = np.ascontiguousarray(frame)
        h, w, ch = frame.shape
        fmt = QImage.Format_RGBA8888 if ch == 4 else QImage.Format_RGB888
        pixmap = QPixmap.fromImage(QImage(frame.data, w, h, ch * w, fmt))

        item = self._preview_item(clip_id)
        if not item:
            item = PreviewClipItem(self, clip)
            item.setZValue(clip.track_index)
            self.scene.addItem(item)
        item.set_pixmap(pixmap)
        item.setVisible(True)

    def request_camera(self, clip, seconds):
        if clip.camera_error:
            self.seek_decode_worker.current_tasks.pop(clip.member_id, None)
            item = self._preview_item(clip.member_id)
            if item:
                self.scene.removeItem(item)
            return
        w, h = self.studio.preview_size()
        proxy = clip.proxy if clip.proxy and clip.proxy_size == (w, h) else None
        source = (clip.filepath, clip.version, clip.member_config['camera_id'],
                  w, h, proxy)
        worker = self.seek_decode_worker
        worker.current_tasks[clip.member_id] = (source, seconds)
        worker.decode_request.emit(source, seconds, clip.member_id)

    def request_frame(self, frame: int):
        """Request a single frame decode in background for all active clips."""
        fps = self.studio.project_fps
        active = self.studio.timeline.clips_at_frame(frame)
        self.time_label.setText(format_timecode(frame, fps))

        # Remove the preview items of clips no longer active
        active_ids = {c.member_id for c in active}
        for item in self.preview_items():
            if item.media_member.member_id not in active_ids:
                self.scene.removeItem(item)

        for clip in active:
            if clip.member_type == '3d_camera':
                self.request_camera(clip, (frame - clip.start_frame + clip.in_frame) / fps)
                continue
            # Audio clips don't need visual preview
            if clip.member_type == 'audio' or not os.path.exists(clip.filepath):
                continue

            # Time within the media file, from the clip's in point
            local_t = frame_to_time(frame - clip.start_frame + clip.in_frame, fps)

            # Mark the request current from the main thread, so stale queued
            # requests for the clip bail out early.
            self.seek_decode_worker.current_tasks[clip.member_id] = (clip.filepath, local_t)
            self.seek_decode_worker.decode_request.emit(clip.filepath, local_t, clip.member_id)

    def toggle_playback(self):
        if self.is_playing:
            self.stop_playback()
        else:
            self.start_playback()

    def toggle_mute(self):
        muted = self.mute_button.isChecked()
        self.mute_button.setText("🔇" if muted else "🔊")
        self.audio_player.set_muted(muted)
        if not muted and self.is_playing:
            self.audio_player.play(self.studio.timeline.get_playhead_time())

    def resizeEvent(self, event):
        """Reposition the studio button in the top right corner, and refit the canvas."""
        super().resizeEvent(event)
        hint = self.studio_button.sizeHint()
        self.studio_button.setGeometry(self.width() - hint.width() - 10, 10, hint.width(), hint.height())
        self.studio_button.raise_()
        self.fit_canvas_in_view()

    def fit_canvas_in_view(self):
        """Fit the canvas (project dimensions) into the view with some padding."""
        self.preview_view.fitInView(self.canvas_rect.rect().adjusted(-20, -20, 20, 20), Qt.KeepAspectRatio)

    def get_canvas_snap_lines(self):
        """Snap line positions of the canvas edges and centers, in scene coordinates."""
        rect = self.canvas_rect.rect()
        return {
            'left': rect.left(),
            'right': rect.right(),
            'top': rect.top(),
            'bottom': rect.bottom(),
            'vcenter': rect.center().x(),
            'hcenter': rect.center().y(),
        }

    def show_snap_lines(self, active_lines):
        """Show snap lines for the given keys ('left', 'vcenter', ...) of `get_canvas_snap_lines`."""
        self.hide_snap_lines()
        canvas = self.canvas_rect.rect()
        snap_positions = self.get_canvas_snap_lines()
        pen = QPen(QColor(255, 100, 100), 1, Qt.DashLine)
        pen.setCosmetic(True)

        for key in active_lines:
            pos = snap_positions[key]
            if key in ('left', 'right', 'vcenter'):
                line = QGraphicsLineItem(pos, canvas.top() - 100, pos, canvas.bottom() + 100)
            else:
                line = QGraphicsLineItem(canvas.left() - 100, pos, canvas.right() + 100, pos)
            line.setPen(pen)
            line.setZValue(1000)
            self.scene.addItem(line)
            self.snap_lines.append(line)

    def hide_snap_lines(self):
        """Remove all visible snap lines from the scene."""
        for line in self.snap_lines:
            self.scene.removeItem(line)
        self.snap_lines.clear()

    def calculate_snap(self, clip_item, new_pos):
        """
        Snap a PreviewClipItem's edges or center to the canvas edges or
        center, within 5% of the canvas size.
        Returns (snapped_pos, active_snap_line_keys).
        """
        canvas_snaps = self.get_canvas_snap_lines()
        canvas = self.canvas_rect.rect()
        threshold = max(canvas.width(), canvas.height()) * self.snap_threshold_percent
        content = clip_item.content_rect()
        scale = clip_item.scale()

        active_lines = []
        snapped = []
        for origin, size, keys in (
            (new_pos.x(), content.width() * scale, ('left', 'vcenter', 'right')),
            (new_pos.y(), content.height() * scale, ('top', 'hcenter', 'bottom')),
        ):
            # Closest (distance, key, offset) over the clip's start, end and center edges
            dist, key, offset = min(
                (abs(edge - canvas_snaps[key]), key, canvas_snaps[key] - edge)
                for edge in (origin, origin + size, origin + size / 2)
                for key in keys
            )
            if dist < threshold:
                origin += offset
                active_lines.append(key)
            snapped.append(origin)

        return QPointF(*snapped), active_lines

    def enterEvent(self, event):
        """Show studio button when mouse enters, but only if in fullscreen mode."""
        super().enterEvent(event)
        if self.studio.full_screen:
            self.studio_button.show()

    def leaveEvent(self, event):
        """Hide studio button when mouse leaves."""
        super().leaveEvent(event)
        self.studio_button.hide()
    
    def closeEvent(self, event):
        self.stop_threads()
        super().closeEvent(event)

    def stop_threads(self):
        self.stop_playback()
        # Clean up seek decode thread
        if self.seek_decode_thread and self.seek_decode_thread.isRunning():
            self.seek_decode_thread.quit()
            self.seek_decode_thread.wait()


class TimelinePlaybackWorker(QObject):
    """Worker that acts as a master clock for timeline playback (frame-based)."""
    frame_updated = Signal(int)  # Emits current frame number
    finished = Signal()

    def __init__(self, start_frame: int = 0, fps: float = 30.0, parent=None):
        super().__init__(parent)
        self.current_frame = start_frame
        self.fps = fps
        self._running = True
        self._seek_frame = None

    def stop(self):
        self._running = False

    def seek(self, frame):
        """Reset playback origin to a new frame."""
        self._seek_frame = frame

    def run(self):
        frame_duration = 1.0 / self.fps
        start_wall_time = time.time()
        start_frame = self.current_frame
        tick = 0

        while self._running:
            # Check for pending seek
            if self._seek_frame is not None:
                start_frame = self._seek_frame
                start_wall_time = time.time()
                tick = 0
                self._seek_frame = None

            now = time.time()
            elapsed = now - start_wall_time
            self.current_frame = start_frame + int(elapsed * self.fps)

            self.frame_updated.emit(self.current_frame)

            # Sleep until the next frame boundary to avoid accumulated drift
            tick += 1
            target_time = start_wall_time + tick * frame_duration
            sleep_time = target_time - time.time()
            if sleep_time > 0:
                time.sleep(sleep_time)

        self.finished.emit()


class VideoDecodeWorker(QObject):
    """Worker for sequential frame decoding using MoviePy.iter_frames()."""
    frame_decoded = Signal(np.ndarray, float, str)  # (frame, time_seconds, clip_id)
    finished = Signal()
    # new signal for requesting single frame decode (to connect externally)
    decode_request = Signal(object, float, str)  # (file path or camera request, seconds, clip ID)


    def __init__(self, filepath=None, start_time=0.0, fps=30.0, clip_id=None, prewarm=False, parent=None):
        super().__init__(parent)
        self.filepath = filepath
        self.start_time = start_time
        self.fps = fps
        self.clip_id = clip_id
        self._running = True
        self._prewarm = prewarm
        self._ready = threading.Event()
        self._first_frame = None  # (clip_time, numpy_frame) stored for direct consumption
        self._first_frame_consumed = False
        if not prewarm:
            self._ready.set()

        # Latest (filepath, timestamp) requested per clip, set from the main
        # thread in `request_frame`, so superseded requests are skipped
        self.current_tasks = {}
        self.camera_cache = None

    def close_cameras(self):
        if self.camera_cache:
            self.camera_cache.close()

    @Slot(object, float, str)
    def _on_decode_request(self, filepath, timestamp: float, clip_id: str):
        """Decode a single frame, unless a newer request for the clip superseded it."""
        task = (filepath, timestamp)
        if self.current_tasks.get(clip_id) != task:
            return

        try:
            if isinstance(filepath, tuple):
                if self.camera_cache is None:
                    from plugins.studio.utils.camera_source import PreviewCache
                    self.camera_cache = PreviewCache()
                frame = self.camera_cache.get(filepath, timestamp)
            elif not filepath or not os.path.exists(filepath):
                print(f"Filepath not found: {filepath}")
                return
            elif os.path.splitext(filepath)[1].lower() in IMAGE_EXTS:
                frame = load_image_frame(filepath)
                if frame is None:
                    print(f"Failed to load image: {filepath}")
                    return
            else:
                with VideoFileClip(filepath) as clip:
                    # Check again before get_frame (most expensive operation)
                    if self.current_tasks.get(clip_id) != task:
                        return
                    timestamp = max(0.0, min(timestamp, clip.duration or 0.0))
                    frame = clip.get_frame(timestamp).copy()

            current = self.current_tasks.get(clip_id)
            # A slow camera can lag the playhead. Show completed frames while
            # playing, but never after the underlying source has changed.
            if current == task or (isinstance(filepath, tuple) and current and current[0] == filepath):
                self.frame_decoded.emit(frame, timestamp, clip_id)
        except Exception as e:
            print(f"[SeekDecodeWorker Error] {e}")

    def stop(self):
        self._running = False

    def run(self):
        try:
            if not self.filepath or not os.path.exists(self.filepath):
                return

            frame_duration = 1.0 / self.fps

            # Handle images - emit same frame repeatedly
            if os.path.splitext(self.filepath)[1].lower() in IMAGE_EXTS:
                frame = load_image_frame(self.filepath)
                if frame is None:
                    return

                self._first_frame = (self.start_time, frame)

                self._ready.wait()
                if not self._running:
                    return

                t = self.start_time
                # Skip first emission if already consumed by activator
                if self._first_frame_consumed:
                    time.sleep(frame_duration)
                    t += frame_duration
                while self._running:
                    self.frame_decoded.emit(frame, t, self.clip_id)
                    time.sleep(frame_duration)
                    t += frame_duration
                return

            # Handle video
            with VideoFileClip(self.filepath) as clip:
                # Start iteration from the specified start time
                start_t = max(0, min(self.start_time, clip.duration - 0.001))  # Small offset to avoid edge case

                if start_t >= clip.duration:
                    print(f"[DecodeWorker] Start time {start_t} is beyond clip duration {clip.duration}")
                    return

                subclip = clip.subclipped(start_t)
                frame_gen = subclip.iter_frames(fps=self.fps, dtype="uint8", with_times=True)

                # Pre-decode first frame so it's ready instantly
                first = next(frame_gen, None)
                if first is not None:
                    t_first, frame_first = first
                    self._first_frame = (t_first + start_t, frame_first)

                self._ready.wait()
                if not self._running:
                    return

                start_wall = time.time()
                frame_index = 0

                # Emit pre-decoded first frame (skip if already consumed by activator)
                if first is not None:
                    if not self._first_frame_consumed:
                        t, frame = first
                        actual_time = t + start_t
                        self.frame_decoded.emit(frame, actual_time, self.clip_id)
                    frame_index += 1

                for t, frame in frame_gen:
                    if not self._running:
                        break

                    # Adjust time to be relative to the original clip
                    actual_time = t + start_t
                    self.frame_decoded.emit(frame, actual_time, self.clip_id)

                    # Sleep until absolute target time to prevent drift
                    frame_index += 1
                    target_time = start_wall + frame_index * frame_duration
                    sleep_time = target_time - time.time()
                    if sleep_time > 0:
                        time.sleep(sleep_time)

        except Exception as e:
            print(f"[DecodeWorker Error] {e}")
        finally:
            self.finished.emit()


def get_media_duration(filepath: str) -> float:
    """
    Get duration of media file in seconds using MoviePy.

    Falls back to a default duration if the file cannot be opened or is not
    a supported audio/video type.
    """
    if not filepath or not os.path.exists(filepath):
        return 5.0

    ext = os.path.splitext(filepath)[1].lower()

    # Images don't have a duration – keep a small default like before.
    if ext in IMAGE_EXTS:
        return 5.0

    try:
        # Audio files
        if ext in AUDIO_EXTS:
            with AudioFileClip(filepath) as clip:
                return float(clip.duration)

        # Everything else we treat as video
        with VideoFileClip(filepath) as clip:
            return float(clip.duration)

    except Exception:
        # Fallback to default duration if MoviePy fails
        return 5.0


class _AudioPlayer(QObject):
    """Multi-clip audio player using Qt's multimedia system.

    Key design choices
    ------------------
    * Players are only created / destroyed when the set of active or
      upcoming clips changes (tracked via ``_prev_active_ids`` /
      ``_prev_upcoming_ids``), avoiding per-frame churn.
    * Media is seeked *before* playback starts by waiting for the
      ``LoadedMedia`` status, eliminating the brief burst from position 0
      that caused the looping-sound artefact. The position is computed
      from the live playhead at the moment playback actually starts, so
      media load time never desyncs the clip.
    * Players for clips starting within ``LOOKAHEAD_S`` seconds are
      pre-loaded (paused) so audio onset is not delayed by media loading.
    * Each frame, playing clips are checked against the master clock and
      re-positioned if they drift beyond ``DRIFT_TOLERANCE_S``.
    * Clip and track volumes are applied to each ``QAudioOutput``.
    """

    LOOKAHEAD_S = 1.0
    DRIFT_TOLERANCE_S = 0.15
    DRIFT_SUSTAIN_FRAMES = 10      # consecutive frames beyond tolerance
    DRIFT_BASELINE_SAMPLES = 10    # frames used to measure reporting offset
    DRIFT_STARTUP_GRACE_S = 0.3    # ignore position() right after play()
    DRIFT_CORRECTION_COOLDOWN_S = 1.0
    # Offsets up to this are plausible position() reporting error and are
    # absorbed as a baseline; anything larger is real start latency.
    MAX_REPORTING_OFFSET_S = 0.05
    MAX_START_LATENCY_S = 0.5      # ceiling on the learned compensation

    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.timeline = studio.timeline
        self._muted = False
        self.is_playing = False
        self.clip_players = {}  # clip_id -> (player, audio_output, clip)
        self._prev_active_ids = set()
        self._prev_upcoming_ids = set()
        # Seconds of audio-device start latency, learned per start kind
        # and applied to every start thereafter. A cold start (load, seek,
        # play) loses ~100ms to the device spinning up; a prewarmed player
        # that is already loaded and parked loses only ~20ms, so the two
        # cannot share one figure.
        self._start_latency = {'cold': 0.0, 'warm': 0.0}

    def set_muted(self, muted: bool):
        self._muted = bool(muted)
        for _, audio_output, _ in self.clip_players.values():
            audio_output.setMuted(self._muted)

    def play(self, timeline_time: float):
        """Start playback."""
        self.is_playing = True
        self._prev_active_ids = set()  # Force full sync
        self._prev_upcoming_ids = set()
        self.sync(timeline_time)

    def seek(self, timeline_time: float):
        """Seek all active players to a new timeline position."""
        for clip_id, (player, audio_output, clip) in list(
            self.clip_players.items()
        ):
            if not player._ap_loaded:
                # Still loading: it will position itself from the playhead
                # once LoadedMedia fires.
                continue
            clip_start = float(clip.start_time)
            in_point = float(clip.in_point)
            # No compensation here: repositioning an already-running
            # player is what loop playback does, and that is accurate.
            media_pos_s = (timeline_time - clip_start) + in_point
            player.pause()
            player.setPosition(max(0, int(media_pos_s * 1000)))
            player._ap_play_started = time.monotonic()
            player._ap_drift_count = 0
            if self.is_playing and not player._ap_prewarm:
                player.play()
        # Force re-sync on next frame for clip set changes
        self._prev_active_ids = set()
        self._prev_upcoming_ids = set()
        self.sync(timeline_time)

    def sync(self, timeline_time: float):
        """Sync audio players with active clips at current timeline time.

        Only creates / destroys players when the active or upcoming clip
        set changes; drift against the master clock is checked every call.
        """
        if not self.is_playing:
            return

        active_clips = self.timeline.clips_at_time(timeline_time)
        active_ids = {c.member_id for c in active_clips}
        upcoming_clips = self.timeline.clips_at_time(
            timeline_time + self.LOOKAHEAD_S)
        upcoming_ids = {c.member_id for c in upcoming_clips} - active_ids

        if (active_ids != self._prev_active_ids
                or upcoming_ids != self._prev_upcoming_ids):
            self._prev_active_ids = active_ids.copy()
            self._prev_upcoming_ids = upcoming_ids.copy()

            # Stop players for clips that are no longer active or upcoming
            retain_ids = active_ids | upcoming_ids
            for clip_id in list(self.clip_players.keys()):
                if clip_id not in retain_ids:
                    self._destroy_player(clip_id)

            # Start players for newly active clips
            for clip in active_clips:
                clip_id = clip.member_id
                if clip_id in self.clip_players:
                    player = self.clip_players[clip_id][0]
                    if player._ap_prewarm:
                        # Activate a pre-loaded player
                        player._ap_prewarm = False
                        if player._ap_loaded:
                            self._start_loaded_player(player, clip, warm=True)
                    continue
                self._create_player(clip)

            # Pre-load players for upcoming clips (paused at their in point)
            for clip in upcoming_clips:
                clip_id = clip.member_id
                if clip_id in self.clip_players or clip_id in active_ids:
                    continue
                self._create_player(clip, prewarm=True)

        self._correct_drift(timeline_time)

    # ------------------------------------------------------------------
    def _create_player(self, clip, prewarm: bool = False):
        """Create a player for a clip.

        The player is not started here: playback begins (positioned from
        the live playhead) once the media reaches ``LoadedMedia``, or when
        a pre-warmed player is activated by ``sync``.
        """
        clip_id = clip.member_id

        filepath = clip.filepath
        if not filepath or not os.path.exists(filepath):
            return
        if clip.member_type in ('image', '3d_camera'):
            return

        player = QMediaPlayer(self)
        audio_output = QAudioOutput(self)

        player._ap_loaded = False
        player._ap_prewarm = prewarm
        player._ap_last_correction = 0.0
        player._ap_play_started = 0.0
        player._ap_drift_samples = []
        player._ap_drift_baseline = None
        player._ap_drift_count = 0
        player._ap_start_kind = 'cold'

        audio_output.setVolume(clip.effective_volume() / 100.0)
        audio_output.setMuted(self._muted)

        player.setAudioOutput(audio_output)
        player.errorOccurred.connect(
            lambda err, cid=clip_id: self._on_error(cid, err)
        )
        player.mediaStatusChanged.connect(
            lambda status, cid=clip_id, p=player:
                self._on_media_status(status, cid, p)
        )

        self.clip_players[clip_id] = (player, audio_output, clip)
        player.setSource(QUrl.fromLocalFile(filepath))

    def _on_media_status(self, status, clip_id, player):
        """Seek and start playback once media is loaded (seeking before
        ``LoadedMedia`` is silently ignored by QMediaPlayer)."""
        entry = self.clip_players.get(clip_id)
        if not entry or entry[0] is not player:
            return  # Stale callback from a destroyed player
        if status != QMediaPlayer.LoadedMedia or player._ap_loaded:
            return
        player._ap_loaded = True
        clip = entry[2]
        if player._ap_prewarm:
            # Park at the clip's in point, ready for activation
            player.setPosition(max(0, int(float(clip.in_point) * 1000)))
        else:
            self._start_loaded_player(player, clip)

    def _start_loaded_player(self, player, clip, warm=False):
        """Position a loaded player from the live playhead and play."""
        player._ap_start_kind = 'warm' if warm else 'cold'
        timeline_time = self.timeline.get_playhead_time()
        media_pos_s = ((timeline_time - float(clip.start_time))
                       + float(clip.in_point)
                       + self._start_latency[player._ap_start_kind])
        player.setPosition(max(0, int(media_pos_s * 1000)))
        player._ap_play_started = time.monotonic()
        player._ap_drift_count = 0
        if self.is_playing:
            player.play()

    def _correct_drift(self, timeline_time: float):
        """Re-position players that drift from the master clock.

        ``position()`` reports with jitter and a systematic latency offset,
        so a per-player baseline offset is measured first, and corrections
        only fire on drift sustained for several consecutive frames.
        This is a safety net: with correct start positioning it should
        rarely, if ever, trigger.
        """
        now = time.monotonic()
        for clip_id, (player, audio_output, clip) in self.clip_players.items():
            if player._ap_prewarm or not player._ap_loaded:
                continue
            if player.playbackState() != QMediaPlayer.PlayingState:
                continue
            if now - player._ap_play_started < self.DRIFT_STARTUP_GRACE_S:
                continue

            expected_s = ((timeline_time - float(clip.start_time))
                          + float(clip.in_point))
            drift = player.position() / 1000.0 - expected_s

            # Measure the player's systematic reporting offset first
            if player._ap_drift_baseline is None:
                samples = player._ap_drift_samples
                samples.append(drift)
                if len(samples) < self.DRIFT_BASELINE_SAMPLES:
                    continue
                samples.sort()
                measured = samples[len(samples) // 2]
                samples.clear()

                if abs(measured) <= self.MAX_REPORTING_OFFSET_S:
                    # Small enough to be position() reporting error.
                    player._ap_drift_baseline = measured
                    continue

                # Too large to be reporting error: the audio device took
                # this long to start, so the clip is genuinely playing
                # late. Absorbing it as a baseline would make the lag
                # permanent and invisible to the checks below. Learn it
                # so later starts are pre-positioned, and re-anchor this
                # player now instead of leaving it behind all clip.
                kind = getattr(player, '_ap_start_kind', 'cold')
                self._start_latency[kind] = min(
                    max(self._start_latency[kind] - measured, 0.0),
                    self.MAX_START_LATENCY_S,
                )
                player.setPosition(max(0, int(expected_s * 1000)))
                player._ap_play_started = now
                player._ap_last_correction = now
                player._ap_drift_baseline = 0.0
                continue

            if abs(drift - player._ap_drift_baseline) > self.DRIFT_TOLERANCE_S:
                player._ap_drift_count += 1
            else:
                player._ap_drift_count = 0
                continue

            if (player._ap_drift_count >= self.DRIFT_SUSTAIN_FRAMES
                    and now - player._ap_last_correction
                    > self.DRIFT_CORRECTION_COOLDOWN_S):
                player.setPosition(max(0, int(expected_s * 1000)))
                player._ap_last_correction = now
                player._ap_drift_count = 0

    def _destroy_player(self, clip_id: str):
        """Stop and clean up a single clip player."""
        if clip_id not in self.clip_players:
            return
        player, audio_output, _ = self.clip_players.pop(clip_id)
        player.stop()
        player.setSource(QUrl())
        player.deleteLater()
        audio_output.deleteLater()

    def stop(self):
        """Stop all audio playback."""
        self.is_playing = False
        self._prev_active_ids = set()
        self._prev_upcoming_ids = set()
        for clip_id in list(self.clip_players.keys()):
            self._destroy_player(clip_id)

    def _on_error(self, clip_id: str, error):
        """Handle media player errors."""
        if error != QMediaPlayer.NoError:
            entry = self.clip_players.get(clip_id)
            if entry:
                print(
                    f"Audio error on clip {clip_id}: "
                    f"{entry[0].errorString()}"
                )