import json
import math
import os
from time import monotonic

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QIODevice, QSaveFile, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QPainterPath, QPen, QTransform, QPolygonF, QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QScrollArea,
    QSlider, QSpinBox, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from gui.widgets.config_widget import ConfigWidget
from plugins.studio.utils.scene3d import CAMERA, DISK, KINDS, SOLIDS, Scene, new_scene, node, read_scene, rotation, show_page
from utils.helpers import set_module_type

ANGLES = np.arange(96) * (math.tau / 96)
CIRCLE = np.column_stack((np.cos(ANGLES), np.sin(ANGLES)))
FILTER = '3D Studio (*.ap3d)'


class Viewport(QLabel):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(220, 140)
        self.setSizePolicy(self.sizePolicy().Policy.Ignored, self.sizePolicy().Policy.Ignored)
        self.setToolTip('Drag a handle to transform · Click to select · Drag elsewhere to orbit · Scroll to zoom')
        self.picks, self.render_key = [], None
        self.handles = []
        self.drag = self.last = None
        self.setMouseTracking(True)

    def resizeEvent(self, event):
        self.studio.draw()

    def overlay(self, pix, camera, frame):
        """Draw editor-only handles. Store the same segments for picking."""
        self.handles.clear()
        s = self.studio
        mode = s.mode.currentText()
        obj = s.obj
        i = obj['id']
        if (mode == 'Hide' or s.timer.isActive() or camera == i
                or (mode == 'Scale' and i not in s.scene.bodies)
                or (mode == 'Move' and obj['physics'] and frame)):
            return
        eye, view, focal = s.scene.camera_view(camera, frame, pix.height())
        world, basis = s.scene.transform(i, frame)
        center = s.scene.positions[frame][i] if obj['physics'] else world[:3]
        x, y, z = (center - eye) @ view
        if z >= -.01:
            return
        scale = -focal / z
        origin = np.array([pix.width()/2 + x*scale, pix.height()/2 - y*scale])
        # Screen displacement per unit, including perspective away from the optical axis.
        projection = np.array([[1, 0, -x/z], [0, -1, y/z]]) @ view.T
        parent, factor = np.eye(3), 1
        if obj['parent']:
            group, parent = s.scene.transform(obj['parent'], frame)
            factor = group[6]
        radius = min(78, pix.height() * .27)
        if mode == 'Rotate':
            # Pitch, yaw and roll are applied in Y-X-Z order.
            yaw = s.scene.pose(i, frame)
            yaw[3] = yaw[5] = 0
            # Each pair spans the plane perpendicular to its Euler axis.
            planes = ((parent @ rotation(yaw))[:, [1, 2]], parent[:, [2, 0]], basis[:, :2])
        else:
            axes = projection @ (parent if mode == 'Move' else basis)

        with QPainter(pix) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            for n, color in enumerate(('#ff6268', '#5ce38c', '#55abff')):
                ink = QColor('#ffdb66' if self.drag and self.drag[0] == n else color)
                painter.setPen(QPen(ink, 3))
                if mode == 'Rotate':
                    # Separate radii keep parallel Euler axes independently selectable.
                    plane = projection @ planes[n]
                    matrix = radius * (1 - .14*n) * plane.T
                    points = origin + CIRCLE @ matrix
                    painter.setBrush(Qt.NoBrush)
                    painter.drawPath(QTransform(*matrix.ravel(), *origin).map(DISK))
                    self.handles.append((n, points, plane, None))
                    tip = points[np.argmax(points @ ((1, -1), (1, 0), (-1, -1))[n])]
                else:
                    direction = axes[:, n]
                    length = np.linalg.norm(direction)
                    if length < .04:
                        continue
                    unit = direction / length
                    reach = radius * max(.55, min(1, length))
                    tip = origin + unit * reach
                    start = origin + unit * 7
                    painter.drawLine(QPointF(*start), QPointF(*tip))
                    painter.setBrush(ink)
                    if mode == 'Move':
                        side = np.array([-unit[1], unit[0]]) * 5
                        base = tip - unit * 12
                        painter.drawPolygon(QPolygonF([QPointF(*p) for p in (tip, base+side, base-side)]))
                        rate = unit / (length * scale * factor)
                    else:
                        painter.drawRect(QRectF(*(tip-5), 10, 10))
                        rate = unit * world[8+n] / reach
                    self.handles.append((n, np.linspace(start, tip, 24), None, rate))
                painter.drawText(QPointF(*(tip + [6, -5])), 'XYZ'[n])

    def point(self, event):
        pix = self.pixmap()
        return np.array([event.position().x() - (self.width()-pix.width())/2,
                         event.position().y() - (self.height()-pix.height())/2])

    def handle(self, point):
        # Sample spacing is smaller than the grab radius at normal viewport sizes.
        best, distance = None, 9**2
        for n, points, plane, rate in self.handles:
            distances = np.sum((points-point)**2, axis=1)
            j = distances.argmin()
            if distances[j] < distance:
                best, distance = (n, points, plane, rate, j), distances[j]
        return best

    def mousePressEvent(self, event):
        if self.pixmap().isNull():
            return
        self.last = self.point(event)
        if event.button() != Qt.LeftButton:
            return
        handle = self.handle(self.last)
        if handle:
            n, points, plane, rate, j = handle
            s = self.studio
            index = {'Move': 0, 'Rotate': 3, 'Scale': 8}[s.mode.currentText()] + n
            value = s.scene.pose(s.obj['id'], s.slider.value())[index]
            origin = None
            if plane is not None and abs(np.linalg.det(plane)) > .12:
                origin, rate = points.mean(axis=0), np.linalg.inv(plane)
            elif plane is not None:  # Drag along the tangent of an edge-on ring.
                tangent = points[(j+1) % len(points)] - points[j-1]
                rate = (720/len(points)) * tangent / max(4, tangent @ tangent)
            self.drag = n, index, value, rate, origin
            s.draw()
            return
        p = QPointF(*self.last)
        for i, shape in reversed(self.picks):
            hit = shape.contains(p) if isinstance(shape, QPainterPath) else shape.containsPoint(p, Qt.OddEvenFill)
            if hit:
                self.studio.tree.setCurrentItem(self.studio.rows[i])
                break

    def mouseMoveEvent(self, event):
        if self.last is None:
            self.setCursor(Qt.OpenHandCursor if self.handle(self.point(event)) else Qt.ArrowCursor)
            return
        previous, self.last = self.last, self.point(event)
        delta = self.last - previous
        s = self.studio
        if self.drag:
            n, index, value, rate, origin = self.drag
            if origin is None:
                value += rate @ delta
            else:
                a, b = rate @ (previous-origin), rate @ (self.last-origin)
                value += math.degrees(math.atan2(a[0]*b[1]-a[1]*b[0], a @ b))
            self.drag = n, index, value, rate, origin
            s.fields[index].setValue(float(value))
            return
        s.orbit[0] -= delta[0] * .5
        s.orbit[1] = min(89, max(-89, s.orbit[1] - delta[1] * .5))
        s.draw(free=True)

    def mouseReleaseEvent(self, event):
        self.last = None
        if self.drag:
            self.drag = None
            self.studio.seek()

    def wheelEvent(self, event):
        s = self.studio
        if self.drag:
            return
        s.orbit[2] = max(.1, min(500, s.orbit[2] * .9 ** (event.angleDelta().y()/120)))
        s.draw(free=True)


class Track(QWidget):
    def __init__(self, studio, obj):
        super().__init__()
        self.studio, self.obj = studio, obj
        self.setMinimumHeight(24)

    def mousePressEvent(self, event):
        self.studio.tree.setCurrentItem(self.studio.rows[self.obj['id']])
        self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event):
        slider = self.studio.slider
        slider.setValue(round(event.position().x() * slider.maximum() / max(1, self.width()-1)))

    def paintEvent(self, event):
        scale = (self.width()-1) / max(1, self.studio.slider.maximum())
        with QPainter(self) as p:
            p.setPen(QColor('#71839b'))
            p.drawLine(0, 12, self.width(), 12)
            p.setBrush(QColor('#5bbce8'))
            for key in self.obj['keys']:
                p.drawEllipse(round(int(key)*scale)-4, 8, 8, 8)
            x = round(self.studio.slider.value()*scale)
            p.setPen(QColor('#ffb659'))
            p.drawLine(x, 0, x, self.height())


@set_module_type('Studios')
class ThreeDStudio(ConfigWidget):
    associated_extensions = ['.ap3d']
    modified = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout = QVBoxLayout(self)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.dirty = False
        self.current_file_path = None
        self.orbit = [30, -20, 7]
        self.title = QLabel()
        self.title.setMaximumWidth(200)
        self.title.setTextFormat(Qt.PlainText)
        self.camera = QComboBox()
        self.camera.setMaximumWidth(180)
        self.camera.currentIndexChanged.connect(self.draw)
        self.mode = QComboBox()
        self.mode.addItems(['Move', 'Rotate', 'Scale', 'Hide'])
        self.mode.setToolTip('Move along parent axes · Rotate pitch, yaw or roll · Stretch along local axes · Hide handles')
        self.mode.currentIndexChanged.connect(self.draw)
        self.kind = QComboBox()
        self.kind.addItems(KINDS)
        self.transparent = QCheckBox('Transparent')
        self.transparent.clicked.connect(self.settings)
        self.fps, self.frames, self.frame = QSpinBox(), QSpinBox(), QSpinBox()
        for spin, limit in ((self.fps, 120), (self.frames, 36000)):
            spin.setRange(1, limit)
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(self.settings)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.valueChanged.connect(self.seek)
        self.frame.valueChanged.connect(self.slider.setValue)
        self.slider.setToolTip('Set a first key, then move the playhead and change a value to add another key.')
        self.play = QPushButton('Play')
        self.play.clicked.connect(self.toggle)
        self.bar(('New', self.new), ('Open', self.open_file), ('Save', self.save),
                 ('Save As', self.save_as), self.title, self.camera, ('Add to Video Studio', self.send))
        split = QSplitter()
        self.layout.addWidget(split, 1)
        self.viewport = Viewport(self)
        split.addWidget(self.viewport)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        panel = QWidget()
        scroll.setWidget(panel)
        split.addWidget(scroll)
        split.setStretchFactor(0, 1)
        form = QFormLayout(panel)
        self.name = QLineEdit()
        self.name.editingFinished.connect(self.rename)
        form.addRow('Name', self.name)
        self.group = QComboBox()
        self.group.activated.connect(self.regroup)
        form.addRow('Group', self.group)
        self.fields = []
        for n, label in enumerate(('X', 'Y', 'Z', 'Pitch', 'Yaw', 'Roll', 'Scale', 'FOV', 'Width X', 'Height Y', 'Depth Z')):
            field = QDoubleSpinBox()
            field.setRange(*((1, 175) if n == 7 else (.01, 10000) if n >= 6 else (-10000, 10000)))
            field.setSingleStep(1 if n in (3, 4, 5, 7) else .1)
            field.setKeyboardTracking(False)
            field.valueChanged.connect(lambda value, index=n: self.edit(index, value))
            self.fields.append(field)
            form.addRow(label, field)
        self.color = QPushButton('Material color')
        self.color.clicked.connect(self.choose_color)
        self.physics = QCheckBox('Gravity and collisions')
        self.physics.clicked.connect(self.set_physics)
        self.bake = QPushButton('Bake all physics to keys')
        self.bake.clicked.connect(self.bake_physics)
        for widget in (self.color, self.physics, self.bake):
            form.addRow(widget)
        self.bar(self.kind, ('Add', self.add), ('Delete', self.remove), ('+ Key', self.edit),
                 ('− Key', self.unkey), self.transparent, QLabel('FPS'), self.fps,
                 QLabel('Frames'), self.frames)
        self.bar(self.mode, self.play, self.frame, self.slider)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(['Scene', 'Keyframes'])
        self.tree.setColumnWidth(0, 180)
        self.tree.currentItemChanged.connect(self.inspect)
        self.tree.itemDoubleClicked.connect(self.look_through)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.camera_menu)
        self.tree.setMaximumHeight(190)
        self.layout.addWidget(self.tree)
        self.reset(new_scene(), None)

    def bar(self, *items):
        row = QHBoxLayout()
        self.layout.addLayout(row)
        for item in items:
            if isinstance(item, tuple):
                label, action = item
                item = QPushButton(label)
                item.clicked.connect(lambda checked=False, fn=action: fn())
            row.addWidget(item)

    def discard(self):
        return not self.dirty or QMessageBox.question(
            self, '3D Studio', 'Discard unsaved scene changes?') == QMessageBox.Yes

    def new(self):
        if self.discard():
            self.reset(new_scene(), None)

    def open_file(self, filepath=None, camera=None, seconds=0):
        path = filepath or QFileDialog.getOpenFileName(self, 'Open scene', '', FILTER)[0]
        if not path:
            return
        if path != self.current_file_path or not camera or not self.dirty:
            if not self.discard():
                return
            try:
                data = read_scene(path)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, 'Open scene', str(exc))
                return
            self.reset(data, path)
        self.stop()
        if camera:
            if self.camera.findData(camera) < 0:
                QMessageBox.warning(self, '3D Studio', 'The linked camera was deleted.')
                return
            self.tree.setCurrentItem(self.rows[camera])
            self.camera.setCurrentIndex(self.camera.findData(camera))
            self.slider.setValue(int(seconds * self.data['fps'] + 1e-7))

    def save_as(self):
        path = QFileDialog.getSaveFileName(self, 'Save scene', self.current_file_path or '', FILTER)[0]
        return bool(path) and self.save(path if path.lower().endswith('.ap3d') else path + '.ap3d')

    def save(self, path=None):
        path = path or self.current_file_path
        if not path:
            return self.save_as()
        file = QSaveFile(path)
        payload = json.dumps(self.data, indent=2).encode()
        if not file.open(QIODevice.WriteOnly) or file.write(payload) != len(payload) or not file.commit():
            QMessageBox.warning(self, 'Save scene', file.errorString())
            return False
        self.current_file_path = path
        self.dirty = False
        self.update_title()
        return True

    def update_title(self):
        self.title.setToolTip(self.current_file_path or '')
        self.title.setText(os.path.basename(self.current_file_path or 'Untitled') + (' *' if self.dirty else ''))

    def camera_menu(self, pos):
        row = self.tree.itemAt(pos)
        if row and self.camera.findData(row.data(0, Qt.UserRole)) > 0:
            menu = QMenu(self)
            menu.addAction('Look through camera', lambda: self.look_through(row))
            menu.addAction('Add to Video Studio', lambda: self.send(row.data(0, Qt.UserRole)))
            menu.exec(self.tree.viewport().mapToGlobal(pos))
            menu.deleteLater()

    def send(self, cam=None):
        cam = cam or self.camera.currentData()
        if not cam:
            cam = self.obj['id'] if self.obj['kind'] == 'Camera' else self.camera.itemData(1)
        if (self.current_file_path and not self.dirty) or self.save():
            show_page('videos').insert_camera(self.current_file_path, cam)

    def reset(self, data, path):
        self.stop()
        self.data, self.current_file_path = data, path
        self.scene = Scene(data)
        self.dirty = False
        self.update_title()
        for field, key in ((self.frames, 'frames'), (self.fps, 'fps')):
            with QSignalBlocker(field):
                field.setValue(data[key])
        self.transparent.setChecked(data['transparent'])
        with QSignalBlocker(self.slider):
            self.slider.setRange(0, data['frames']-1)
            self.slider.setValue(0)
        self.frame.setRange(0, data['frames']-1)
        self.frame.setValue(0)
        self.rebuild(data['objects'][0]['id'], None)

    def changed(self, rebuild=False, selected=None):
        self.stop()
        self.scene = Scene(self.data)
        self.dirty = True
        self.update_title()
        if rebuild:
            self.rebuild(selected or self.obj['id'], self.camera.currentData())
        elif self.viewport.drag:
            self.draw()
        else:
            self.inspect()
        self.modified.emit()

    def rebuild(self, selected, camera):
        with QSignalBlocker(self.tree), QSignalBlocker(self.camera):
            self.tree.clear()
            self.rows = {}
            self.camera.clear()
            self.camera.addItem('Free view', None)
            for i, o in sorted(self.scene.nodes.items(), key=lambda entry: bool(entry[1]['parent'])):
                row = QTreeWidgetItem(self.rows.get(o['parent'], self.tree), [o['name']])
                row.setData(0, Qt.UserRole, i)
                row.setToolTip(0, o['kind'])
                self.rows[i] = row
                self.tree.setItemWidget(row, 1, Track(self, o))
                if o['kind'] == 'Camera':
                    self.camera.addItem(o['name'], i)
            self.tree.expandAll()
            self.tree.setCurrentItem(self.rows[selected])
            self.camera.setCurrentIndex(max(0, self.camera.findData(camera)))
        self.inspect()

    def inspect(self):
        row = self.tree.currentItem()
        if not row:
            return
        self.viewport.drag = None
        self.obj = o = self.scene.nodes[row.data(0, Qt.UserRole)]
        self.name.setText(o['name'])
        self.group.clear()
        self.group.addItem('None', None)
        for i, group in self.scene.nodes.items():
            if group['kind'] == 'Group':
                self.group.addItem(group['name'], i)
        self.group.setCurrentIndex(max(0, self.group.findData(o['parent'])))
        self.group.setEnabled(o['kind'] != 'Group' and not o['physics'])
        self.fields[7].setEnabled(o['kind'] == 'Camera')
        self.color.setEnabled(o['id'] in self.scene.bodies)
        for field in self.fields[8:]:
            field.setEnabled(self.color.isEnabled())
        self.physics.setEnabled(self.color.isEnabled() and not o['parent'])
        self.physics.setChecked(o['physics'])
        self.bake.setEnabled(o['physics'])
        self.seek()

    def look_through(self, row):
        index = self.camera.findData(row.data(0, Qt.UserRole))
        if index > 0:
            self.camera.setCurrentIndex(index)

    def add(self):
        kind = self.kind.currentText()
        o = node(kind, f'{kind} {1 + sum(n["kind"] == kind for n in self.scene.nodes.values())}')
        if kind in SOLIDS:
            # Prefer the origin, then the nearest open spot along X.
            frame = self.slider.value()
            self.scene.simulate(frame)
            occupied = []
            for i in self.scene.bodies:
                pose, basis = self.scene.transform(i, frame)
                center = self.scene.positions[frame][i] if i in self.scene.velocity else pose[:3]
                extent = np.abs(basis) @ pose[8:] * pose[6] / 2 + .7
                if np.all(abs(center[1:]) < extent[1:]):
                    occupied.append((center[0]-extent[0], center[0]+extent[0]))
            left = right = 0
            for low, high in sorted(occupied):
                if low < right < high:
                    right = high
            for low, high in sorted(occupied, key=lambda span: -span[1]):
                if low < left < high:
                    left = low
            x = min(right, left, key=abs)
            if abs(x) <= 10000:
                o['pose'][0] = round(float(x), 2)
        self.data['objects'].append(o)
        self.changed(True, o['id'])

    def remove(self):
        if self.obj['kind'] == 'Camera' and self.camera.count() == 2:
            return
        self.data['objects'].remove(self.obj)
        for o in self.data['objects']:
            if o['parent'] == self.obj['id']:
                o['parent'] = None
        self.changed(True, self.data['objects'][0]['id'])

    def rename(self):
        if self.name.text().strip() and self.name.text() != self.obj['name']:
            self.obj['name'] = self.name.text().strip()
            self.changed(True)

    def regroup(self):
        self.obj['parent'] = self.group.currentData()
        self.changed(True)

    def choose_color(self):
        color = QColorDialog.getColor(QColor(self.obj['color']), self)
        if color.isValid():
            self.obj['color'] = color.name()
            self.changed()

    def set_physics(self, enabled):
        self.obj['physics'] = enabled
        self.changed()

    def bake_physics(self):
        self.scene.simulate(self.slider.maximum())
        for i in self.scene.dynamic:
            obj = self.scene.nodes[i]
            obj['keys'] = {str(t): [*pos[i], *self.scene.pose(i, t)[3:]]
                           for t, pos in enumerate(self.scene.positions)}
            obj['physics'] = False
        self.changed()

    def edit(self, index=None, value=None):
        # An explicit + Key starts animation. Further edits key the current frame.
        pose, keys = self.obj['pose'], self.obj['keys']
        if index is None or keys:
            t = self.slider.value()
            if str(t) not in keys:
                keys[str(t)] = self.scene.pose(self.obj['id'], t).tolist()
            pose = keys[str(t)]
        if index is not None:
            pose[index] = value
        self.changed()

    def unkey(self):
        pose = self.obj['keys'].pop(str(self.slider.value()), None)
        if pose:
            self.obj['pose'] = pose
            self.changed()

    def settings(self):
        self.stop()
        self.data.update(fps=self.fps.value(), frames=self.frames.value(), transparent=self.transparent.isChecked())
        self.slider.setMaximum(self.frames.value()-1)
        self.frame.setMaximum(self.slider.maximum())
        self.changed()

    def stop(self):
        self.timer.stop()
        self.play.setText('Play')

    def hideEvent(self, event):
        self.viewport.last = self.viewport.drag = None
        if self.timer.isActive():
            self.toggle()
        super().hideEvent(event)

    def toggle(self):
        if self.timer.isActive():
            self.stop()
        else:
            self.start = monotonic() - self.slider.value()/self.fps.value()
            self.timer.start(max(1, 1000 // self.fps.value()))
            self.play.setText('Pause')
        self.draw()

    def tick(self):
        self.slider.setValue(int((monotonic()-self.start)*self.fps.value()) % self.frames.value())

    def seek(self):
        t = self.slider.value()
        self.frame.setValue(t)
        i = self.obj['id']
        pose = self.scene.pose(i, t)
        if self.obj['physics']:
            self.scene.simulate(t)
            pose[:3] = self.scene.positions[t][i]
        for n, field in enumerate(self.fields):
            with QSignalBlocker(field):
                field.setValue(pose[n])
            if n < 3:
                field.setEnabled(not self.obj['physics'] or t == 0)
        for row in self.rows.values():
            self.tree.itemWidget(row, 1).update()
        if self.scene.animated or not self.timer.isActive():
            self.draw()

    def draw(self, *, free=False):
        if free and self.camera.currentIndex():
            self.camera.setCurrentIndex(0)  # currentIndexChanged redraws the viewport.
            return
        view, frame = self.viewport, self.slider.value()
        camera = self.camera.currentData()
        if not camera:
            yaw, pitch, distance = self.orbit
            camera = [0, 0, 0, pitch, yaw, 0, *CAMERA[6:]]
            camera[:3] = rotation(camera)[:, 2] * distance
        w = min(view.width(), int(view.height()*16/9), 1280)
        h = max(1, round(w*9/16))
        # Selection, tool and highlight changes only affect the overlay.
        key = (self.scene, camera, frame if self.scene.animated else 0, w)
        if key != view.render_key:
            view.picks.clear()
            pixels = self.scene.render(frame, camera, w, h, view.picks)
            view.background = QPixmap.fromImage(QImage(pixels.data, w, h, w*4, QImage.Format_RGBA8888))
            view.render_key = key
        pix = QPixmap(view.background)
        view.overlay(pix, camera, frame)
        view.setPixmap(pix)
