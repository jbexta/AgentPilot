from PySide6.QtGui import QPainterPath

from plugins.studio.gui_utils.image_document import paint_mask
from plugins.studio.tools.image.base import SelectionTool, drag_rect, draw_ants, shift_mask
from utils.helpers import set_module_type


@set_module_type('Image_tools')
class RectMarquee(SelectionTool):
    """Drags out a selection. Shift during the drag makes it square and Alt
    draws it from the centre. Dragging inside the selection in New mode
    moves its outline."""
    display_name = 'Rectangular Marquee'
    icon = '⬚'
    shortcut = 'M'
    ellipse = False

    def __init__(self, canvas):
        super().__init__(canvas)
        self.start = None
        self.end = None
        self.mode = 'replace'
        self.moving = None  # selection mask being moved
        self.square = False
        self.centred = False

    def on_press(self, event):
        self.mode = self.selection_mode(event)
        self.start = self.end = event.pos
        self.square = self.centred = False
        selection = self.doc.selection
        x, y = int(event.pos.x()), int(event.pos.y())
        self.moving = None
        if self.mode == 'replace' and selection is not None and self.inside_doc(event.pos) and selection[y, x] >= 128:
            self.moving = selection

    def on_move(self, event):
        if self.start is None:
            return
        self.end = event.pos
        if self.moving is not None:
            self.doc.selection = shift_mask(self.moving, round(self.end.x() - self.start.x()),
                                            round(self.end.y() - self.start.y()))
            self.doc.selection_changed.emit()
            return
        # Keys held from the press set the mode, so they don't also constrain
        self.square = event.shift and self.mode not in ('add', 'intersect')
        self.centred = event.alt and self.mode not in ('subtract', 'intersect')
        self.update_overlay()

    def rect(self):
        return drag_rect(self.start, self.end, self.square, self.centred)

    def on_release(self, event):
        if self.start is None:
            return
        rect, moving = self.rect(), self.moving
        self.start = self.moving = None
        self.update_overlay()
        if moving is not None:
            if self.doc.selection is moving:
                self.deselect_on_click(self.mode)
            else:
                self.doc.history.push('Move Selection')
            return
        if rect.width() < 1 or rect.height() < 1:
            self.deselect_on_click(self.mode)
            return
        draw = (lambda p: p.drawEllipse(rect)) if self.ellipse else (lambda p: p.drawRect(rect))
        self.commit_selection(paint_mask(self.doc.width, self.doc.height, draw), self.mode)

    def finish(self, commit=True):
        if self.start is not None:
            self.on_release(None)

    def draw_overlay(self, painter, scale):
        if self.start is None or self.moving is not None:
            return
        path = QPainterPath()
        if self.ellipse:
            path.addEllipse(self.rect())
        else:
            path.addRect(self.rect())
        draw_ants(painter, path)
