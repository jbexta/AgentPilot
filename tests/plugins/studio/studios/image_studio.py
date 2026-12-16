import json
import os
import shutil
import tempfile
import time
from contextlib import contextmanager

import numpy as np
import pyautogui
from PIL import Image
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QApplication, QDialogButtonBox, QLineEdit,
                               QMenu, QPushButton)

import plugins.workflows.widgets.workflow_popup as workflow_popup
from gui.tests import _load_mirror
from plugins.studio.gui_utils.image_dialogs import FieldsDialog
from plugins.studio.gui_utils.image_document import BlendMode, Layer
from plugins.studio.studios import image_studio
from plugins.studio.studios.image_studio import (ZOOM_LEVELS, ImageStudio,
                                                 LayersPanel)
from utils import sql

S = _load_mirror('plugins.studio.__init__')
F = 'Plugins/studio/Image studio'
EYE, NAME, LOCK = LayersPanel.EYE, LayersPanel.NAME, LayersPanel.LOCK

RED = (255, 0, 0, 255)
GREEN = (0, 255, 0, 255)
BLUE = (0, 0, 255, 255)
BLACK = (0, 0, 0, 255)
WHITE = (255, 255, 255, 255)
CLEAR = (0, 0, 0, 0)
GREY = QColor(128, 128, 128)


# ---------- studio state ----------
@contextmanager
def _studio(main, ui, full_screen=False):
    """An image studio in a test window with a 200x150 red document, file
    and colour prompts stood in for, and a temp dir."""
    tmp = tempfile.mkdtemp(prefix='ap_image_test_')
    dialogs, picker = S.FileDialogs(), S.ColorPicker()
    try:
        with S.patched(image_studio, 'QFileDialog', dialogs), \
                S.patched(image_studio, 'QColorDialog', picker), \
                S.studio_window(main, ui, lambda window: ImageStudio(
                    parent=window, full_screen=full_screen)) as studio:
            studio.tmp, studio.dialogs, studio.picker = tmp, dialogs, picker
            _fresh(ui, studio)
            yield studio
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _fresh(ui, studio, size=(200, 150), color=RED):
    """Start a new single-layer document as setup, with the brush and the
    default colours."""
    def fresh():
        studio.set_tool('brush')
        studio.doc.reset_colors()
        studio.new_canvas(*size, color)
        studio.status_bar.message_label.clear()
    ui.run_on_main(fresh)
    _rendered(ui, studio)


def _add_layer(ui, studio, name, size=(20, 20), color=BLUE, x=0, y=0):
    """Add a solid layer above the active one as setup, returning it."""
    def add():
        layer = Layer.blank(name, *size, color)
        layer.x, layer.y = x, y
        studio.doc.add_layer(layer)
        studio.doc.history.reset('Open')
        return layer
    return ui.run_on_main(add)


def _fill(ui, studio, layer, x, y, w, h, color):
    """Colour a document rect of a layer as setup."""
    def fill():
        pixels = layer.pixels.copy()
        pixels[y - layer.y:y - layer.y + h, x - layer.x:x - layer.x + w] = color
        layer.pixels = pixels
        studio.doc.changed()
        studio.doc.history.reset('Open')
    ui.run_on_main(fill)


def _select(ui, studio, x, y, w, h):
    """Select a document rect as setup."""
    def select():
        doc = studio.doc
        mask = np.zeros((doc.height, doc.width), np.uint8)
        mask[y:y + h, x:x + w] = 255
        doc.set_selection(mask)
        doc.history.reset('Open')
    ui.run_on_main(select)


def _option(ui, studio, key):
    """The options bar's input of the current tool's option."""
    return ui.run_on_main(lambda: studio.options_bar.inputs[key])


def _rendered(ui, studio):
    ui.wait_until(lambda: not studio.canvas.render_timer.isActive(),
                  message="The canvas didn't redraw")


# ---------- reading state ----------
def _active(ui, studio):
    return ui.run_on_main(lambda: studio.doc.active)


def _names(ui, studio):
    """Layer names, bottom first."""
    return ui.run_on_main(lambda: [layer.name for layer in studio.doc.layers])


def _steps(ui, studio):
    """History step labels, oldest first."""
    return ui.run_on_main(
        lambda: [label for label, _ in studio.doc.history.states])


def _size(ui, studio):
    return ui.run_on_main(lambda: (studio.doc.width, studio.doc.height))


def _wait_status(ui, studio, text):
    ui.wait_until(lambda: studio.status_bar.message_label.text() == text,
                  message=f"The status bar didn't say {text!r}")


def _px(ui, layer, x, y):
    """A layer's pixel at document point (x, y)."""
    return ui.run_on_main(lambda: tuple(
        int(v) for v in layer.pixels[y - layer.y, x - layer.x]))


def _shown(ui, studio, x, y):
    """The composite's pixel at document point (x, y)."""
    _rendered(ui, studio)
    return ui.run_on_main(lambda: studio.canvas.composite.image
                          .pixelColor(x, y).getRgb())


def _selected(ui, studio, x, y):
    def value():
        selection = studio.doc.selection
        return 0 if selection is None else int(selection[y, x])
    return ui.run_on_main(value)


def _bounds(ui, studio):
    """``(x, y, w, h)`` of the selection, None without one."""
    def bounds():
        rect = studio.doc.selection_bounds()
        return rect and (rect.x(), rect.y(), rect.width(), rect.height())
    return ui.run_on_main(bounds)


def _content(ui, layer):
    """``(x, y, w, h)`` of a layer's non-transparent pixels."""
    def bounds():
        rect = layer.content_bounds()
        return rect and (rect.x(), rect.y(), rect.width(), rect.height())
    return ui.run_on_main(bounds)


def _near(actual, expected, tolerance=1):
    return actual is not None and all(
        abs(a - e) <= tolerance for a, e in zip(actual, expected))


def _scroll(ui, studio):
    canvas = studio.canvas
    return ui.run_on_main(lambda: (canvas.horizontalScrollBar().value(),
                                   canvas.verticalScrollBar().value()))


# ---------- input ----------
def _xy(ui, studio, x, y):
    return ui.run_on_main(lambda: S.view_coords(studio.canvas, x, y))


def _focus(ui, studio):
    def focus():
        studio.window().activateWindow()
        studio.canvas.setFocus()
    ui.run_on_main(focus)
    time.sleep(0.1)


def _keys(ui, studio, *keys):
    """Press a key or combination with the canvas focused."""
    _focus(ui, studio)
    if len(keys) == 1:
        ui.press(keys[0])
    else:
        ui.hotkey(*keys)
    time.sleep(0.3)


def _press_at(ui, x, y, keys=()):
    """Click global (x, y), holding ``keys``."""
    ui.move_mouse(x, y)
    for key in keys:
        pyautogui.keyDown(key)
    try:
        pyautogui.click(x, y)
    finally:
        for key in reversed(keys):
            pyautogui.keyUp(key)
    time.sleep(0.3)


def _click(ui, studio, x, y, keys=()):
    """Click the centre of document pixel (x, y), holding ``keys``."""
    _press_at(ui, *_xy(ui, studio, x + 0.5, y + 0.5), keys)


def _drag(ui, studio, *points):
    """Drag through document points."""
    coords = [_xy(ui, studio, *point) for point in points]
    ui.move_mouse(*coords[0])
    pyautogui.mouseDown(*coords[0])
    time.sleep(0.15)
    for (x0, y0), (x1, y1) in zip(coords, coords[1:]):
        for i in range(1, 9):
            pyautogui.moveTo(x0 + (x1 - x0) * i / 8, y0 + (y1 - y0) * i / 8)
            time.sleep(0.03)
    time.sleep(0.1)
    pyautogui.mouseUp(*coords[-1])
    time.sleep(0.4)


def _tool(ui, studio, name):
    """Pick a tool with its toolbar button."""
    ui.click_widget(ui.run_on_main(lambda: studio.tools_panel.buttons[name]))
    ui.wait_until(lambda: studio.tool_name == name,
                  message=f"The {name} button didn't select the tool")


def _button(ui, widget, text):
    return ui.run_on_main(lambda: next(
        b for b in widget.findChildren(QPushButton)
        if b.text() == text and b.isVisible()))


# ---------- menus ----------
def _popup():
    popup = QApplication.activePopupWidget()
    return popup if isinstance(popup, QMenu) else None


def _wait_popup(ui, title):
    ui.wait_until(lambda: _popup() is not None and _popup().title() == title,
                  message=f"The {title!r} menu didn't open")


def _choose(ui, label):
    """Click the item ``label`` (its text before the shortcut) of the open
    popup menu."""
    def coords():
        popup = _popup()
        action = popup and next(
            (a for a in popup.actions()
             if a.isVisible() and a.text().split('\t')[0] == label), None)
        if not action:
            return None
        point = popup.mapToGlobal(popup.actionGeometry(action).center())
        return point.x(), point.y()
    ui.click_coords(*ui.wait_until(
        coords, message=f"No menu item {label!r} opened"))


def _menu(ui, studio, *path):
    """Click through the menu bar to the item at the end of ``path``."""
    S.open_menubar(ui, studio.menu, path[0])
    _wait_popup(ui, path[0])
    for title in path[1:-1]:
        _choose(ui, title)
        _wait_popup(ui, title)
    _choose(ui, path[-1])
    time.sleep(0.3)


# ---------- dialogs ----------
def _dialog(ui):
    return ui.wait_for_modal(FieldsDialog)


def _set_field(ui, dialog, key, text):
    S.replace_text(ui, ui.run_on_main(lambda: dialog.inputs[key]), text)


def _finish(ui, dialog):
    """Click OK of a FieldsDialog."""
    ui.click_widget(ui.run_on_main(lambda: dialog.findChild(
        QDialogButtonBox).button(QDialogButtonBox.Ok)))
    ui.wait_until(lambda: not dialog.isVisible(),
                  message="The dialog didn't close")
    time.sleep(0.2)


# ---------- layers panel ----------
def _rows(ui, studio):
    """``(eye, name, lock, greyed)`` of each Layers panel row, top first."""
    tree = studio.layers_panel.tree
    return ui.run_on_main(lambda: [
        (item.text(EYE), item.text(NAME), item.text(LOCK),
         item.foreground(NAME).color() == GREY)
        for item in (tree.topLevelItem(i)
                     for i in range(tree.topLevelItemCount()))])


def _cell(ui, studio, row, column=NAME):
    """Global coordinates of a Layers panel cell, top row first."""
    tree = studio.layers_panel.tree

    def coords():
        rect = tree.visualItemRect(tree.topLevelItem(row))
        header = tree.header()
        x = header.sectionViewportPosition(column) + \
            header.sectionSize(column) // 2
        point = tree.viewport().mapToGlobal(QPoint(x, rect.center().y()))
        return point.x(), point.y()
    return ui.run_on_main(coords)


def _click_row(ui, studio, row, name):
    ui.click_coords(*_cell(ui, studio, row))
    ui.wait_until(lambda: studio.doc.active.name == name,
                  message=f"Clicking {name!r} didn't make it active")


# ---------- the studio ----------
def test_open_in_studio(main, ui):
    with _studio(main, ui, full_screen=True) as studio:
        with ui.feature(f'{F}/open in studio'):
            assert ui.run_on_main(lambda: [w.isVisible() for w in (
                studio.menu, studio.tools_panel, studio.canvas)]) == \
                [False, False, True], "The preview shows more than the canvas"
            ui.hover_widget(studio.canvas)
            button = studio.canvas.studio_button
            ui.wait_until(button.isVisible,
                          message="Hovering didn't show 'Open in studio'")
            ui.click_widget(button)
            ui.wait_until(lambda: not studio.full_screen
                          and studio.menu.isVisible()
                          and studio.tools_panel.isVisible(),
                          message="'Open in studio' didn't open the editor")


# ---------- file ----------
def test_file(main, ui):
    with _studio(main, ui) as studio:
        tmp, dialogs = studio.tmp, studio.dialogs
        with ui.feature(f'{F}/File/new'):
            _menu(ui, studio, 'File', 'New...')
            dialog = _dialog(ui)
            _set_field(ui, dialog, 'width', '300')
            _set_field(ui, dialog, 'height', '100')
            S.pick_combo(ui, dialog.inputs['background'], 'Transparent')
            _finish(ui, dialog)
            ui.wait_until(lambda: (studio.doc.width, studio.doc.height)
                          == (300, 100), message="New didn't use the size")
            assert _px(ui, _active(ui, studio), 10, 10) == CLEAR
            assert _steps(ui, studio) == ['New'], "New kept the history"

        with ui.feature(f'{F}/File/open'):
            dialogs.answers = [S.make_image(tmp, 'photo.png', (64, 48), BLUE)]
            _keys(ui, studio, 'ctrl', 'o')
            ui.wait_until(lambda: (studio.doc.width, studio.doc.height)
                          == (64, 48), message="Open didn't load the image")
            assert _names(ui, studio) == ['Background']
            assert _px(ui, _active(ui, studio), 5, 5) == BLUE

        with ui.feature(f'{F}/File/place'):
            _fresh(ui, studio)
            dialogs.answers = [S.make_image(tmp, 'sticker.png', (30, 10),
                                            BLUE)]
            _menu(ui, studio, 'File', 'Place...')
            ui.wait_until(lambda: studio.doc.active.name == 'sticker.png',
                          message="Place didn't add the image")
            layer = _active(ui, studio)
            assert ui.run_on_main(lambda: (layer.x, layer.y)) == (85, 70), \
                "The placed image isn't centred"

        project = os.path.join(tmp, 'art.isp')
        with ui.feature(f'{F}/File/save project'):
            _fresh(ui, studio)
            top = _add_layer(ui, studio, 'top', x=7, y=9)
            ui.run_on_main(lambda: setattr(top, 'blend_mode',
                                           BlendMode.SCREEN))
            dialogs.answers = [os.path.join(tmp, 'art')]
            _keys(ui, studio, 'ctrl', 's')
            _wait_status(ui, studio, 'Saved art.isp')
            with open(project, encoding='utf-8') as f:
                saved = json.load(f)
            assert [(lr['name'], lr['blend_mode'], lr['x'], lr['y'])
                    for lr in saved['layers']] == [
                ('Background', 'Normal', 0, 0), ('top', 'Screen', 7, 9)]
            assert not ui.run_on_main(lambda: studio.doc.history.dirty)

        with ui.feature(f'{F}/File/export'):
            def prepare():
                studio.doc.layers[0].visible = False
                top.blend_mode = BlendMode.NORMAL
                studio.doc.layers_changed.emit()
            ui.run_on_main(prepare)
            path = os.path.join(tmp, 'flat.png')
            dialogs.answers = [path]
            _menu(ui, studio, 'File', 'Export As...')
            _wait_status(ui, studio, 'Exported flat.png')
            with Image.open(path) as img:
                pixels = img.convert('RGBA')
                assert img.size == (200, 150)
                assert _near(pixels.getpixel((17, 19)), BLUE, 12), \
                    "The export doesn't show the visible layer"
                assert pixels.getpixel((100, 100))[3] < 10, \
                    "The export lost its transparency"

        with ui.feature(f'{F}/File/open/project'):
            _fresh(ui, studio)
            dialogs.answers = [project]
            _keys(ui, studio, 'ctrl', 'o')
            ui.wait_until(lambda: [layer.name for layer in studio.doc.layers]
                          == ['Background', 'top'],
                          message="The project's layers weren't opened")
            layer = ui.run_on_main(lambda: studio.doc.layers[1])
            assert ui.run_on_main(lambda: (
                layer.blend_mode, layer.x, layer.y)) == \
                (BlendMode.SCREEN, 7, 9)
            assert _px(ui, layer, 17, 19) == BLUE


# ---------- canvas ----------
def test_canvas(main, ui):
    with _studio(main, ui) as studio:
        canvas = studio.canvas
        with ui.feature(f'{F}/Canvas/zoom'):
            fit = ui.run_on_main(lambda: canvas.zoom)
            _keys(ui, studio, 'ctrl', '=')
            ui.wait_until(lambda: canvas.zoom > fit,
                          message="Ctrl++ didn't zoom in")
            assert ui.run_on_main(lambda: canvas.zoom) in ZOOM_LEVELS
            _keys(ui, studio, 'ctrl', '0')
            ui.wait_until(lambda: canvas.auto_fit
                          and abs(canvas.zoom - fit) < 1e-6,
                          message="Ctrl+0 didn't fit the document")

        with ui.feature(f'{F}/Canvas/scroll'):
            x, y = _xy(ui, studio, 100, 75)
            ui.move_mouse(x, y)
            v = _scroll(ui, studio)[1]
            pyautogui.scroll(-3, x=x, y=y)
            ui.wait_until(lambda: _scroll(ui, studio)[1] > v,
                          message="The wheel didn't scroll down")


# ---------- tools ----------
def test_tools(main, ui):
    with _studio(main, ui) as studio:
        with ui.feature(f'{F}/Tools'):
            _tool(ui, studio, 'eraser')
            S.replace_text(ui, _option(ui, studio, 'size'), '50')
            ui.press('enter')
            ui.wait_until(lambda: studio.tool_option(studio.tool, 'size')
                          == 50, message="The size box didn't set the size")
            _tool(ui, studio, 'brush')
            assert ui.run_on_main(
                lambda: studio.options_bar.inputs['size'].value()) == 20, \
                "The brush took the eraser's size"

        with ui.feature(f'{F}/Tools/shortcuts'):
            for keys, name in ((('v',), 'move'), (('m',), 'rect_marquee'),
                               (('shift', 'm'), 'ellipse_marquee'),
                               (('w',), 'magic_wand')):
                _keys(ui, studio, *keys)
                ui.wait_until(lambda: studio.tool_name == name,
                              message=f"{'+'.join(keys)} didn't pick {name}")
            _tool(ui, studio, 'brush')

        with ui.feature(f'{F}/Tools/brush keys'):
            for keys, key, expected in (((']',), 'size', 30),
                                        (('5',), 'opacity', 50)):
                _keys(ui, studio, *keys)
                ui.wait_until(lambda: studio.tool_option(studio.tool, key)
                              == expected,
                              message=f"{keys[0]} didn't set the {key}")

        with ui.feature(f'{F}/Tools/locked or hidden layer'):
            _fresh(ui, studio)
            layer = _active(ui, studio)
            ui.run_on_main(lambda: studio.toggle_layer_lock(layer))
            steps = _steps(ui, studio)
            _drag(ui, studio, (50, 75), (150, 75))
            _wait_status(ui, studio, '"Background" is locked')
            assert _px(ui, layer, 100, 75) == RED, "A locked layer was changed"
            assert _steps(ui, studio) == steps


# ---------- selection tools ----------
def test_selection_tools(main, ui):
    with _studio(main, ui) as studio:
        with ui.feature(f'{F}/Tools/move'):
            _fresh(ui, studio, color=WHITE)
            square = _add_layer(ui, studio, 'square', x=20, y=20)
            _tool(ui, studio, 'move')
            _drag(ui, studio, (30, 30), (60, 40))
            ui.wait_until(lambda: (square.x, square.y) != (20, 20),
                          message="Dragging didn't move the layer")
            assert _near(ui.run_on_main(lambda: (square.x, square.y)),
                         (50, 30)), "The layer moved the wrong distance"
            assert _steps(ui, studio)[-1] == 'Move'

        with ui.feature(f'{F}/Tools/marquee'):
            _fresh(ui, studio)
            _tool(ui, studio, 'rect_marquee')
            _drag(ui, studio, (20, 20), (80, 60))
            ui.wait_until(lambda: studio.doc.selection is not None,
                          message="Dragging didn't select")
            assert _near(_bounds(ui, studio), (20, 20, 60, 40)), \
                _bounds(ui, studio)

        with ui.feature(f'{F}/Tools/lasso'):
            _fresh(ui, studio)
            _tool(ui, studio, 'lasso')
            _drag(ui, studio, (20, 20), (100, 20), (100, 80), (20, 80))
            ui.wait_until(lambda: studio.doc.selection is not None,
                          message="The lasso didn't select")
            assert _near(_bounds(ui, studio), (20, 20, 80, 60), 2), \
                _bounds(ui, studio)

        with ui.feature(f'{F}/Tools/polygonal lasso'):
            _fresh(ui, studio)
            _tool(ui, studio, 'polygonal_lasso')
            for point in ((20, 20), (100, 20), (100, 80), (20, 80), (20, 20)):
                _click(ui, studio, *point)
            ui.wait_until(lambda: studio.doc.selection is not None,
                          message="Clicking the first corner didn't close it")
            assert _near(_bounds(ui, studio), (20, 20, 80, 60), 2), \
                _bounds(ui, studio)

        with ui.feature(f'{F}/Tools/magic wand'):
            _fresh(ui, studio)
            _fill(ui, studio, _active(ui, studio), 100, 0, 100, 150, BLUE)
            _tool(ui, studio, 'magic_wand')
            _click(ui, studio, 50, 75)
            ui.wait_until(lambda: studio.doc.selection is not None,
                          message="The magic wand didn't select")
            assert (_selected(ui, studio, 50, 75),
                    _selected(ui, studio, 120, 75)) == (255, 0), \
                "The wand didn't select the connected colour"


# ---------- painting tools ----------
def test_paint_tools(main, ui):
    with _studio(main, ui) as studio:
        with ui.feature(f'{F}/Tools/brush'):
            _fresh(ui, studio, color=WHITE)
            paint = _add_layer(ui, studio, 'paint', (200, 150), CLEAR)
            _drag(ui, studio, (50, 75), (150, 75))
            ui.wait_until(lambda: tuple(paint.pixels[75, 100]) == BLACK,
                          message="The brush didn't paint in the foreground "
                                  "colour")
            assert _px(ui, paint, 100, 60) == CLEAR, "The brush painted wide"
            assert _steps(ui, studio)[-1] == 'Brush'

        with ui.feature(f'{F}/Tools/eraser'):
            _fresh(ui, studio)
            layer = _active(ui, studio)
            _tool(ui, studio, 'eraser')
            _drag(ui, studio, (50, 75), (150, 75))
            ui.wait_until(lambda: layer.pixels[75, 100, 3] == 0,
                          message="The eraser didn't clear the pixels")
            assert _px(ui, layer, 100, 60) == RED, "The eraser cleared wide"

        with ui.feature(f'{F}/Tools/clone stamp'):
            _fresh(ui, studio, color=BLUE)
            layer = _active(ui, studio)
            _fill(ui, studio, layer, 0, 0, 100, 75, RED)
            _tool(ui, studio, 'clone_stamp')
            _click(ui, studio, 30, 30, keys=('alt',))
            _wait_status(ui, studio, 'Clone source set')
            _click(ui, studio, 150, 30)
            ui.wait_until(lambda: tuple(layer.pixels[30, 150]) == RED,
                          message="The stroke didn't paint from the source")

        with ui.feature(f'{F}/Tools/blur and sharpen'):
            _fresh(ui, studio, color=(100, 100, 100, 255))
            layer = _active(ui, studio)
            _fill(ui, studio, layer, 100, 0, 100, 150, (150, 150, 150, 255))
            _tool(ui, studio, 'blur')
            _drag(ui, studio, (100, 20), (100, 130))
            assert _px(ui, layer, 98, 75)[0] > 100, \
                "Blur didn't soften the edge"

        with ui.feature(f'{F}/Tools/dodge and burn'):
            _fresh(ui, studio, color=(128, 128, 128, 255))
            layer = _active(ui, studio)
            for tool, y, lighter in (('dodge', 40, True),
                                     ('burn', 110, False)):
                _tool(ui, studio, tool)
                _drag(ui, studio, (50, y), (150, y))
                assert (_px(ui, layer, 100, y)[0] > 128) == lighter, \
                    f"{tool} didn't change the shade"

        with ui.feature(f'{F}/Tools/paint bucket'):
            _fresh(ui, studio)
            layer = _active(ui, studio)
            _fill(ui, studio, layer, 80, 50, 40, 40, BLUE)
            ui.run_on_main(lambda: studio.doc.set_fg(QColor(0, 255, 0)))
            _tool(ui, studio, 'fill')
            _click(ui, studio, 20, 100)
            ui.wait_until(lambda: tuple(layer.pixels[100, 20]) == GREEN,
                          message="The bucket didn't fill the colour clicked")
            assert _px(ui, layer, 100, 70) == BLUE, "The bucket filled too far"

        with ui.feature(f'{F}/Tools/gradient'):
            _fresh(ui, studio, color=WHITE)
            layer = _active(ui, studio)
            _tool(ui, studio, 'gradient')
            _drag(ui, studio, (10, 75), (190, 75))
            ui.wait_until(lambda: studio.doc.history.states[-1][0]
                          == 'Gradient',
                          message="The drag didn't fill a gradient")
            shades = [_px(ui, layer, x, 75)[0] for x in (20, 100, 180)]
            assert shades[0] < 40 and abs(shades[1] - 128) <= 10 and \
                shades[2] > 215, f"The gradient's shades are {shades}"


# ---------- other tools ----------
def test_other_tools(main, ui):
    with _studio(main, ui) as studio:
        with ui.feature(f'{F}/Tools/crop'):
            _fresh(ui, studio)
            _fill(ui, studio, _active(ui, studio), 0, 0, 6, 6, BLUE)
            _tool(ui, studio, 'crop')
            _drag(ui, studio, (200, 150), (150, 100))
            _keys(ui, studio, 'enter')
            ui.wait_until(lambda: studio.doc.width < 200,
                          message="Enter didn't crop")
            assert _near(_size(ui, studio), (150, 100))
            assert _shown(ui, studio, 1, 1) == BLUE, \
                "The crop isn't where the box was"

        with ui.feature(f'{F}/Tools/eyedropper'):
            _fresh(ui, studio)
            _add_layer(ui, studio, 'top', (100, 150), BLUE, x=100)
            _tool(ui, studio, 'eyedropper')
            _click(ui, studio, 150, 75)
            ui.wait_until(lambda: studio.doc.fg == QColor(0, 0, 255),
                          message="The eyedropper didn't pick the foreground")

        with ui.feature(f'{F}/Tools/type'):
            _fresh(ui, studio, color=WHITE)
            _tool(ui, studio, 'text')
            tool = ui.run_on_main(lambda: studio.tool)
            _click(ui, studio, 30, 100)
            ui.wait_until(lambda: tool.item is not None,
                          message="Clicking didn't start typing")
            ui.type_text('Hi')
            ui.wait_until(lambda: tool.item.toPlainText() == 'Hi',
                          message="Typing didn't enter text")
            ui.hotkey('ctrl', 'enter')
            ui.wait_until(lambda: studio.doc.active.name == 'Hi',
                          message="Ctrl+Enter didn't make a text layer")
            x = _content(ui, _active(ui, studio))[0]
            assert 25 <= x <= 45, f"The text is at x {x}, not at the click"

        with ui.feature(f'{F}/Tools/shapes'):
            _fresh(ui, studio, color=WHITE)
            for tool, name, start, end, box in (
                    ('rectangle', 'Rectangle 1', (20, 20), (80, 60),
                     (20, 20, 60, 40)),
                    ('ellipse', 'Ellipse 1', (100, 80), (160, 120),
                     (100, 80, 60, 40))):
                _tool(ui, studio, tool)
                _drag(ui, studio, start, end)
                ui.wait_until(lambda: studio.doc.active.name == name,
                              message=f"The {tool} wasn't put on a new layer")
                content = _content(ui, _active(ui, studio))
                assert _near(content, box, 2), f"The {tool} is at {content}"

        with ui.feature(f'{F}/Tools/hand and zoom'):
            _fresh(ui, studio)
            canvas = studio.canvas
            _tool(ui, studio, 'hand')
            start = _scroll(ui, studio)
            _drag(ui, studio, (100, 75), (70, 55))
            assert _scroll(ui, studio) != start, \
                "The hand didn't drag the view"
            _keys(ui, studio, 'ctrl', '0')
            _tool(ui, studio, 'zoom')
            fit = ui.run_on_main(lambda: canvas.zoom)
            _click(ui, studio, 100, 75)
            ui.wait_until(lambda: canvas.zoom > fit,
                          message="A click didn't zoom in")


# ---------- selection ----------
def test_selection(main, ui):
    with _studio(main, ui) as studio:
        with ui.feature(f'{F}/Selection'):
            layer = _active(ui, studio)
            _select(ui, studio, 50, 50, 50, 50)
            _drag(ui, studio, (20, 75), (180, 75))
            ui.wait_until(lambda: tuple(layer.pixels[75, 75]) == BLACK,
                          message="The brush didn't paint the selection")
            assert _px(ui, layer, 30, 75) == RED, \
                "The brush painted outside the selection"

        with ui.feature(f'{F}/Selection/commands'):
            _fresh(ui, studio)
            for keys, selected in ((('ctrl', 'a'), True),
                                   (('ctrl', 'd'), False),
                                   (('ctrl', 'shift', 'd'), True)):
                _keys(ui, studio, *keys)
                ui.wait_until(lambda: (studio.doc.selection is not None)
                              == selected,
                              message=f"{'+'.join(keys)} didn't work")
            assert _steps(ui, studio) == ['New', 'Select All', 'Deselect',
                                          'Reselect']


# ---------- colours ----------
def test_colours(main, ui):
    with _studio(main, ui) as studio:
        doc = studio.doc
        green = QColor(0, 255, 0)
        with ui.feature(f'{F}/Colours'):
            studio.picker.answers = [green]
            swatches = studio.tools_panel.swatches
            point = ui.run_on_main(
                lambda: swatches.mapToGlobal(QPoint(12, 12)))
            _press_at(ui, point.x(), point.y())
            ui.wait_until(lambda: doc.fg == green,
                          message="The foreground square didn't set it")
            _keys(ui, studio, 'x')
            ui.wait_until(lambda: doc.bg == green,
                          message="X didn't swap the colours")

        with ui.feature(f'{F}/Colours/color panel'):
            S.replace_text(ui, studio.color_panel.hex_edit, '3366cc')
            ui.press('enter')
            ui.wait_until(lambda: doc.fg.name() == '#3366cc',
                          message="The hex code didn't set the colour")


# ---------- edit ----------
def test_edit(main, ui):
    with _studio(main, ui) as studio:
        with ui.feature(f'{F}/Edit/undo and redo'):
            layer = _active(ui, studio)
            _drag(ui, studio, (50, 75), (150, 75))
            ui.wait_until(lambda: tuple(layer.pixels[75, 100]) == BLACK)
            for keys, colour in ((('ctrl', 'z'), RED),
                                 (('ctrl', 'shift', 'z'), BLACK)):
                _keys(ui, studio, *keys)
                ui.wait_until(lambda: tuple(layer.pixels[75, 100]) == colour,
                              message=f"{'+'.join(keys)} didn't work")

        with ui.feature(f'{F}/Edit/clipboard'):
            _fresh(ui, studio)
            _add_layer(ui, studio, 'top', (50, 50))
            _select(ui, studio, 10, 10, 20, 20)
            _keys(ui, studio, 'ctrl', 'c')
            ui.wait_until(lambda: studio.clipboard is not None,
                          message="Ctrl+C didn't copy")
            assert ui.run_on_main(lambda: studio.clipboard[1]) == \
                QRect(10, 10, 20, 20)
            _keys(ui, studio, 'ctrl', 'v')
            ui.wait_until(lambda: studio.doc.active.name == 'Layer 1',
                          message="Ctrl+V didn't paste a layer")
            pasted = _active(ui, studio)
            assert ui.run_on_main(lambda: (pasted.x, pasted.y)) == (10, 10), \
                "The copy wasn't pasted in place"
            assert _px(ui, pasted, 15, 15) == BLUE

        with ui.feature(f'{F}/Edit/clear'):
            _fresh(ui, studio)
            top = _add_layer(ui, studio, 'top', (200, 150))
            _select(ui, studio, 20, 20, 40, 40)
            _keys(ui, studio, 'delete')
            ui.wait_until(lambda: top.pixels[30, 30, 3] == 0,
                          message="Delete didn't clear the selection")
            assert _px(ui, top, 100, 100) == BLUE, "Delete cleared outside it"

        with ui.feature(f'{F}/Edit/fill'):
            _fresh(ui, studio, color=WHITE)
            layer = _active(ui, studio)
            _select(ui, studio, 20, 20, 40, 40)
            _keys(ui, studio, 'alt', 'backspace')
            ui.wait_until(lambda: tuple(layer.pixels[30, 30]) == BLACK,
                          message="Alt+Backspace didn't fill the selection")
            assert _px(ui, layer, 100, 100) == WHITE, "The fill went outside"

        with ui.feature(f'{F}/Edit/free transform'):
            _fresh(ui, studio, color=WHITE)
            square = _add_layer(ui, studio, 'square', x=40, y=40)
            _keys(ui, studio, 'ctrl', 't')
            ui.wait_until(lambda: studio.tool_name == 'transform'
                          and studio.tool.pending,
                          message="Ctrl+T didn't start a free transform")
            _drag(ui, studio, (50, 50), (80, 60))
            _keys(ui, studio, 'enter')
            ui.wait_until(lambda: studio.tool_name == 'brush',
                          message="Enter didn't return to the brush")
            assert _near(_content(ui, square), (70, 50, 20, 20)), \
                f"Dragging inside moved it to {_content(ui, square)}"

        with ui.feature(f'{F}/Edit/transform'):
            _fresh(ui, studio, color=WHITE)
            piece = _add_layer(ui, studio, 'piece', (20, 10), x=40, y=40)
            _fill(ui, studio, piece, 40, 40, 5, 10, RED)
            _menu(ui, studio, 'Edit', 'Transform', 'Flip Horizontal')
            ui.wait_until(lambda: tuple(piece.pixels[5, 17]) == RED,
                          message="Flip Horizontal didn't flip the layer")


# ---------- image ----------
def test_image(main, ui):
    colour = (180, 90, 60, 255)
    with _studio(main, ui) as studio:
        with ui.feature(f'{F}/Image/adjustments'):
            _fresh(ui, studio, color=colour)
            layer = _active(ui, studio)
            _menu(ui, studio, 'Image', 'Adjustments', 'Brightness/Contrast...')
            dialog = _dialog(ui)
            _set_field(ui, dialog, 'brightness', '100')
            _finish(ui, dialog)
            assert _px(ui, layer, 10, 10)[0] > 180, "OK didn't apply it"
            assert _steps(ui, studio) == ['New', 'Brightness/Contrast'], \
                "The adjustment wasn't one step"

        with ui.feature(f'{F}/Image/invert and desaturate'):
            _fresh(ui, studio, color=colour)
            layer = _active(ui, studio)
            _keys(ui, studio, 'ctrl', 'i')
            ui.wait_until(lambda: tuple(layer.pixels[10, 10])
                          == (75, 165, 195, 255),
                          message="Ctrl+I didn't invert")
            _keys(ui, studio, 'ctrl', 'shift', 'u')
            ui.wait_until(lambda: len(set(layer.pixels[10, 10, :3])) == 1,
                          message="Shift+Ctrl+U didn't desaturate")

        for feature, item, width in (('image size', 'Image Size...', 100),
                                     ('canvas size', 'Canvas Size...', 300)):
            with ui.feature(f'{F}/Image/{feature}'):
                _fresh(ui, studio)
                _menu(ui, studio, 'Image', item)
                dialog = _dialog(ui)
                _set_field(ui, dialog, 'width', str(width))
                _finish(ui, dialog)
                ui.wait_until(lambda: studio.doc.width == width,
                              message=f"{item} didn't resize")

        with ui.feature(f'{F}/Image/rotation'):
            _fresh(ui, studio)
            _menu(ui, studio, 'Image', 'Image Rotation', '90° Clockwise')
            ui.wait_until(lambda: (studio.doc.width, studio.doc.height)
                          == (150, 200), message="The image wasn't rotated")

        with ui.feature(f'{F}/Image/crop to selection'):
            _fresh(ui, studio)
            _select(ui, studio, 30, 20, 50, 40)
            _menu(ui, studio, 'Image', 'Crop')
            ui.wait_until(lambda: (studio.doc.width, studio.doc.height)
                          == (50, 40),
                          message="Crop didn't crop to the selection")


# ---------- filters ----------
def test_filters(main, ui):
    with _studio(main, ui) as studio:
        with ui.feature(f'{F}/Filters'):
            _fresh(ui, studio, color=(100, 100, 100, 255))
            layer = _active(ui, studio)
            _fill(ui, studio, layer, 100, 0, 100, 150, (150, 150, 150, 255))
            _menu(ui, studio, 'Filter', 'Blur', 'Gaussian Blur...')
            _finish(ui, _dialog(ui))
            ui.wait_until(lambda: studio.doc.history.states[-1][0]
                          == 'Gaussian Blur', message="OK didn't apply it")
            once = _px(ui, layer, 96, 75)[0]
            _keys(ui, studio, 'ctrl', 'f')
            ui.wait_until(lambda: len(studio.doc.history.states) == 3,
                          message="Ctrl+F didn't repeat the filter")
            assert _px(ui, layer, 96, 75)[0] > once, \
                "Ctrl+F didn't blur again"


# ---------- layers ----------
def _three(ui, studio):
    """Background (red), Mid (blue, top left) and Top (green), Top
    active."""
    _fresh(ui, studio)
    _add_layer(ui, studio, 'Mid')
    return _add_layer(ui, studio, 'Top', color=GREEN, x=50, y=50)


def test_layers(main, ui):
    with _studio(main, ui) as studio:
        panel = studio.layers_panel
        with ui.feature(f'{F}/Layers'):
            _three(ui, studio)
            assert [r[1] for r in _rows(ui, studio)] == \
                ['Top', 'Mid', 'Background'], _rows(ui, studio)
            _click_row(ui, studio, 2, 'Background')

        with ui.feature(f'{F}/Layers/new layer'):
            _click_row(ui, studio, 1, 'Mid')
            _keys(ui, studio, 'ctrl', 'shift', 'n')
            ui.wait_until(lambda: studio.doc.active.name == 'Layer 1',
                          message="Shift+Ctrl+N didn't add a layer")
            assert _names(ui, studio) == ['Background', 'Mid', 'Layer 1',
                                          'Top'], \
                "The new layer isn't above the active one"

        with ui.feature(f'{F}/Layers/duplicate'):
            _click_row(ui, studio, 0, 'Top')
            top = _active(ui, studio)
            _keys(ui, studio, 'ctrl', 'j')
            ui.wait_until(lambda: studio.doc.active.name == 'Top copy',
                          message="Ctrl+J didn't copy the layer")
            copy = _active(ui, studio)
            assert ui.run_on_main(lambda: (
                copy.x, copy.y, np.array_equal(copy.pixels, top.pixels))) == \
                (50, 50, True)

        with ui.feature(f'{F}/Layers/delete'):
            ui.click_widget(_button(ui, panel, '-'))
            ui.wait_until(lambda: studio.doc.active.name == 'Top',
                          message="The - button didn't delete the layer")
            assert 'Top copy' not in _names(ui, studio)

        with ui.feature(f'{F}/Layers/rename'):
            top = _three(ui, studio)
            ui.click_coords(*_cell(ui, studio, 0), double=True)
            ui.wait_until(lambda: isinstance(QApplication.focusWidget(),
                                             QLineEdit),
                          message="Double-clicking didn't edit the name")
            ui.hotkey('ctrl', 'a')
            ui.type_text('Sky')
            ui.press('enter')
            ui.wait_until(lambda: top.name == 'Sky',
                          message="Editing the name didn't rename the layer")

        with ui.feature(f'{F}/Layers/reorder'):
            _three(ui, studio)
            ui.click_widget(_button(ui, panel, '↓'))
            ui.wait_until(lambda: [layer.name for layer in studio.doc.layers]
                          == ['Background', 'Top', 'Mid'],
                          message="The down arrow didn't move it down")

        with ui.feature(f'{F}/Layers/visibility'):
            _three(ui, studio)
            mid = ui.run_on_main(lambda: studio.doc.layers[1])
            assert _shown(ui, studio, 5, 5) == BLUE
            ui.click_coords(*_cell(ui, studio, 1, EYE))
            ui.wait_until(lambda: not mid.visible,
                          message="The eye didn't hide the layer")
            assert _shown(ui, studio, 5, 5) == RED, \
                "The hidden layer still shows"

        with ui.feature(f'{F}/Layers/lock'):
            ui.click_coords(*_cell(ui, studio, 1, LOCK))
            ui.wait_until(lambda: mid.locked,
                          message="The lock column didn't lock the layer")
            assert _rows(ui, studio)[1][2] == '🔒'

        with ui.feature(f'{F}/Layers/select pixels'):
            S.ctrl_click(ui, *_cell(ui, studio, 0))
            ui.wait_until(lambda: studio.doc.selection is not None,
                          message="Ctrl+clicking didn't select the pixels")
            assert _bounds(ui, studio) == (50, 50, 20, 20)


def test_merging(main, ui):
    with _studio(main, ui) as studio:
        with ui.feature(f'{F}/Layers/merge down'):
            _add_layer(ui, studio, 'Top', x=-10, y=-5)
            _keys(ui, studio, 'ctrl', 'e')
            ui.wait_until(lambda: len(studio.doc.layers) == 1,
                          message="Ctrl+E didn't merge the layers")
            merged = _active(ui, studio)
            assert (_px(ui, merged, -10, -5), _px(ui, merged, 100, 100)) == \
                (BLUE, RED), "Content outside the canvas was cut off"

        with ui.feature(f'{F}/Layers/flatten'):
            _fresh(ui, studio, color=CLEAR)
            _add_layer(ui, studio, 'Top', x=20, y=20)
            _menu(ui, studio, 'Layer', 'Flatten Image')
            ui.wait_until(lambda: [layer.name for layer in studio.doc.layers]
                          == ['Background'],
                          message="Flatten Image didn't flatten")
            flat = _active(ui, studio)
            assert (_px(ui, flat, 100, 100), _px(ui, flat, 25, 25)) == \
                (WHITE, BLUE), "The visible layers aren't on white"


def test_layer_properties(main, ui):
    with _studio(main, ui) as studio:
        panel = studio.layers_panel
        top = _add_layer(ui, studio, 'Top', (200, 150))

        with ui.feature(f'{F}/Layers/opacity'):
            S.replace_text(ui, panel.opacity_spin, '0')
            ui.press('enter')
            ui.wait_until(lambda: top.opacity == 0.0,
                          message="The box didn't set the opacity")
            assert _shown(ui, studio, 100, 100) == RED

        with ui.feature(f'{F}/Layers/blend mode'):
            ui.run_on_main(lambda: setattr(top, 'opacity', 1.0))
            S.pick_combo(ui, panel.blend_combo, 'Multiply')
            ui.wait_until(lambda: top.blend_mode == BlendMode.MULTIPLY,
                          message="The list didn't set the blend mode")
            assert _shown(ui, studio, 100, 100)[:3] == (0, 0, 0), \
                "Multiply didn't blend blue over red"

        with ui.feature(f'{F}/Layers/context menu'):
            S.right_click(ui, *_cell(ui, studio, 0))
            ui.wait_until(lambda: _popup() is not None,
                          message="Right-clicking didn't show a menu")
            _choose(ui, 'Lock Layer')
            ui.wait_until(lambda: top.locked,
                          message="The menu didn't act on the layer")


# ---------- history ----------
def test_history(main, ui):
    with _studio(main, ui) as studio:
        with ui.feature(f'{F}/History'):
            layer = _active(ui, studio)
            _drag(ui, studio, (50, 75), (150, 75))
            ui.wait_until(lambda: len(studio.doc.history.states) == 2)
            lst = studio.history_panel.list

            def first_row():
                point = lst.viewport().mapToGlobal(
                    lst.visualItemRect(lst.item(0)).center())
                return point.x(), point.y()
            ui.click_coords(*ui.run_on_main(first_row))
            ui.wait_until(lambda: studio.doc.history.index == 0,
                          message="Clicking a step didn't return to it")
            assert _px(ui, layer, 100, 75) == RED


# ---------- run workflow ----------
class _Runner:
    """Stands in for ``run_entity_workflow_on_file``, answering with
    ``result``."""

    def __init__(self, result):
        self.result = result
        self.calls = []

    def __call__(self, parent, entity_uuid, filepath, on_result,
                 entity_table='entities'):
        self.calls.append(dict(uuid=entity_uuid, filepath=filepath))
        on_result(self.result)


@contextmanager
def _recent_workflow():
    """A finished studio run of an agent, so it lists as recent. Yields
    the agent's ``(uuid, name)``."""
    uuid, name = sql.get_results(
        "SELECT uuid, name FROM entities WHERE kind = 'AGENT' "
        "ORDER BY id LIMIT 1")[0]
    sql.execute("INSERT INTO contexts (kind, config) VALUES ('STUDIO', ?)",
                (json.dumps({'linked_id': f'entities.{uuid}'}),))
    context_id = sql.get_scalar("SELECT MAX(id) FROM contexts")
    try:
        yield uuid, name
    finally:
        sql.execute("DELETE FROM contexts WHERE id = ?", (context_id,))


def test_run_workflow(main, ui):
    with _studio(main, ui) as studio, _recent_workflow() as (uuid, name):
        runner = _Runner(S.make_image(studio.tmp, 'result.png', (40, 30),
                                      BLUE))
        with S.patched(workflow_popup, 'run_entity_workflow_on_file',
                       runner), ui.feature(f'{F}/Run Workflow'):
            layer = _active(ui, studio)
            S.open_menubar(ui, studio.menu, 'Layer')
            _wait_popup(ui, 'Layer')
            S.hover(ui, 'Run Workflow')
            S.choose(ui, name)
            ui.wait_until(lambda: runner.calls, message="Nothing was run")
            call = runner.calls[-1]
            assert call['uuid'] == uuid
            with Image.open(call['filepath']) as img:
                assert img.convert('RGBA').getpixel((5, 5)) == RED, \
                    "The workflow wasn't given the layer's image"
            os.remove(call['filepath'])
            ui.wait_until(lambda: (layer.width, layer.height) == (40, 30),
                          message="The result didn't replace the layer")
            assert _px(ui, layer, 5, 5) == BLUE
