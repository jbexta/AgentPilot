import asyncio
import json
import os
from pathlib import Path

import aiohttp
import fal_client
import numpy as np
import qasync
import shiboken6
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QGraphicsScene, QGraphicsView, QLabel, QLineEdit,
    QPushButton, QSlider, QToolTip,
)

from gui import system
from gui.fields.color_picker import ColorPickerWidget
from gui.gui_utils.icon_button import IconButton
from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout
from plugins.studio.operations.base import BaseOperation
from utils.helpers import block_signals
from utils.media import get_ffmpeg_exe

MODEL = 'fal-ai/sam-3/video-rle'
FPS = 5
MAX_WIDTH = 960
PREVIEW_FRAMES = 16
POINT_RADIUS = 5
OBJECT_COLORS = ('#3cdc50', '#3c8cf0', '#f0c83c', '#dc3cdc', '#3cdcdc', '#f0783c', '#a0a0a0', '#ffffff', '#783cf0')
MASK_RGBA = (60, 220, 80, 90)
OUTLINE_RGBA = (0, 0, 0, 255)


def decode_rle(rle, height, width):
    """Decode fal's RLE, "start length" pairs, 1-indexed and row-major, to a bool mask."""
    runs = np.array(rle.split(), np.int64).reshape(-1, 2)
    edges = np.zeros(height * width + 1, np.int8)
    edges[runs[:, 0] - 1] = 1
    edges[runs[:, 0] - 1 + runs[:, 1]] -= 1
    return np.cumsum(edges[:-1], dtype=np.int8).astype(bool).reshape(height, width)


def mask_pixmap(mask, rgba):
    pixels = np.zeros((*mask.shape, 4), np.uint8)
    pixels[mask] = rgba
    return QPixmap.fromImage(QImage(pixels.data, mask.shape[1], mask.shape[0], 4 * mask.shape[1], QImage.Format_RGBA8888))


class Rotoscope(BaseOperation):
    """Track a mask through a video with SAM 3, from a text prompt and/or clicked points."""

    display_name = 'Rotoscope'
    description = 'Track a mask through the video with SAM 3'
    icon_path = ':/resources/icon-wand.png'

    def run(self):
        for clip in self.clips_to_modify:
            if clip.filepath and os.path.exists(clip.filepath):
                self.RotoscopeDialog(self.studio, clip.filepath).show()
                return

    class RotoscopeDialog(QDialog):
        """Frames of the video at FPS, with include (left click) and exclude
        (right click) points and the tracked mask drawn over them. Everything
        is kept in <video>.roto/: frames/, proxy.mp4 (what is sent to SAM),
        prompts.json and masks.npz (object_<id>: bit-packed, one mask per frame)."""

        def __init__(self, parent, filepath):
            super().__init__(parent)
            self.setWindowFlags(
                Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint
                | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint
            )
            self.setAttribute(Qt.WA_DeleteOnClose)
            self.setWindowTitle(f'Rotoscope - {os.path.basename(filepath)}')
            self.resize(1100, 750)

            self.filepath = filepath
            self.dir = Path(f'{os.path.splitext(filepath)[0]}.roto')
            self.frames = []
            self.points = []
            self.objects = [{'id': 1, 'color': OBJECT_COLORS[0]}]
            self.copied_points = []
            self.masks = {}
            self.mask_width = 0
            self.hovered = None
            self.index = 0

            self.object_combo = QComboBox(self)
            self.object_combo.setEditable(True)
            self.object_combo.setMinimumWidth(150)
            self.object_combo.setInsertPolicy(QComboBox.NoInsert)
            self.object_combo.setToolTip('Object the clicks go to (keys 1-9), type to rename it. Each object is tracked separately, then their masks are combined')
            self.object_combo.currentIndexChanged.connect(self.select_object)
            self.object_combo.lineEdit().editingFinished.connect(self.rename_object)
            add_object_btn = QPushButton('Add object', self)
            add_object_btn.clicked.connect(self.add_object)
            self.color_picker = ColorPickerWidget(self)
            self.color_picker.setToolTip('Colour of the points of this object')

            self.prompt_edit = QLineEdit(self)
            self.prompt_edit.setPlaceholderText("This object's text prompt, e.g. blue floor")
            self.prompt_edit.editingFinished.connect(self.set_object_prompt)
            self.threshold_spin = QDoubleSpinBox(self)
            self.threshold_spin.setRange(0.01, 1)
            self.threshold_spin.setSingleStep(0.05)
            self.threshold_spin.setValue(0.5)
            self.threshold_spin.setPrefix('Threshold ')
            self.threshold_spin.setToolTip('Detection threshold, lower keeps less confident masks (try 0.2-0.3 if the text prompt misses things)')
            self.threshold_spin.editingFinished.connect(self.save_prompts)
            self.preview_btn = QPushButton('Preview', self)
            self.preview_btn.setToolTip(f'Track only the {PREVIEW_FRAMES} frames from this one, replacing their masks')
            self.preview_btn.clicked.connect(lambda: self.track(self.index, PREVIEW_FRAMES))
            self.track_btn = QPushButton('Track', self)
            self.track_btn.setToolTip('Send the video and prompts to SAM 3 and track the mask through it')
            self.track_btn.clicked.connect(lambda: self.track(0, len(self.frames)))
            clear_btn = QPushButton('Clear frame', self)
            clear_btn.setToolTip('Remove the points of this frame')
            clear_btn.clicked.connect(self.clear_frame)
            copy_btn = QPushButton('Copy points', self)
            copy_btn.setToolTip('Copy the points of this frame')
            copy_btn.clicked.connect(self.copy_points)
            paste_btn = QPushButton('Paste points', self)
            paste_btn.setToolTip('Add the copied points to this frame')
            paste_btn.clicked.connect(self.paste_points)
            self.mask_check = QCheckBox('Mask', self)
            self.mask_check.setChecked(True)
            self.mask_check.toggled.connect(lambda: self.show_frame(self.index))

            prev_btn = IconButton(
                parent=self,
                icon_path=':/resources/icon-arrow-left.png',
                target=lambda: self.show_frame(self.index - 1),
                tooltip='Previous frame',
            )
            next_btn = IconButton(
                parent=self,
                icon_path=':/resources/icon-arrow-right.png',
                target=lambda: self.show_frame(self.index + 1),
                tooltip='Next frame',
            )
            self.slider = QSlider(Qt.Horizontal, self)
            self.slider.valueChanged.connect(self.show_frame)
            self.status = QLabel(self)

            self.scene = QGraphicsScene(self)
            self.frame_item = self.scene.addPixmap(QPixmap())
            self.mask_item = self.scene.addPixmap(QPixmap())
            self.outline_item = self.scene.addPixmap(QPixmap())
            self.view = self.FrameView(self.scene, self)

            top = CHBoxLayout()
            top.addWidget(add_object_btn)
            top.addWidget(self.object_combo)
            top.addWidget(self.color_picker)
            top.addWidget(self.prompt_edit, 1)
            top.addWidget(self.threshold_spin)
            top.addWidget(copy_btn)
            top.addWidget(paste_btn)
            top.addWidget(clear_btn)
            top.addWidget(self.mask_check)
            top.addWidget(self.preview_btn)
            top.addWidget(self.track_btn)
            nav = CHBoxLayout()
            nav.addWidget(prev_btn)
            nav.addWidget(next_btn)
            nav.addWidget(self.slider, 1)

            self.layout = CVBoxLayout(self)
            self.layout.addLayout(top)
            self.layout.addWidget(self.view, 1)
            self.layout.addLayout(nav)
            self.layout.addWidget(self.status)

            self.load_objects()
            self.prepare()

        @qasync.asyncSlot()
        async def prepare(self):
            """Extract the frames at FPS and encode them into the proxy video, once."""
            frames_dir = self.dir / 'frames'
            proxy = self.dir / 'proxy.mp4'
            if not proxy.exists():
                self.set_running(True)
                self.status.setText('Extracting frames...')
                frames_dir.mkdir(parents=True, exist_ok=True)
                await self.run_ffmpeg(
                    '-i', self.filepath, '-an', '-vf', f"fps={FPS},scale='min({MAX_WIDTH},iw)':-2",
                    '-q:v', '2', '-start_number', '0', str(frames_dir / '%05d.jpg'),
                )
                await self.encode(proxy, 0, -1)
                if not shiboken6.isValid(self):
                    return
                self.set_running(False)

            self.frames = sorted(frames_dir.glob('*.jpg'))
            prompts = self.dir / 'prompts.json'
            if prompts.exists():
                config = json.loads(prompts.read_text())
                self.threshold_spin.setValue(config.get('threshold', 0.5))
                self.points = config.get('points', [])
                self.objects = config.get('objects', self.objects)
                self.load_objects()
            self.load_masks()
            self.slider.setRange(0, max(len(self.frames) - 1, 0))
            self.show_frame(self.index)

        def load_objects(self, index=0):
            with block_signals(self.object_combo):
                self.object_combo.clear()
                self.object_combo.addItems([o.get('name', f"Object {o['id']}") for o in self.objects])
            self.object_combo.setCurrentIndex(index)
            self.select_object(index)

        def select_object(self, index):
            self.object = self.objects[index]
            with block_signals(self.color_picker):
                self.color_picker.set_value(self.object['color'])
            self.prompt_edit.setText(self.object.get('prompt', ''))

        def set_object_prompt(self):
            if self.object.get('prompt', '') != self.prompt_edit.text().strip():
                self.object['prompt'] = self.prompt_edit.text().strip()
                self.save_prompts()

        def rename_object(self):
            name = self.object_combo.currentText().strip()
            if name and name != self.object_combo.itemText(self.object_combo.currentIndex()):
                self.object['name'] = name
                self.object_combo.setItemText(self.object_combo.currentIndex(), name)
                self.save_prompts()

        def add_object(self):
            n = len(self.objects)
            self.objects.append({'id': self.objects[-1]['id'] + 1, 'color': OBJECT_COLORS[n % len(OBJECT_COLORS)]})
            self.load_objects(n)
            self.save_prompts()

        def update_config(self):
            """Called by the colour picker when its colour is set."""
            if self.object['color'] != self.color_picker.get_value():
                self.object['color'] = self.color_picker.get_value()
                self.save_prompts()
                self.show_frame(self.index)

        def set_running(self, running):
            self.preview_btn.setEnabled(not running)
            self.track_btn.setEnabled(not running)

        async def encode(self, video, start, count):
            """Encode `count` frames (-1 for all) from `start` into `video`."""
            await self.run_ffmpeg(
                '-framerate', str(FPS), '-start_number', str(start), '-i', str(self.dir / 'frames' / '%05d.jpg'),
                '-frames:v', str(count), '-c:v', 'libx264', '-crf', '16', '-pix_fmt', 'yuv420p', str(video),
            )

        @staticmethod
        async def run_ffmpeg(*args):
            proc = await asyncio.create_subprocess_exec(
                get_ffmpeg_exe(), '-y', '-loglevel', 'error', *args, stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await proc.communicate()
            if proc.returncode:
                raise RuntimeError(stderr.decode()[-2000:])

        def load_masks(self):
            path = self.dir / 'masks.npz'
            if path.exists():
                with np.load(path) as data:
                    self.mask_width = int(data['width'])
                    self.masks = {int(k[7:]): data[k] for k in data.files if k.startswith('object_')}
                    if 'masks' in data.files:
                        self.masks = {1: data['masks']}

        def unpack(self, packed):
            return np.unpackbits(packed, axis=-1, count=self.mask_width).astype(bool)

        def save_prompts(self):
            (self.dir / 'prompts.json').write_text(json.dumps({
                'model': MODEL,
                'fps': FPS,
                'threshold': self.threshold_spin.value(),
                'objects': self.objects,
                'points': self.points,
            }, indent=1))

        def show_frame(self, index):
            if not self.frames:
                return
            self.index = max(0, min(index, len(self.frames) - 1))
            if self.slider.value() != self.index:
                self.slider.setValue(self.index)
                return

            pixmap = QPixmap(str(self.frames[self.index]))
            self.frame_item.setPixmap(pixmap)
            self.scene.setSceneRect(pixmap.rect())

            has_mask = bool(self.masks)
            if has_mask and self.mask_check.isChecked():
                packed = np.bitwise_or.reduce([m[self.index] for m in self.masks.values()])
                self.mask_item.setPixmap(mask_pixmap(self.unpack(packed), MASK_RGBA))
            else:
                self.mask_item.setPixmap(QPixmap())
            self.hovered = None
            self.outline_item.setPixmap(QPixmap())

            for item in self.scene.items():
                if item not in (self.frame_item, self.mask_item, self.outline_item):
                    self.scene.removeItem(item)
            r = POINT_RADIUS
            colors = {o['id']: QColor(o['color']) for o in self.objects}
            for point in self.points:
                if point['frame_index'] == self.index:
                    pen = QPen(Qt.white if point['label'] else Qt.red, 2)
                    pen.setCosmetic(True)
                    add = self.scene.addEllipse if point['label'] else self.scene.addRect
                    add(point['x'] - r, point['y'] - r, 2 * r, 2 * r, pen, QBrush(colors.get(point['object_id'], Qt.gray)))
            self.view.fitInView(self.scene.sceneRect(), Qt.KeepAspectRatio)

            prompted = len({p['frame_index'] for p in self.points})
            self.status.setText(
                f'Frame {self.index + 1}/{len(self.frames)}  t={self.index / FPS:.1f}s  '
                f'{len(self.points)} points on {prompted} frames  '
                + ('masked' if has_mask else 'no mask')
                + '  |  Left click: include (circle), right click: exclude (square), click a point to remove it'
            )

        def hover(self, pos, global_pos):
            """Outline the object whose mask is under the mouse and name it."""
            x, y = int(pos.x()), int(pos.y())
            hit = None
            if self.mask_check.isChecked() and 0 <= x < self.mask_width:
                hit = next((
                    object_id for object_id, masks in self.masks.items()
                    if 0 <= y < masks.shape[1] and masks[self.index, y, x >> 3] >> (7 - (x & 7)) & 1
                ), None)
            if hit == self.hovered:
                return
            self.hovered = hit
            if hit is None:
                self.outline_item.setPixmap(QPixmap())
                QToolTip.hideText()
                return
            mask = self.unpack(self.masks[hit][self.index])
            inner = mask.copy()
            inner[1:] &= mask[:-1]
            inner[:-1] &= mask[1:]
            inner[:, 1:] &= mask[:, :-1]
            inner[:, :-1] &= mask[:, 1:]
            self.outline_item.setPixmap(mask_pixmap(mask & ~inner, OUTLINE_RGBA))
            obj = next((o for o in self.objects if o['id'] == hit), {})
            QToolTip.showText(global_pos, obj.get('name', f'Object {hit}'), self.view)

        def click(self, pos, label):
            if not self.frames:
                return
            near = [
                p for p in self.points
                if p['frame_index'] == self.index
                and (p['x'] - pos.x()) ** 2 + (p['y'] - pos.y()) ** 2 <= (2 * POINT_RADIUS) ** 2
            ]
            if near:
                self.points.remove(near[0])
            else:
                self.points.append({
                    'x': round(pos.x()), 'y': round(pos.y()), 'label': label,
                    'frame_index': self.index, 'object_id': self.object['id'],
                })
            self.save_prompts()
            self.show_frame(self.index)

        def clear_frame(self):
            self.points = [p for p in self.points if p['frame_index'] != self.index]
            self.save_prompts()
            self.show_frame(self.index)

        def copy_points(self):
            self.copied_points = [p for p in self.points if p['frame_index'] == self.index]

        def paste_points(self):
            pasted = [{**p, 'frame_index': self.index} for p in self.copied_points]
            self.points += [p for p in pasted if p not in self.points]
            self.save_prompts()
            self.show_frame(self.index)

        @qasync.asyncSlot()
        async def track(self, start, count):
            """Track the frames [start, start + count), replacing their masks."""
            count = min(count, len(self.frames) - start)
            points = [
                {**p, 'frame_index': p['frame_index'] - start} for p in self.points
                if start <= p['frame_index'] < start + count
            ]
            self.set_object_prompt()
            requests = {
                o['id']: {'prompt': o.get('prompt', ''), 'point_prompts': [p for p in points if p['object_id'] == o['id']]}
                for o in self.objects
            }
            requests = {k: r for k, r in requests.items() if r['prompt'] or r['point_prompts']}
            if not requests:
                self.status.setText('Add a text prompt or click some points first')
                return
            self.save_prompts()
            self.set_running(True)
            try:
                video = self.dir / 'proxy.mp4'
                if count < len(self.frames):
                    video = self.dir / 'preview.mp4'
                    await self.encode(video, start, count)
                os.environ['FAL_KEY'] = system.manager.providers['fal']._get_api_key() or ''
                self.status.setText('Uploading...')
                url = await fal_client.upload_file_async(str(video))
                threshold = self.threshold_spin.value()
                done = []

                def progress():
                    if shiboken6.isValid(self):
                        self.status.setText(
                            f'Tracking frames {start + 1}-{start + count}: {len(done)}/{len(requests)} objects done...'
                        )

                async def segment(request):
                    result = await fal_client.subscribe_async(MODEL, arguments={
                        'video_url': url, 'apply_mask': False, 'detection_threshold': threshold, **request,
                    })
                    rle = result['rle']
                    if isinstance(rle, dict):
                        async with aiohttp.ClientSession() as session:
                            async with session.get(rle['url']) as response:
                                rle = json.loads(await response.text())
                    done.append(1)
                    progress()
                    return rle

                progress()
                rles = await asyncio.gather(*map(segment, requests.values()))
                self.status.setText('Decoding masks...')
                await asyncio.to_thread(self.save_masks, dict(zip(requests, rles)), start, count)
            except Exception as e:
                if shiboken6.isValid(self):
                    self.status.setText(f'Track failed: {e}')
                raise
            finally:
                if shiboken6.isValid(self):
                    self.set_running(False)
            if shiboken6.isValid(self):
                self.show_frame(self.index)

        def save_masks(self, rles, start, count):
            """Replace the masks of frames [start, start + count) with each object's new ones."""
            height, width = QImage(str(self.frames[0])).size().toTuple()[::-1]
            try:
                if any(len(rle) != count for rle in rles.values()):
                    raise ValueError(f'Got {[len(rle) for rle in rles.values()]} masks for {count} frames')
                windows = {
                    object_id: np.stack([np.packbits(decode_rle(r, height, width), axis=-1) for r in rle])
                    for object_id, rle in rles.items()
                }
            except Exception as e:
                (self.dir / 'response.json').write_text(json.dumps(rles))
                raise ValueError(f'{e}, response saved to {self.dir}/response.json') from e
            if count == len(self.frames):
                masks = windows
            else:
                masks = dict(self.masks)
                for object_masks in masks.values():
                    object_masks[start:start + count] = 0
                for object_id, window in windows.items():
                    if object_id not in masks:
                        masks[object_id] = np.zeros((len(self.frames), *window.shape[1:]), np.uint8)
                    masks[object_id][start:start + count] = window
            np.savez_compressed(
                self.dir / 'masks.npz', width=width, fps=FPS,
                **{f'object_{object_id}': object_masks for object_id, object_masks in masks.items()},
            )
            self.masks, self.mask_width = masks, width

        class FrameView(QGraphicsView):
            def __init__(self, scene, dialog):
                super().__init__(scene, dialog)
                self.dialog = dialog
                self.setRenderHint(QPainter.SmoothPixmapTransform)
                self.setFocusPolicy(Qt.StrongFocus)
                self.viewport().setMouseTracking(True)

            def resizeEvent(self, event):
                super().resizeEvent(event)
                self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)

            def mousePressEvent(self, event):
                label = {Qt.LeftButton: 1, Qt.RightButton: 0}.get(event.button())
                if label is not None:
                    self.dialog.click(self.mapToScene(event.position().toPoint()), label)

            def mouseMoveEvent(self, event):
                super().mouseMoveEvent(event)
                self.dialog.hover(self.mapToScene(event.position().toPoint()), event.globalPosition().toPoint())

            def leaveEvent(self, event):
                super().leaveEvent(event)
                self.dialog.hover(QPointF(-1, -1), None)

            def keyPressEvent(self, event):
                if event.key() == Qt.Key_Left:
                    self.dialog.show_frame(self.dialog.index - 1)
                elif event.key() == Qt.Key_Right:
                    self.dialog.show_frame(self.dialog.index + 1)
                elif Qt.Key_1 <= event.key() < Qt.Key_1 + self.dialog.object_combo.count():
                    self.dialog.object_combo.setCurrentIndex(event.key() - Qt.Key_1)
                elif event.key() == Qt.Key_M:
                    self.dialog.mask_check.toggle()
                else:
                    super().keyPressEvent(event)
