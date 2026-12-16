"""Dialogs of the image studio: a form dialog built from a field schema,
with an optional live preview, and the curves and histogram widgets."""
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QGridLayout, QLabel, QSlider, QSpinBox, QToolButton, QWidget)

from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout
from plugins.studio.utils.image_ops import curve_lut


class FieldsDialog(QDialog):
    """
    A dialog of fields from a schema of dicts with key, text, type ('int',
    'float', 'choice', 'bool', 'header' or 'widget'), default, and min, max,
    decimals, suffix, choices or widget. Numbers get a slider beside them.
    With `on_change`, a Preview box calls it with the values as they change.
    """

    def __init__(self, parent, title: str, fields: list, on_change=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModal)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.on_change = on_change
        self.inputs = {}

        self.layout = CVBoxLayout(self)
        self.layout.setContentsMargins(12, 12, 12, 12)
        self.layout.setSpacing(8)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        self.layout.addLayout(grid)
        for row, field in enumerate(fields):
            self.add_field(grid, row, field)

        self.preview = QCheckBox('Preview')
        self.preview.setChecked(True)
        self.preview.toggled.connect(self.changed)
        self.preview.setVisible(on_change is not None)
        self.layout.addWidget(self.preview)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.layout.addWidget(buttons)

        self.timer = QTimer(self, singleShot=True, interval=40)
        self.timer.timeout.connect(self.update_preview)

    def add_field(self, grid, row, field):
        kind = field['type']
        if kind == 'header':
            grid.addWidget(QLabel(f"<b>{field['text']}</b>"), row, 0, 1, 3)
            return
        if kind == 'widget':
            widget = field['widget']
            widget.changed.connect(self.changed)
            grid.addWidget(widget, row, 0, 1, 3)
            self.inputs[field['key']] = widget
            return

        grid.addWidget(QLabel(field['text']), row, 0)
        if kind == 'choice':
            widget = QComboBox()
            widget.addItems(field['choices'])
            widget.setCurrentText(field['default'])
            widget.currentTextChanged.connect(self.changed)
        elif kind == 'bool':
            widget = QCheckBox()
            widget.setChecked(field['default'])
            widget.toggled.connect(self.changed)
        else:
            widget = QDoubleSpinBox() if kind == 'float' else QSpinBox()
            if kind == 'float':
                widget.setDecimals(field.get('decimals', 2))
                widget.setSingleStep(field.get('step', 0.1))
            widget.setRange(field['min'], field['max'])
            widget.setValue(field['default'])
            widget.setSuffix(field.get('suffix', ''))
            widget.valueChanged.connect(self.changed)
            if field.get('slider', True):
                scale = 10 ** field.get('decimals', 2) if kind == 'float' else 1
                slider = QSlider(Qt.Horizontal)
                slider.setMinimumWidth(180)
                slider.setRange(int(field['min'] * scale), int(field['max'] * scale))
                slider.setValue(int(field['default'] * scale))
                slider.valueChanged.connect(lambda v, w=widget, s=scale: w.setValue(v / s if s != 1 else v))
                widget.valueChanged.connect(lambda v, sl=slider, s=scale: sl.setValue(int(round(v * s))))
                grid.addWidget(slider, row, 2)
        grid.addWidget(widget, row, 1)
        self.inputs[field['key']] = widget

    def values(self) -> dict:
        """The fields' values, leaving out display-only widgets (valued None)."""
        values = {}
        for key, widget in self.inputs.items():
            if isinstance(widget, QComboBox):
                values[key] = widget.currentText()
            elif isinstance(widget, QCheckBox):
                values[key] = widget.isChecked()
            elif widget.value() is not None:
                values[key] = widget.value()
        return values

    def set_value(self, key, value):
        widget = self.inputs[key]
        if isinstance(widget, QComboBox):
            widget.setCurrentText(value)
        elif isinstance(widget, QCheckBox):
            widget.setChecked(value)
        else:
            widget.setValue(value)

    def changed(self, *args):
        if self.on_change is not None:
            self.timer.start()

    def update_preview(self):
        self.on_change(self.values() if self.preview.isChecked() else None)


class AnchorGrid(QWidget):
    """A 3x3 grid of buttons picking where existing content is anchored."""
    changed = Signal()

    def __init__(self):
        super().__init__()
        layout = QGridLayout(self)
        layout.setSpacing(2)
        layout.setContentsMargins(0, 0, 0, 0)
        self.group = QButtonGroup(self)
        for index in range(9):
            button = QToolButton()
            button.setCheckable(True)
            button.setFixedSize(24, 24)
            button.setChecked(index == 4)
            self.group.addButton(button, index)
            layout.addWidget(button, index // 3, index % 3)
        self.group.idClicked.connect(lambda _: self.changed.emit())

    def value(self):
        """(x, y) anchor, each 0 for left/top, 0.5 for centre or 1."""
        index = self.group.checkedId()
        return (index % 3) / 2, (index // 3) / 2

    def setValue(self, value):
        self.group.button(int(value[1] * 2) * 3 + int(value[0] * 2)).setChecked(True)


class Histogram(QWidget):
    """A histogram of an image's luminance."""

    def __init__(self, pixels: np.ndarray):
        super().__init__()
        self.setFixedSize(256, 100)
        visible = pixels[pixels[..., 3] > 0]
        luminance = (visible[:, 0] * 0.299 + visible[:, 1] * 0.587 + visible[:, 2] * 0.114).astype(np.uint8)
        counts = np.bincount(luminance, minlength=256).astype(np.float32)
        self.counts = counts / counts.max() if counts.max() else counts

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(250, 250, 250))
        painter.setPen(QColor(40, 40, 40))
        for x, count in enumerate(self.counts):
            painter.drawLine(x, self.height(), x, self.height() - int(count * self.height()))


class CurvesWidget(QWidget):
    """A curve editor for each channel (RGB, Red, Green, Blue). `value()`
    maps channels (-1 for RGB, 0-2) to their points."""
    changed = Signal()
    CHANNELS = {'RGB': -1, 'Red': 0, 'Green': 1, 'Blue': 2}

    def __init__(self):
        super().__init__()
        self.layout = CVBoxLayout(self)
        self.graph = CurveGraph()
        self.graph.changed.connect(self.changed)
        self.combo = QComboBox()
        self.combo.addItems(list(self.CHANNELS))
        self.combo.currentTextChanged.connect(lambda name: self.graph.set_channel(self.CHANNELS[name]))
        row = CHBoxLayout()
        row.addWidget(QLabel('Channel'))
        row.addWidget(self.combo)
        row.addStretch()
        self.layout.addLayout(row)
        self.layout.addWidget(self.graph)

    def value(self):
        return {channel: list(points) for channel, points in self.graph.points.items()
                if points != [(0, 0), (255, 255)]}


class CurveGraph(QWidget):
    """Click to add a point, drag to move it and drag it off the graph to
    remove it."""
    changed = Signal()
    COLORS = {-1: QColor(30, 30, 30), 0: QColor(220, 40, 40), 1: QColor(40, 170, 40), 2: QColor(40, 80, 220)}
    SIZE = 256

    def __init__(self):
        super().__init__()
        self.setFixedSize(self.SIZE + 1, self.SIZE + 1)
        self.points = {channel: [(0, 0), (255, 255)] for channel in (-1, 0, 1, 2)}
        self.channel = -1
        self.dragging = None

    def set_channel(self, channel: int):
        self.channel = channel
        self.update()

    def to_value(self, pos) -> tuple:
        return int(np.clip(pos.x(), 0, 255)), int(np.clip(self.SIZE - pos.y(), 0, 255))

    def mousePressEvent(self, event):
        points = self.points[self.channel]
        x, y = self.to_value(event.position())
        nearest = min(range(len(points)), key=lambda i: abs(points[i][0] - x) + abs(points[i][1] - y))
        if abs(points[nearest][0] - x) + abs(points[nearest][1] - y) > 12:
            if any(p[0] == x for p in points):
                return
            points.append((x, y))
            points.sort()
            nearest = points.index((x, y))
        self.dragging = nearest
        self.changed.emit()
        self.update()

    def mouseMoveEvent(self, event):
        if self.dragging is None:
            return
        points = self.points[self.channel]
        pos = event.position()
        x, y = self.to_value(pos)
        low = points[self.dragging - 1][0] + 1 if self.dragging > 0 else 0
        high = points[self.dragging + 1][0] - 1 if self.dragging < len(points) - 1 else 255
        outside = not (-20 <= pos.x() <= self.SIZE + 20 and -20 <= pos.y() <= self.SIZE + 20)
        if outside and len(points) > 2:
            points.pop(self.dragging)
            self.dragging = None
        else:
            points[self.dragging] = (int(np.clip(x, low, high)), y)
        self.changed.emit()
        self.update()

    def mouseReleaseEvent(self, event):
        self.dragging = None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor(250, 250, 250))
        painter.setPen(QPen(QColor(210, 210, 210), 1))
        for i in range(1, 4):
            painter.drawLine(i * 64, 0, i * 64, self.SIZE)
            painter.drawLine(0, i * 64, self.SIZE, i * 64)
        painter.drawLine(0, self.SIZE, self.SIZE, 0)
        lut = curve_lut(self.points[self.channel])
        path = QPainterPath(QPointF(0, self.SIZE - lut[0]))
        for x in range(1, 256):
            path.lineTo(x, self.SIZE - lut[x])
        painter.setPen(QPen(self.COLORS[self.channel], 2))
        painter.drawPath(path)
        painter.setBrush(QColor(255, 255, 255))
        for x, y in self.points[self.channel]:
            painter.drawRect(QRectF(x - 3, self.SIZE - y - 3, 6, 6))
