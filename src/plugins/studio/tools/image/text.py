from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QFont, QFontMetricsF, QImage, QPainter
from PySide6.QtWidgets import QGraphicsTextItem, QStyleOptionGraphicsItem

from plugins.studio.gui_utils.image_document import Layer, qimage_to_array
from plugins.studio.tools.image.base import CanvasTool
from utils.helpers import set_module_type


@set_module_type('Image_tools')
class Text(CanvasTool):
    """Click to type on the canvas in the foreground colour. Ctrl+Enter, the
    tick or clicking elsewhere puts the text on a new layer, Escape or the
    cross discards it."""
    display_name = 'Type'
    icon = 'T'
    shortcut = 'T'
    cursor = Qt.IBeamCursor
    options = [
        {'key': 'font', 'text': 'Font', 'type': 'font', 'default': 'Sans Serif'},
        {'key': 'size', 'text': 'Size', 'type': 'int', 'default': 48, 'min': 1, 'max': 1000, 'suffix': ' px'},
        {'key': 'bold', 'text': 'Bold', 'type': 'bool', 'default': False},
        {'key': 'italic', 'text': 'Italic', 'type': 'bool', 'default': False},
    ]

    def __init__(self, canvas):
        super().__init__(canvas)
        self.item = None

    @property
    def pending(self) -> bool:
        return self.item is not None

    def font(self) -> QFont:
        font = QFont(self.option('font'))
        font.setPixelSize(self.option('size'))
        font.setBold(self.option('bold'))
        font.setItalic(self.option('italic'))
        return font

    def passes_to_scene(self, event) -> bool:
        return self.item is not None and self.item.contains(
            self.item.mapFromScene(self.canvas.mapToScene(event.position().toPoint())))

    def on_press(self, event):
        if self.item is not None:
            self.finish(commit=True)
            return
        item = QGraphicsTextItem()
        item.setFont(self.font())
        item.setDefaultTextColor(self.doc.fg)
        item.setTextInteractionFlags(Qt.TextEditorInteraction)
        # Put the first line's baseline at the click, as in Photoshop
        ascent = QFontMetricsF(item.font()).ascent()
        item.setPos(event.pos - QPointF(item.document().documentMargin(), item.document().documentMargin() + ascent))
        self.canvas.scene.addItem(item)
        self.item = item
        self.canvas.setFocus()
        item.setFocus()
        self.studio.refresh_options()

    def on_option_changed(self, key):
        if self.item is not None:
            self.item.setFont(self.font())

    def on_colors_changed(self):
        if self.item is not None:
            self.item.setDefaultTextColor(self.doc.fg)

    def on_key(self, event) -> bool:
        if self.item is None:
            return False
        if event.key() == Qt.Key_Escape:
            self.finish(commit=False)
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter) and event.modifiers() & Qt.ControlModifier:
            self.finish(commit=True)
        else:
            return False
        return True

    def finish(self, commit=True):
        item, self.item = self.item, None
        if item is None:
            return
        text = item.toPlainText().strip()
        item.clearFocus()
        item.setTextInteractionFlags(Qt.NoTextInteraction)
        if commit and text:
            self.rasterize(item, text)
        self.canvas.scene.removeItem(item)
        self.studio.refresh_options()

    def rasterize(self, item, text):
        doc = self.doc
        image = QImage(doc.width, doc.height, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        painter.translate(item.pos())
        item.paint(painter, QStyleOptionGraphicsItem(), None)
        painter.end()
        doc.add_layer(Layer(text.splitlines()[0][:40], qimage_to_array(image)))
        doc.history.push('Type Layer')

    def option_buttons(self):
        if self.item is None:
            return []
        return [('✓', 'Commit text (Ctrl+Enter)', lambda: self.finish(commit=True)),
                ('✗', 'Cancel text (Esc)', lambda: self.finish(commit=False))]
