import json
import os
import tempfile
import weakref
from functools import partial

import numpy as np
from PIL import Image

from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog,
    QFontComboBox, QGraphicsItem, QGraphicsScene, QGraphicsView, QGridLayout, QLabel,
    QLineEdit, QListWidget, QMessageBox, QPlainTextEdit, QPushButton, QSlider, QSpinBox,
    QSplitter, QTextEdit, QToolButton, QTreeWidget, QTreeWidgetItem, QAbstractItemView,
    QColorDialog, QWidget, QHeaderView)
from PySide6.QtCore import QEvent, QKeyCombination, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QFont, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QTransform)

from gui import system
from gui.gui_utils.custom_menu import CustomMenu
from gui.gui_utils.library_dialog import LibraryDialog
from gui.gui_utils.layouts import CVBoxLayout, CHBoxLayout
from plugins.studio.gui_utils.image_dialogs import AnchorGrid, CurvesWidget, FieldsDialog, Histogram
from plugins.studio.gui_utils.image_document import (
    MAX_PIXELS, BlendMode, Document, Layer, array_to_qimage, blend_mode_named, load_image, mask_bounds,
    mask_outline, project_layer_dir, qimage_to_array, region_slices, rgba)
from plugins.studio.tools.image.base import CanvasTool, ToolEvent, draw_ants
from plugins.studio.utils import image_ops as ops
from utils import sql
from utils.helpers import block_signals, display_message, get_text, set_module_type

# Toolbar order. Tools sharing a shortcut form a group, cycled with Shift+key.
TOOL_ORDER = [
    'move', 'rect_marquee', 'ellipse_marquee', 'lasso', 'polygonal_lasso', 'magic_wand', 'crop',
    'eyedropper', 'brush', 'clone_stamp', 'eraser', 'gradient', 'fill', 'blur', 'sharpen',
    'dodge', 'burn', 'text', 'rectangle', 'ellipse', 'line', 'hand', 'zoom',
]
ZOOM_LEVELS = [0.01, 0.02, 0.03, 0.05, 1 / 12, 0.125, 1 / 6, 0.25, 1 / 3, 0.5, 2 / 3,
               1, 2, 3, 4, 5, 6, 8, 12, 16, 24, 32]
BRUSH_SIZE_STEPS = [(10, 1), (100, 10), (200, 25), (500, 50), (1000, 100)]
SYMBOL_KEYS = {Qt.Key_Plus: Qt.Key_Equal, Qt.Key_Underscore: Qt.Key_Minus,
               Qt.Key_BraceLeft: Qt.Key_BracketLeft, Qt.Key_BraceRight: Qt.Key_BracketRight,
               Qt.Key_Question: Qt.Key_Slash, Qt.Key_Less: Qt.Key_Comma, Qt.Key_Greater: Qt.Key_Period}
IMAGE_FILTER = "Image Files (*.png *.jpg *.jpeg *.bmp *.gif *.tiff *.webp *.svg)"
PROJECT_FILTER = "Image Studio Project (*.isp)"
SWATCHES = ['#000000', '#404040', '#808080', '#c0c0c0', '#ffffff', '#ff0000', '#ff8000', '#ffff00',
            '#80ff00', '#00ff00', '#00ff80', '#00ffff', '#0080ff', '#0000ff', '#8000ff', '#ff00ff',
            '#ff0080', '#800000', '#808000', '#008000', '#008080', '#000080', '#800080', '#804000']


def key_name(modifiers, key) -> str:
    """Canonical text of a key combination, unshifting symbols like '+'."""
    key = SYMBOL_KEYS.get(Qt.Key(key), Qt.Key(key))
    modifiers = Qt.KeyboardModifier(modifiers) & ~Qt.KeypadModifier
    return QKeySequence(QKeyCombination(modifiers, key)).toString()


def keys_name(keys: str) -> str:
    combination = QKeySequence(keys)[0]
    return key_name(combination.keyboardModifiers(), combination.key())


def icon_button(text: str, target, tooltip: str = '') -> QPushButton:
    """Small text button styled as an icon button."""
    btn = QPushButton(text)
    btn.setToolTip(tooltip)
    btn.setProperty('class', 'icon-button')
    btn.setFocusPolicy(Qt.NoFocus)
    btn.clicked.connect(lambda: target())
    return btn


@set_module_type('Studios')
class ImageStudio(QWidget):
    """
    Layer-based image editor modelled on Photoshop: tools on the left, their
    options across the top, the canvas, and Color, Layers and History panels
    on the right. Tools are `Image_tools` modules. Every edit is a step in
    the document's history.
    """

    associated_extensions = ['png', 'jpg', 'jpeg', 'bmp', 'gif', 'tiff', 'webp', 'svg', 'isp']
    modified = Signal()

    def __init__(self, parent=None, full_screen=True):
        super().__init__(parent)
        self.full_screen = full_screen
        self.doc = Document()
        self.tool_values = {}
        self.tools = {}
        self.tool = None
        self.tool_name = None
        self.previous_tool = 'move'
        self.group_last = {}
        self.switching = False
        self.clipboard = None
        self.last_filter = None

        self.layout = CVBoxLayout(self)
        self.menu = self.ImageMenu(self)
        self.options_bar = OptionsBar(self)
        self.layout.addWidget(self.menu)
        self.layout.addWidget(self.options_bar)

        self.canvas = ImageCanvas(self)
        self.tools_panel = ToolsPanel(self)
        self.color_panel = ColorPanel(self)
        self.layers_panel = LayersPanel(self)
        self.history_panel = HistoryPanel(self)
        self.right_panel = QSplitter(Qt.Vertical)
        self.right_panel.addWidget(self.color_panel)
        self.right_panel.addWidget(self.layers_panel)
        self.right_panel.addWidget(self.history_panel)
        self.right_panel.setSizes([200, 400, 200])

        main_splitter = QSplitter(Qt.Horizontal)
        main_splitter.addWidget(self.tools_panel)
        main_splitter.addWidget(self.canvas)
        main_splitter.addWidget(self.right_panel)
        main_splitter.setStretchFactor(1, 1)
        main_splitter.setSizes([80, 1200, 280])
        self.layout.addWidget(main_splitter, 1)

        self.status_bar = StatusBar(self)
        self.layout.addWidget(self.status_bar)

        doc = self.doc
        doc.pixels_changed.connect(self.canvas.request_render)
        doc.layers_changed.connect(self.canvas.request_render)
        doc.layers_changed.connect(self.layers_panel.refresh)
        doc.selection_changed.connect(self.canvas.update_selection)
        doc.size_changed.connect(self.on_size_changed)
        doc.colors_changed.connect(self.on_colors_changed)
        doc.history.changed.connect(self.on_history_changed)

        self.set_fullscreen(self.full_screen)
        self.set_tool('brush' if self.tool_class('brush') else self.tool_names()[0])
        self.new_canvas(self.doc.width, self.doc.height)

    # ---------- layout ----------
    def set_fullscreen(self, fullscreen):
        """Show only the canvas, as a read-only preview, or the full editor."""
        self.full_screen = fullscreen
        for widget in (self.menu, self.options_bar, self.tools_panel, self.right_panel, self.status_bar):
            widget.setVisible(not fullscreen)
        self.canvas.set_preview(fullscreen)

    class ImageMenu(CustomMenu):
        """The menu bar: File, Edit, Image, Layer, Select, Filter and View."""

        def __init__(self, parent):
            super().__init__(parent)
            self.schema = [
                {'text': 'File', 'submenu': parent.file_menu},
                {'text': 'Edit', 'submenu': parent.edit_menu},
                {'text': 'Image', 'submenu': parent.image_menu},
                {'text': 'Layer', 'submenu': parent.layer_menu},
                {'text': 'Select', 'submenu': parent.select_menu},
                {'text': 'Filter', 'submenu': parent.filter_menu},
                {'text': 'View', 'submenu': parent.view_menu},
            ]
            self.create_menubar(parent)

    def cmd(self, text, fn, keys=None, enabled=True, commit=True):
        """A menu item running `fn`, labelled with its shortcut."""
        return {
            'text': f'{text}\t{keys}' if keys else text,
            'target': (lambda: self.run(fn)) if commit else (lambda: fn()),
            'keys': keys,
            'enabled': enabled,
        }

    def run(self, fn):
        """Run a command, after committing any pending tool work."""
        if self.canvas.pressing:
            return
        self.commit_tool()
        fn()

    def has_selection(self) -> bool:
        return self.doc.selection is not None

    def file_menu(self):
        return [
            self.cmd('New...', self.new_document, 'Ctrl+N'),
            self.cmd('Open...', lambda: self.open_file(), 'Ctrl+O'),
            self.cmd('Place...', self.layer_from_file),
            {'type': 'separator'},
            self.cmd('Save', self.save_project, 'Ctrl+S'),
            self.cmd('Save As...', self.save_project_as, 'Shift+Ctrl+S'),
            self.cmd('Export As...', self.export_image, 'Alt+Shift+Ctrl+W'),
        ]

    def edit_menu(self):
        history = self.doc.history
        undo, redo = history.undo_label, history.redo_label
        return [
            self.cmd(f'Undo {undo}' if undo else 'Undo', self.undo, 'Ctrl+Z',
                     enabled=bool(undo) or self.tool.pending, commit=False),
            self.cmd(f'Redo {redo}' if redo else 'Redo', self.redo, 'Shift+Ctrl+Z', enabled=bool(redo), commit=False),
            {'type': 'separator'},
            self.cmd('Cut', self.cut, 'Ctrl+X', enabled=self.has_selection()),
            self.cmd('Copy', self.copy, 'Ctrl+C'),
            self.cmd('Copy Merged', lambda: self.copy(merged=True), 'Shift+Ctrl+C'),
            self.cmd('Paste', self.paste, 'Ctrl+V'),
            self.cmd('Clear', self.clear_selection_pixels, enabled=self.has_selection()),
            {'type': 'separator'},
            self.cmd('Fill with Foreground', lambda: self.fill_color(self.doc.fg), 'Alt+Backspace'),
            self.cmd('Fill with Background', lambda: self.fill_color(self.doc.bg), 'Ctrl+Backspace'),
            {'type': 'separator'},
            self.cmd('Free Transform', self.free_transform, 'Ctrl+T'),
            {'text': 'Transform', 'submenu': [
                self.cmd('Flip Horizontal', lambda: self.transform_content('Flip Horizontal', np.fliplr)),
                self.cmd('Flip Vertical', lambda: self.transform_content('Flip Vertical', np.flipud)),
                self.cmd('Rotate 180°', lambda: self.transform_content('Rotate 180°', lambda a: np.rot90(a, 2))),
                self.cmd('Rotate 90° Clockwise',
                         lambda: self.transform_content('Rotate 90° Clockwise', lambda a: np.rot90(a, -1))),
                self.cmd('Rotate 90° Counter Clockwise',
                         lambda: self.transform_content('Rotate 90° Counter Clockwise', lambda a: np.rot90(a, 1))),
            ]},
        ]

    def image_menu(self):
        return [
            {'text': 'Adjustments', 'submenu': [
                self.cmd('Brightness/Contrast...', self.brightness_contrast),
                self.cmd('Levels...', self.levels, 'Ctrl+L'),
                self.cmd('Curves...', self.curves, 'Ctrl+M'),
                self.cmd('Hue/Saturation...', self.hue_saturation, 'Ctrl+U'),
                self.cmd('Color Balance...', self.color_balance, 'Ctrl+B'),
                {'type': 'separator'},
                self.cmd('Desaturate', lambda: self.edit_pixels('Desaturate', ops.desaturate), 'Shift+Ctrl+U'),
                self.cmd('Invert', lambda: self.edit_pixels('Invert', ops.invert), 'Ctrl+I'),
            ]},
            {'type': 'separator'},
            self.cmd('Image Size...', self.image_size, 'Alt+Ctrl+I'),
            self.cmd('Canvas Size...', self.canvas_size, 'Alt+Ctrl+C'),
            {'text': 'Image Rotation', 'submenu': [
                self.cmd('180°', lambda: self.rotate_canvas(2)),
                self.cmd('90° Clockwise', lambda: self.rotate_canvas(-1)),
                self.cmd('90° Counter Clockwise', lambda: self.rotate_canvas(1)),
                {'type': 'separator'},
                self.cmd('Flip Canvas Horizontal', lambda: self.flip_canvas(horizontal=True)),
                self.cmd('Flip Canvas Vertical', lambda: self.flip_canvas(horizontal=False)),
            ]},
            self.cmd('Crop', lambda: self.crop(self.doc.selection_bounds()), enabled=self.has_selection()),
        ]

    def layer_menu(self):
        layer = self.doc.active
        layers = self.doc.layers
        index = layers.index(layer) if layer in layers else -1
        return [
            self.cmd('New Layer', self.add_layer, 'Shift+Ctrl+N'),
            self.cmd('Layer from File...', self.layer_from_file),
            self.cmd('Layer via Copy' if self.has_selection() else 'Duplicate Layer', self.duplicate_layer,
                     'Ctrl+J', enabled=layer is not None),
            self.cmd('Delete Layer', self.delete_layer, enabled=len(layers) > 1),
            self.cmd('Rename Layer...', self.rename_layer, enabled=layer is not None),
            {'type': 'separator'},
            {'text': 'Arrange', 'submenu': [
                self.cmd('Bring to Front', lambda: self.move_layer(len(layers)), 'Shift+Ctrl+]',
                         enabled=0 <= index < len(layers) - 1),
                self.cmd('Bring Forward', lambda: self.move_layer(index + 1), 'Ctrl+]',
                         enabled=0 <= index < len(layers) - 1),
                self.cmd('Send Backward', lambda: self.move_layer(index - 1), 'Ctrl+[', enabled=index > 0),
                self.cmd('Send to Back', lambda: self.move_layer(0), 'Shift+Ctrl+[', enabled=index > 0),
            ]},
            {'type': 'separator'},
            self.cmd('Show Layer' if layer and not layer.visible else 'Hide Layer',
                     lambda: self.toggle_layer_visibility(self.doc.active), 'Ctrl+,', enabled=layer is not None),
            self.cmd('Unlock Layer' if layer and layer.locked else 'Lock Layer',
                     lambda: self.toggle_layer_lock(self.doc.active), 'Ctrl+/', enabled=layer is not None),
            {'type': 'separator'},
            self.cmd('Merge Down', self.merge_down, 'Ctrl+E', enabled=index > 0),
            self.cmd('Merge Visible', self.merge_visible, 'Shift+Ctrl+E',
                     enabled=sum(layer.visible for layer in layers) > 1),
            self.cmd('Flatten Image', self.flatten_image),
            {'type': 'separator'},
            {'text': 'Run Workflow', 'submenu': self.workflow_menu_schema},
        ]

    def select_menu(self):
        return [
            self.cmd('All', self.select_all, 'Ctrl+A'),
            self.cmd('Deselect', self.deselect, 'Ctrl+D', enabled=self.has_selection()),
            self.cmd('Reselect', self.reselect, 'Shift+Ctrl+D', enabled=self.doc.last_selection is not None),
            self.cmd('Inverse', self.invert_selection, 'Shift+Ctrl+I', enabled=self.has_selection()),
            {'type': 'separator'},
            self.cmd('Feather...', self.feather_selection, 'Shift+F6', enabled=self.has_selection()),
            self.cmd('Load Layer Transparency', lambda: self.select_layer_pixels(self.doc.active),
                     enabled=self.doc.active is not None),
        ]

    def filter_menu(self):
        last = self.last_filter
        return [
            self.cmd(f'Last Filter ({last[0]})' if last else 'Last Filter', self.repeat_filter, 'Ctrl+F',
                     enabled=last is not None),
            {'type': 'separator'},
            {'text': 'Blur', 'submenu': [
                self.cmd('Blur', lambda: self.edit_pixels('Blur', partial(ops.gaussian_blur, radius=1))),
                self.cmd('Gaussian Blur...', self.gaussian_blur),
            ]},
            {'text': 'Sharpen', 'submenu': [
                self.cmd('Sharpen', lambda: self.edit_pixels(
                    'Sharpen', partial(ops.unsharp_mask, amount=60, radius=1, threshold=0))),
                self.cmd('Unsharp Mask...', self.unsharp_mask),
            ]},
            {'text': 'Noise', 'submenu': [
                self.cmd('Add Noise...', self.add_noise),
            ]},
        ]

    def view_menu(self):
        canvas = self.canvas
        return [
            self.cmd('Zoom In', lambda: canvas.zoom_step(1), 'Ctrl++', commit=False),
            self.cmd('Zoom Out', lambda: canvas.zoom_step(-1), 'Ctrl+-', commit=False),
            self.cmd('Fit on Screen', canvas.zoom_fit, 'Ctrl+0', commit=False),
            self.cmd('100%', canvas.zoom_actual, 'Ctrl+1', commit=False),
        ]

    # ---------- keyboard ----------
    def keyPressEvent(self, event):
        if self.handle_shortcut(event):
            event.accept()
        else:
            super().keyPressEvent(event)

    @staticmethod
    def typing() -> bool:
        """Whether the focus is in a text field, where keys are typed."""
        widget = QApplication.focusWidget()
        return isinstance(widget, (QLineEdit, QAbstractSpinBox, QTextEdit, QPlainTextEdit)) or \
            (isinstance(widget, QComboBox) and widget.isEditable())

    def handle_shortcut(self, event) -> bool:
        """Run the menu command or tool shortcut for a key press. Returns
        whether one ran. Nothing runs while typing or in the preview."""
        if self.full_screen or self.typing() or event.key() in (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt):
            return False
        name = key_name(event.modifiers(), event.key())
        command = self.shortcut_command(name)
        if command is None and event.modifiers() & Qt.ShiftModifier:
            command = self.shortcut_command(key_name(event.modifiers() & ~Qt.ShiftModifier, event.key()))
        if command is None:
            return False
        command()
        return True

    def shortcut_command(self, name: str):
        for item in self.menu_items():
            if item.get('keys') and keys_name(item['keys']) == name:
                enabled = item.get('enabled', True)
                return item['target'] if (enabled() if callable(enabled) else enabled) else (lambda: None)
        return self.key_commands().get(name)

    def menu_items(self):
        """Every menu item with a shortcut, through the submenus."""
        stack = [entry['submenu']() for entry in self.menu.schema]
        while stack:
            for item in stack.pop():
                if isinstance(item.get('submenu'), list):
                    stack.append(item['submenu'])
                elif item.get('keys'):
                    yield item

    def key_commands(self) -> dict:
        """Single-key shortcuts: tools, colours and brush settings."""
        commands = {
            'X': self.doc.swap_colors,
            'D': self.doc.reset_colors,
            '[': lambda: self.step_brush_size(-1),
            ']': lambda: self.step_brush_size(1),
            'Shift+[': lambda: self.step_option('hardness', -25),
            'Shift+]': lambda: self.step_option('hardness', 25),
            'Del': lambda: self.run(self.delete_key),
            'Backspace': lambda: self.run(self.delete_key),
        }
        for digit in range(10):
            commands[str(digit)] = partial(self.set_opacity_key, digit)
        for letter in {self.tool_class(name).shortcut for name in self.tool_names()} - {''}:
            commands[letter] = partial(self.select_tool_group, letter, False)
            commands[f'Shift+{letter}'] = partial(self.select_tool_group, letter, True)
        return commands

    # ---------- tools ----------
    @staticmethod
    def tool_class(name):
        return system.manager.modules.get_module_class('Image_tools', name)

    def tool_names(self):
        return [name for name in TOOL_ORDER if self.tool_class(name)]

    def get_tool(self, name):
        tool_class = self.tool_class(name)
        if tool_class is None:
            return None
        tool = self.tools.get(name)
        if type(tool) is not tool_class:
            tool = self.tools[name] = tool_class(self.canvas)
        return tool

    def set_tool(self, name: str):
        if name == self.tool_name or self.canvas.pressing:
            return
        tool = self.get_tool(name)
        if tool is None:
            return
        if self.tool is not None:
            self.switching = True
            try:
                self.tool.on_deactivate()
            finally:
                self.switching = False
        if name == 'transform':
            self.previous_tool = self.tool_name or 'move'
        self.tool, self.tool_name = tool, name
        letter = tool.shortcut
        if letter:
            self.group_last[letter] = name
        self.tools_panel.select(name)
        self.options_bar.build(tool)
        self.canvas.update_cursor()
        self.canvas.viewport().update()
        tool.on_activate()

    def select_tool_group(self, letter: str, cycle: bool):
        group = [name for name in self.tool_names() if self.tool_class(name).shortcut == letter]
        if cycle and self.tool_name in group:
            self.set_tool(group[(group.index(self.tool_name) + 1) % len(group)])
        elif self.tool_name not in group:
            self.set_tool(self.group_last.get(letter, group[0]))

    def tool_option(self, tool, key):
        values = self.tool_values.setdefault(type(tool).__name__, {})
        if key not in values:
            values[key] = next((o['default'] for o in tool.options if o['key'] == key), None)
        return values[key]

    def set_tool_option(self, key, value):
        self.tool_values.setdefault(type(self.tool).__name__, {})[key] = value
        self.options_bar.set_value(key, value)
        self.tool.on_option_changed(key)
        self.canvas.update_cursor()

    def refresh_options(self):
        self.options_bar.build(self.tool)

    def step_option(self, key, step):
        option = next((o for o in self.tool.options if o['key'] == key), None)
        if option:
            value = self.tool_option(self.tool, key) + step
            self.set_tool_option(key, max(option['min'], min(option['max'], value)))

    def step_brush_size(self, direction: int):
        if not any(o['key'] == 'size' for o in self.tool.options):
            return
        size = self.tool_option(self.tool, 'size')
        step = next((s for limit, s in BRUSH_SIZE_STEPS if (size < limit if direction > 0 else size <= limit)), 100)
        self.step_option('size', direction * step)

    def set_opacity_key(self, digit: int):
        if any(o['key'] == 'opacity' for o in self.tool.options):
            self.set_tool_option('opacity', digit * 10 or 100)

    def commit_tool(self):
        if self.tool is not None and self.tool.pending:
            self.tool.finish(commit=True)

    def cancel_tool(self):
        if self.tool is not None and self.tool.pending:
            self.tool.finish(commit=False)

    def free_transform(self):
        self.set_tool('transform')

    def end_transform(self):
        if self.tool_name == 'transform' and not self.switching:
            self.set_tool(self.previous_tool)

    def editable_layer(self):
        """The active layer if its pixels can be edited, else None with a
        message saying why."""
        layer = self.doc.active
        if layer is None:
            message = 'No layer is selected'
        elif layer.locked:
            message = f'"{layer.name}" is locked'
        elif not layer.visible:
            message = f'"{layer.name}" is hidden'
        else:
            return layer
        self.show_status(message)
        return None

    def show_status(self, message: str):
        self.status_bar.show_message(message)

    # ---------- document events ----------
    def on_size_changed(self):
        self.canvas.setup()
        self.status_bar.update_info()

    def on_colors_changed(self):
        self.tools_panel.swatches.update()
        self.color_panel.refresh()
        self.tool.on_colors_changed()

    def on_history_changed(self):
        self.history_panel.refresh()
        self.layers_panel.refresh()
        self.status_bar.update_info()
        if self.doc.history.dirty:
            self.modified.emit()

    # ---------- history ----------
    def undo(self):
        if self.canvas.pressing:
            return
        if self.tool.pending:
            self.cancel_tool()
            return
        self.doc.history.undo()

    def redo(self):
        if not self.canvas.pressing:
            self.cancel_tool()
            self.doc.history.redo()

    def history_jump(self, index: int):
        if not self.canvas.pressing:
            self.cancel_tool()
            self.doc.history.jump(index)

    # ---------- files ----------
    def confirm_discard(self) -> bool:
        if not self.doc.history.dirty:
            return True
        return QMessageBox.question(
            self, "Unsaved Changes", "Discard the unsaved changes to this image?",
            QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes

    def new_canvas(self, width: int, height: int, background=(255, 255, 255, 255), label='New'):
        self.doc.path = None
        self.doc.reset(width, height, [Layer.blank('Background', width, height, background)], label)
        self.status_bar.set_title('Untitled')

    def new_document(self):
        """Ask for a size and background, then start a new document."""
        if not self.confirm_discard():
            return
        dialog = FieldsDialog(self, 'New Document', [
            {'key': 'width', 'text': 'Width', 'type': 'int', 'default': self.doc.width, 'min': 1,
             'max': 20000, 'suffix': ' px', 'slider': False},
            {'key': 'height', 'text': 'Height', 'type': 'int', 'default': self.doc.height, 'min': 1,
             'max': 20000, 'suffix': ' px', 'slider': False},
            {'key': 'background', 'text': 'Background', 'type': 'choice', 'default': 'White',
             'choices': ['White', 'Background Color', 'Transparent']},
        ])

        def create():
            values = dialog.values()
            if values['width'] * values['height'] > MAX_PIXELS:
                display_message(f"Images are limited to {MAX_PIXELS // 1_000_000} megapixels", "New Document")
                return
            background = {'White': (255, 255, 255, 255), 'Transparent': (0, 0, 0, 0)}.get(
                values['background'], rgba(self.doc.bg))
            self.new_canvas(values['width'], values['height'], background)
            self.canvas.zoom_fit()
        dialog.accepted.connect(create)
        dialog.open()

    def open_file(self, filepath: str = None):
        """Open an image or project file as a new document."""
        if not filepath:
            if not self.confirm_discard():
                return
            filepath, _ = QFileDialog.getOpenFileName(
                self, "Open", "", f"{IMAGE_FILTER};;{PROJECT_FILTER};;All Files (*)")
        if not filepath or not os.path.exists(filepath):
            return
        try:
            if filepath.lower().endswith('.isp'):
                self.load_project(filepath)
            else:
                image, downscaled = load_image(filepath)
                self.doc.path = None
                self.doc.reset(image.width, image.height, [Layer.from_image('Background', image)], 'Open')
                if downscaled:
                    self.show_status(f"The image was downscaled to {image.width} x {image.height} px")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to open image: {e}")
            return
        self.status_bar.set_title(os.path.basename(filepath))
        self.canvas.zoom_fit()

    def load_project(self, filepath: str):
        with open(filepath, encoding='utf-8') as f:
            data = json.load(f)
        folder = os.path.dirname(filepath)
        layers = []
        for entry in data['layers']:
            path = entry['image_path']
            with Image.open(path if os.path.isabs(path) else os.path.join(folder, path)) as image:
                layer = Layer.from_image(entry['name'], image)
            layer.visible = entry.get('visible', True)
            layer.opacity = entry.get('opacity', 1.0)
            layer.locked = entry.get('locked', False)
            layer.blend_mode = blend_mode_named(entry.get('blend_mode', 'Normal'))
            layer.x, layer.y = entry.get('x', 0), entry.get('y', 0)
            layers.append(layer)
        if not layers:
            raise ValueError('The project has no layers')
        self.doc.reset(data['width'], data['height'], layers, 'Open')
        active = data.get('active')
        if isinstance(active, int) and 0 <= active < len(layers):
            self.doc.set_active(layers[active])
        self.doc.path = filepath

    def import_files(self, paths):
        """Add dropped files as layers, or open a dropped project."""
        projects = [p for p in paths if p.lower().endswith('.isp')]
        if projects:
            if self.confirm_discard():
                self.open_file(projects[0])
            return
        added = False
        for path in paths:
            try:
                image, _ = load_image(path)
            except Exception:
                self.show_status(f"Can't open {os.path.basename(path)}")
                continue
            self.place_layer(Layer.from_image(os.path.basename(path), image))
            added = True
        if added:
            self.doc.history.push('Place')

    def place_layer(self, layer: Layer, center=None):
        center = center or QPointF(self.doc.width / 2, self.doc.height / 2)
        layer.x = int(center.x() - layer.width / 2)
        layer.y = int(center.y() - layer.height / 2)
        self.doc.add_layer(layer)

    def save_project(self):
        if self.doc.path:
            self.write_project(self.doc.path)
        else:
            self.save_project_as()

    def save_project_as(self):
        filepath, _ = QFileDialog.getSaveFileName(self, "Save As", "", f"{PROJECT_FILTER};;All Files (*)")
        if not filepath:
            return
        if not filepath.lower().endswith('.isp'):
            filepath += '.isp'
        self.write_project(filepath)

    def write_project(self, filepath: str):
        """Write the project file, with each layer as a PNG in a folder beside it."""
        try:
            layers_dir = project_layer_dir(filepath)
            os.makedirs(layers_dir, exist_ok=True)
            layers_data = []
            for i, layer in enumerate(self.doc.layers):
                relative = os.path.join(os.path.basename(layers_dir), f"layer_{i}.png")
                layer.image.save(os.path.join(os.path.dirname(filepath), relative), 'PNG')
                layers_data.append({
                    'name': layer.name,
                    'image_path': relative,
                    'visible': layer.visible,
                    'opacity': layer.opacity,
                    'locked': layer.locked,
                    'blend_mode': layer.blend_mode.value,
                    'x': layer.x,
                    'y': layer.y,
                })
            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump({
                    'width': self.doc.width,
                    'height': self.doc.height,
                    'active': self.doc.layers.index(self.doc.active) if self.doc.active else None,
                    'layers': layers_data,
                }, f, indent=2)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to save project: {e}")
            return
        self.doc.path = filepath
        self.doc.history.mark_saved()
        self.status_bar.set_title(os.path.basename(filepath))
        self.show_status(f"Saved {os.path.basename(filepath)}")

    def export_image(self):
        """Save the visible layers as one image. JPEG and BMP are flattened
        on white, other formats keep transparency."""
        filepath, _ = QFileDialog.getSaveFileName(
            self, "Export As", "", "PNG (*.png);;JPEG (*.jpg *.jpeg);;WebP (*.webp);;BMP (*.bmp);;All Files (*)")
        if not filepath:
            return
        if not os.path.splitext(filepath)[1]:
            filepath += '.png'
        try:
            opaque = filepath.lower().endswith(('.jpg', '.jpeg', '.bmp'))
            pixels = self.doc.composite_array(background=QColor(255, 255, 255) if opaque else Qt.transparent)
            image = Image.fromarray(pixels, 'RGBA')
            if opaque:
                image = image.convert('RGB')
            image.save(filepath, quality=92) if opaque else image.save(filepath)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to export image: {e}")
            return
        self.show_status(f"Exported {os.path.basename(filepath)}")

    # ---------- colours ----------
    def choose_foreground_color(self):
        color = QColorDialog.getColor(self.doc.fg, self, "Color Picker (Foreground Color)")
        if color.isValid():
            self.doc.set_fg(color)

    def choose_background_color(self):
        color = QColorDialog.getColor(self.doc.bg, self, "Color Picker (Background Color)")
        if color.isValid():
            self.doc.set_bg(color)

    # ---------- selection ----------
    def set_selection(self, mask, mode: str = 'replace', label: str = 'Selection'):
        before = self.doc.selection
        self.doc.set_selection(mask, mode)
        if self.doc.selection is not before:
            self.doc.history.push(label)

    def select_all(self):
        self.set_selection(np.full((self.doc.height, self.doc.width), 255, np.uint8), label='Select All')

    def deselect(self):
        self.set_selection(None, label='Deselect')

    def reselect(self):
        if self.doc.last_selection is not None:
            self.set_selection(self.doc.last_selection, label='Reselect')

    def invert_selection(self):
        if self.doc.selection is not None:
            self.set_selection(255 - self.doc.selection, label='Inverse')

    def feather_selection(self):
        dialog = FieldsDialog(self, 'Feather Selection', [
            {'key': 'radius', 'text': 'Feather Radius', 'type': 'float', 'default': 5, 'min': 0.1,
             'max': 250, 'decimals': 1, 'suffix': ' px'},
        ])

        def apply():
            if self.doc.selection is not None:
                self.set_selection(ops.feather(self.doc.selection, dialog.values()['radius']), label='Feather')
        dialog.accepted.connect(apply)
        dialog.open()

    def select_layer_pixels(self, layer):
        if layer is not None:
            self.set_selection(self.doc.layer_on_canvas(layer)[..., 3].copy(), label='Load Selection')

    # ---------- pixel commands ----------
    def edit_pixels(self, label: str, fn):
        """Replace the active layer's pixels with `fn(pixels)`, within the
        selection, as one history step."""
        layer = self.editable_layer()
        if layer is None:
            return
        layer.pixels = ops.mix(layer.pixels, fn(layer.pixels), self.doc.layer_selection_alpha(layer))
        self.doc.changed(layer.rect)
        self.doc.history.push(label)

    def adjust(self, label: str, fields: list, fn, filter_=False):
        """Open a dialog of `fields` previewing `fn(pixels, **values)` on the
        active layer, applying it on OK and restoring the layer on Cancel."""
        layer = self.editable_layer()
        if layer is None:
            return
        base = layer.pixels
        alpha = self.doc.layer_selection_alpha(layer)
        doc = self.doc

        def preview(values):
            layer.pixels = base if values is None else ops.mix(base, fn(base, **values), alpha)
            doc.changed(layer.rect)

        def apply():
            values = dialog.values()
            preview(values)
            doc.history.push(label)
            if filter_:
                self.last_filter = (label, fn, values)

        def cancel():
            layer.pixels = base
            doc.changed(layer.rect)

        dialog = FieldsDialog(self, label, fields, on_change=preview)
        dialog.accepted.connect(apply)
        dialog.rejected.connect(cancel)
        dialog.open()
        preview(dialog.values())
        return dialog

    def repeat_filter(self):
        if self.last_filter:
            label, fn, values = self.last_filter
            self.edit_pixels(label, lambda pixels: fn(pixels, **values))

    def brightness_contrast(self):
        self.adjust('Brightness/Contrast', [
            {'key': 'brightness', 'text': 'Brightness', 'type': 'int', 'default': 0, 'min': -150, 'max': 150},
            {'key': 'contrast', 'text': 'Contrast', 'type': 'int', 'default': 0, 'min': -50, 'max': 100},
        ], ops.brightness_contrast)

    def hue_saturation(self):
        self.adjust('Hue/Saturation', [
            {'key': 'hue', 'text': 'Hue', 'type': 'int', 'default': 0, 'min': -180, 'max': 180},
            {'key': 'saturation', 'text': 'Saturation', 'type': 'int', 'default': 0, 'min': -100, 'max': 100},
            {'key': 'lightness', 'text': 'Lightness', 'type': 'int', 'default': 0, 'min': -100, 'max': 100},
        ], ops.hue_saturation)

    def levels(self):
        layer = self.editable_layer()
        if layer is None:
            return
        channels = {'RGB': -1, 'Red': 0, 'Green': 1, 'Blue': 2}
        self.adjust('Levels', [
            {'key': 'histogram', 'type': 'widget', 'widget': StaticWidget(Histogram(layer.pixels))},
            {'key': 'channel', 'text': 'Channel', 'type': 'choice', 'choices': list(channels), 'default': 'RGB'},
            {'key': 'in_black', 'text': 'Input Black', 'type': 'int', 'default': 0, 'min': 0, 'max': 253},
            {'key': 'gamma', 'text': 'Gamma', 'type': 'float', 'default': 1.0, 'min': 0.1, 'max': 9.99},
            {'key': 'in_white', 'text': 'Input White', 'type': 'int', 'default': 255, 'min': 2, 'max': 255},
            {'key': 'out_black', 'text': 'Output Black', 'type': 'int', 'default': 0, 'min': 0, 'max': 255},
            {'key': 'out_white', 'text': 'Output White', 'type': 'int', 'default': 255, 'min': 0, 'max': 255},
        ], lambda pixels, channel, **values: ops.levels(pixels, channels[channel], **values))

    def curves(self):
        self.adjust('Curves', [
            {'key': 'channel_points', 'type': 'widget', 'widget': CurvesWidget()},
        ], ops.curves)

    def color_balance(self):
        fields = []
        for tone in ('Shadows', 'Midtones', 'Highlights'):
            fields.append({'type': 'header', 'text': tone, 'key': tone})
            for axis in ('Cyan - Red', 'Magenta - Green', 'Yellow - Blue'):
                fields.append({'key': f'{tone}|{axis}', 'text': axis, 'type': 'int',
                               'default': 0, 'min': -100, 'max': 100})

        def apply_balance(pixels, **values):
            shifts = {}
            for key, value in values.items():
                tone, _ = key.split('|')
                shifts.setdefault(tone.lower(), []).append(value)
            return ops.color_balance(pixels, shifts)
        self.adjust('Color Balance', fields, apply_balance)

    def gaussian_blur(self):
        self.adjust('Gaussian Blur', [
            {'key': 'radius', 'text': 'Radius', 'type': 'float', 'default': 2.0, 'min': 0.1, 'max': 250,
             'decimals': 1, 'suffix': ' px'},
        ], ops.gaussian_blur, filter_=True)

    def unsharp_mask(self):
        self.adjust('Unsharp Mask', [
            {'key': 'amount', 'text': 'Amount', 'type': 'int', 'default': 100, 'min': 1, 'max': 500, 'suffix': '%'},
            {'key': 'radius', 'text': 'Radius', 'type': 'float', 'default': 1.0, 'min': 0.1, 'max': 250,
             'decimals': 1, 'suffix': ' px'},
            {'key': 'threshold', 'text': 'Threshold', 'type': 'int', 'default': 0, 'min': 0, 'max': 255},
        ], ops.unsharp_mask, filter_=True)

    def add_noise(self):
        self.adjust('Add Noise', [
            {'key': 'amount', 'text': 'Amount', 'type': 'float', 'default': 12.5, 'min': 0.1, 'max': 400,
             'decimals': 1, 'suffix': '%'},
            {'key': 'gaussian', 'text': 'Gaussian', 'type': 'bool', 'default': False},
            {'key': 'monochromatic', 'text': 'Monochromatic', 'type': 'bool', 'default': False},
        ], ops.add_noise, filter_=True)

    def paint_document(self, alpha, source, label: str):
        """Paint a document-sized source (a colour or RGBA array) through a
        document-sized alpha onto the active layer, within the selection,
        as one history step."""
        layer = self.editable_layer()
        if layer is None:
            return
        doc = self.doc
        if doc.selection is not None:
            alpha = alpha * (doc.selection / np.float32(255))
        if not alpha.any():
            return
        layer.ensure_rect(doc.rect)
        region = region_slices(doc.rect, layer.x, layer.y)
        pixels = layer.pixels.copy()
        pixels[region] = ops.paint(pixels[region], alpha, source)
        layer.pixels = pixels
        doc.changed(doc.rect)
        doc.history.push(label)

    def fill_color(self, color: QColor):
        self.paint_document(np.ones((self.doc.height, self.doc.width), np.float32), rgba(color), 'Fill')

    def clear_selection_pixels(self, label='Clear'):
        layer = self.editable_layer()
        if layer is None or self.doc.selection is None:
            return
        layer.pixels = ops.erase(layer.pixels, self.doc.layer_selection_alpha(layer))
        self.doc.changed(layer.rect)
        self.doc.history.push(label)

    def delete_key(self):
        """Delete clears the selected pixels, or deletes the layer when
        nothing is selected, as in Photoshop."""
        if self.doc.selection is not None:
            self.clear_selection_pixels()
        else:
            self.delete_layer()

    def copied_pixels(self, merged=False):
        """The selected pixels (or all) of the active layer or the visible
        layers, cropped to the selection, with its rect. None if empty."""
        doc = self.doc
        if merged:
            pixels = doc.composite_array()
        elif doc.active is not None:
            pixels = doc.layer_on_canvas(doc.active)
        else:
            return None, None
        if doc.selection is not None:
            pixels[..., 3] = (pixels[..., 3] * (doc.selection / np.float32(255)) + 0.5).astype(np.uint8)
        rect = mask_bounds(pixels[..., 3])
        if rect is None:
            return None, None
        return np.ascontiguousarray(pixels[region_slices(rect)]), rect

    def copy(self, merged=False):
        pixels, rect = self.copied_pixels(merged)
        if pixels is None:
            self.show_status('The selected area is empty')
            return False
        clipboard = QApplication.clipboard()
        clipboard.setImage(array_to_qimage(pixels).copy())
        # Kept to recognise the clipboard still holds this copy, to paste it exactly and in place
        self.clipboard = (pixels, rect, clipboard.image())
        return True

    def cut(self):
        if self.editable_layer() is not None and self.copy():
            self.clear_selection_pixels('Cut')

    def paste(self):
        """Paste as a new layer, in place when it's what was copied here,
        else centred on the selection or the document."""
        image = QApplication.clipboard().image()
        if image.isNull():
            self.show_status('The clipboard has no image')
            return
        if self.clipboard is not None and image == self.clipboard[2]:
            pixels, rect, _ = self.clipboard
            self.doc.add_layer(Layer(self.unique_layer_name('Layer'), pixels.copy(), rect.x(), rect.y()))
        else:
            bounds = self.doc.selection_bounds()
            layer = Layer(self.unique_layer_name('Layer'), qimage_to_array(image))
            self.place_layer(layer, QRectF(bounds).center() if bounds else None)
        self.doc.history.push('Paste')

    def transform_content(self, label: str, fn):
        """Flip or rotate the active layer, or the selected pixels of it and
        the selection, about their centre."""
        layer = self.editable_layer()
        if layer is None:
            return
        doc = self.doc
        if doc.selection is None:
            bounds = layer.content_bounds()
            if bounds is None:
                return
            layer.pixels = fn(layer.pixels)
            # Keep the content centred where it was
            center, moved = QRectF(bounds).center(), QRectF(layer.content_bounds()).center()
            layer.x += round(center.x() - moved.x())
            layer.y += round(center.y() - moved.y())
        else:
            layer.ensure_rect(doc.rect)
            alpha = doc.layer_selection_alpha(layer)
            content = layer.pixels.copy()
            content[..., 3] = (content[..., 3] * alpha + 0.5).astype(np.uint8)
            bounds = doc.selection_bounds()
            local = bounds.translated(-layer.x, -layer.y)
            piece = np.ascontiguousarray(fn(content[region_slices(local)]))
            mask = np.ascontiguousarray(fn(doc.selection[region_slices(bounds)]))
            center = QRectF(bounds).center()
            target = QRect(round(center.x() - piece.shape[1] / 2), round(center.y() - piece.shape[0] / 2),
                           piece.shape[1], piece.shape[0])
            layer.ensure_rect(target)
            pixels = ops.erase(layer.pixels, doc.layer_selection_alpha(layer))
            region = region_slices(target, layer.x, layer.y)
            pixels[region] = ops.paint(pixels[region], np.ones(piece.shape[:2], np.float32), piece)
            layer.pixels = pixels
            selection = np.zeros_like(doc.selection)
            inside = target.intersected(doc.rect)
            if not inside.isEmpty():
                selection[region_slices(inside)] = mask[region_slices(inside, target.x(), target.y())]
            doc.set_selection(selection)
        doc.changed()
        doc.history.push(label)

    # ---------- document commands ----------
    def crop(self, rect: QRect, delete_pixels: bool = True):
        """Make a document rect the whole canvas."""
        if rect is None or rect.isEmpty():
            return
        doc = self.doc
        for layer in doc.layers:
            layer.x -= rect.x()
            layer.y -= rect.y()
            if delete_pixels:
                inside = layer.rect.intersected(QRect(0, 0, rect.width(), rect.height()))
                if inside.isEmpty():
                    layer.pixels, layer.x, layer.y = np.zeros((1, 1, 4), np.uint8), 0, 0
                else:
                    layer.pixels = layer.pixels[region_slices(inside, layer.x, layer.y)]
                    layer.x, layer.y = inside.x(), inside.y()
        selection = None
        if doc.selection is not None:
            selection = np.zeros((rect.height(), rect.width()), np.uint8)
            inside = rect.intersected(doc.rect)
            if not inside.isEmpty():
                selection[region_slices(inside, rect.x(), rect.y())] = doc.selection[region_slices(inside)]
        doc.width, doc.height = rect.width(), rect.height()
        doc.selection = selection if selection is not None and selection.any() else None
        doc.size_changed.emit()
        doc.selection_changed.emit()
        doc.changed()
        doc.history.push('Crop')

    def image_size(self):
        doc = self.doc
        dialog = FieldsDialog(self, 'Image Size', [
            {'key': 'width', 'text': 'Width', 'type': 'int', 'default': doc.width, 'min': 1, 'max': 30000,
             'suffix': ' px', 'slider': False},
            {'key': 'height', 'text': 'Height', 'type': 'int', 'default': doc.height, 'min': 1, 'max': 30000,
             'suffix': ' px', 'slider': False},
            {'key': 'constrain', 'text': 'Constrain Proportions', 'type': 'bool', 'default': True},
            {'key': 'resample', 'text': 'Resample', 'type': 'choice', 'default': 'Bicubic',
             'choices': ['Bicubic', 'Bilinear', 'Nearest Neighbor']},
        ])
        width, height = dialog.inputs['width'], dialog.inputs['height']

        def keep_ratio(changed, other, ratio):
            if dialog.inputs['constrain'].isChecked():
                with block_signals(other):
                    other.setValue(max(1, round(changed.value() * ratio)))
        width.valueChanged.connect(lambda: keep_ratio(width, height, doc.height / doc.width))
        height.valueChanged.connect(lambda: keep_ratio(height, width, doc.width / doc.height))
        dialog.accepted.connect(lambda: self.resize_image(width.value(), height.value(), dialog.values()['resample']))
        dialog.open()

    def resize_image(self, width: int, height: int, resample: str = 'Bicubic'):
        doc = self.doc
        if (width, height) == (doc.width, doc.height):
            return
        if width * height > MAX_PIXELS:
            display_message(f"Images are limited to {MAX_PIXELS // 1_000_000} megapixels", "Image Size")
            return
        method = {'Bicubic': Image.BICUBIC, 'Bilinear': Image.BILINEAR, 'Nearest Neighbor': Image.NEAREST}[resample]
        sx, sy = width / doc.width, height / doc.height
        for layer in doc.layers:
            size = (max(1, round(layer.width * sx)), max(1, round(layer.height * sy)))
            image = Image.fromarray(layer.pixels, 'RGBA').convert('RGBa').resize(size, method)
            layer.pixels = np.array(image.convert('RGBA'))
            layer.x, layer.y = round(layer.x * sx), round(layer.y * sy)
        if doc.selection is not None:
            doc.selection = np.array(Image.fromarray(doc.selection, 'L').resize((width, height), method))
        doc.width, doc.height = width, height
        doc.size_changed.emit()
        doc.selection_changed.emit()
        doc.changed()
        doc.history.push('Image Size')

    def canvas_size(self):
        doc = self.doc
        anchor = AnchorGrid()
        dialog = FieldsDialog(self, 'Canvas Size', [
            {'key': 'width', 'text': 'Width', 'type': 'int', 'default': doc.width, 'min': 1, 'max': 30000,
             'suffix': ' px', 'slider': False},
            {'key': 'height', 'text': 'Height', 'type': 'int', 'default': doc.height, 'min': 1, 'max': 30000,
             'suffix': ' px', 'slider': False},
            {'key': 'anchor', 'type': 'widget', 'widget': anchor},
        ])
        dialog.accepted.connect(lambda: self.resize_canvas(**dialog.values()))
        dialog.open()

    def resize_canvas(self, width: int, height: int, anchor=(0.5, 0.5)):
        doc = self.doc
        if (width, height) == (doc.width, doc.height):
            return
        dx, dy = round((width - doc.width) * anchor[0]), round((height - doc.height) * anchor[1])
        for layer in doc.layers:
            layer.x += dx
            layer.y += dy
        if doc.selection is not None:
            selection = np.zeros((height, width), np.uint8)
            moved = QRect(dx, dy, doc.width, doc.height)
            inside = moved.intersected(QRect(0, 0, width, height))
            if not inside.isEmpty():
                selection[region_slices(inside)] = doc.selection[region_slices(inside, dx, dy)]
            doc.selection = selection if selection.any() else None
        doc.width, doc.height = width, height
        doc.size_changed.emit()
        doc.selection_changed.emit()
        doc.changed()
        doc.history.push('Canvas Size')

    def rotate_canvas(self, turns: int):
        """Rotate the whole image by quarter turns, counter clockwise."""
        doc = self.doc
        width, height = doc.width, doc.height
        for layer in doc.layers:
            x, y, w, h = layer.x, layer.y, layer.width, layer.height
            layer.pixels = np.rot90(layer.pixels, turns)
            if turns % 4 == 1:
                layer.x, layer.y = y, width - (x + w)
            elif turns % 4 == 3:
                layer.x, layer.y = height - (y + h), x
            else:
                layer.x, layer.y = width - (x + w), height - (y + h)
        if doc.selection is not None:
            doc.selection = np.ascontiguousarray(np.rot90(doc.selection, turns))
        if turns % 2:
            doc.width, doc.height = height, width
        doc.size_changed.emit()
        doc.selection_changed.emit()
        doc.changed()
        doc.history.push({2: 'Rotate Canvas 180°', 3: 'Rotate Canvas 90° CW'}.get(turns % 4, 'Rotate Canvas 90° CCW'))

    def flip_canvas(self, horizontal: bool):
        doc = self.doc
        for layer in doc.layers:
            if horizontal:
                layer.pixels = np.fliplr(layer.pixels)
                layer.x = doc.width - (layer.x + layer.width)
            else:
                layer.pixels = np.flipud(layer.pixels)
                layer.y = doc.height - (layer.y + layer.height)
        if doc.selection is not None:
            doc.selection = np.ascontiguousarray(np.fliplr(doc.selection) if horizontal else np.flipud(doc.selection))
        doc.selection_changed.emit()
        doc.changed()
        doc.history.push('Flip Canvas Horizontal' if horizontal else 'Flip Canvas Vertical')

    # ---------- layers ----------
    def unique_layer_name(self, base: str) -> str:
        names = {layer.name for layer in self.doc.layers}
        number = 1
        while f'{base} {number}' in names:
            number += 1
        return f'{base} {number}'

    def add_layer(self):
        doc = self.doc
        doc.add_layer(Layer.blank(self.unique_layer_name('Layer'), doc.width, doc.height))
        doc.history.push('New Layer')

    def layer_from_file(self):
        filepath, _ = QFileDialog.getOpenFileName(self, "Place", "", f"{IMAGE_FILTER};;All Files (*)")
        if filepath and os.path.exists(filepath):
            try:
                image, _ = load_image(filepath)
            except Exception as e:
                QMessageBox.critical(self, "Error", f"Failed to open image: {e}")
                return
            self.place_layer(Layer.from_image(os.path.basename(filepath), image))
            self.doc.history.push('Place')

    def duplicate_layer(self):
        """Ctrl+J: a new layer of the selected pixels, or a copy of the layer."""
        layer = self.doc.active
        if layer is None:
            return
        if self.doc.selection is not None:
            pixels, rect = self.copied_pixels()
            if pixels is None:
                self.show_status('The selected area is empty')
                return
            self.doc.add_layer(Layer(self.unique_layer_name('Layer'), pixels, rect.x(), rect.y()))
            self.doc.history.push('Layer via Copy')
        else:
            self.doc.add_layer(layer.copy())
            self.doc.history.push('Duplicate Layer')

    def delete_layer(self):
        layer = self.doc.active
        if layer is None:
            return
        if len(self.doc.layers) <= 1:
            self.show_status("The only layer can't be deleted")
            return
        self.doc.remove_layer(layer)
        self.doc.history.push('Delete Layer')

    def rename_layer(self):
        layer = self.doc.active
        if layer is None:
            return
        name, ok = get_text(self, "Rename Layer", "Layer name:", text=layer.name)
        if ok and name:
            self.set_layer_name(layer, name)

    def set_layer_name(self, layer, name: str):
        if name and name != layer.name:
            layer.name = name
            self.doc.layers_changed.emit()
            self.doc.history.push('Rename Layer')

    def move_layer(self, index: int, layer=None):
        """Move a layer (the active one by default) to an index of the stack."""
        doc = self.doc
        layer = layer or doc.active
        if layer is None:
            return
        index = max(0, min(index, len(doc.layers) - 1))
        if doc.layers.index(layer) == index:
            return
        doc.layers.remove(layer)
        doc.layers.insert(index, layer)
        doc.layers_changed.emit()
        doc.history.push('Layer Order')

    def reorder_layers(self, layers: list):
        if layers != self.doc.layers:
            self.doc.layers[:] = layers
            self.doc.layers_changed.emit()
            self.doc.history.push('Layer Order')

    def toggle_layer_visibility(self, layer):
        if layer is not None:
            layer.visible = not layer.visible
            self.doc.layers_changed.emit()
            self.doc.history.push('Show Layer' if layer.visible else 'Hide Layer')

    def toggle_layer_lock(self, layer):
        if layer is not None:
            layer.locked = not layer.locked
            self.doc.layers_changed.emit()
            self.doc.history.push('Lock Layer' if layer.locked else 'Unlock Layer')

    def merge_down(self):
        """Merge the active layer into the one below, keeping content
        outside the canvas."""
        doc = self.doc
        upper = doc.active
        index = doc.layers.index(upper) if upper in doc.layers else 0
        if index == 0:
            self.show_status("The bottom layer can't be merged down")
            return
        lower = doc.layers[index - 1]
        if lower.locked:
            self.show_status(f'"{lower.name}" is locked')
            return
        rect = lower.rect.united(upper.rect)
        base = Layer('', lower.pixels, lower.x, lower.y)
        lower.pixels = qimage_to_array(doc.composite(rect, layers=[base, upper]))
        lower.x, lower.y = rect.x(), rect.y()
        doc.remove_layer(upper)
        doc.set_active(lower)
        doc.changed(rect)
        doc.history.push('Merge Down')

    def merge_visible(self):
        doc = self.doc
        visible = [layer for layer in doc.layers if layer.visible]
        if len(visible) <= 1:
            return
        rect = visible[0].rect
        for layer in visible[1:]:
            rect = rect.united(layer.rect)
        merged = Layer(visible[-1].name, qimage_to_array(doc.composite(rect, layers=visible)), rect.x(), rect.y())
        index = doc.layers.index(visible[0])
        doc.layers[:] = [layer for layer in doc.layers if not layer.visible]
        doc.layers.insert(index, merged)
        doc.active = merged
        doc.layers_changed.emit()
        doc.changed()
        doc.history.push('Merge Visible')

    def flatten_image(self):
        """Flatten the visible layers onto a white Background, discarding
        hidden layers."""
        doc = self.doc
        pixels = doc.composite_array(background=QColor(255, 255, 255))
        doc.layers[:] = [Layer('Background', pixels)]
        doc.active = doc.layers[0]
        doc.layers_changed.emit()
        doc.changed()
        doc.history.push('Flatten Image')

    def set_layer_blend_mode(self, layer, mode: BlendMode):
        if layer.blend_mode != mode:
            layer.blend_mode = mode
            self.doc.changed(layer.rect)
            self.doc.history.push('Blending Change')

    # ---------- workflows ----------
    def workflow_menu_schema(self):
        """Schema for the 'Run Workflow' submenu: library picker + recently used."""
        schema = [
            {'text': 'Choose from library...', 'target': self.choose_workflow_from_library},
        ]

        # Recently used = the entities linked to the latest STUDIO context runs
        recents = sql.get_results("""
            SELECT json_extract(config, '$.linked_id') AS linked
            FROM contexts
            WHERE kind = 'STUDIO'
                AND json_extract(config, '$.linked_id') IS NOT NULL
            GROUP BY linked
            ORDER BY MAX(id) DESC
            LIMIT 8""", return_type='list')
        recent_items = []
        for linked in recents:
            entity_table, _, entity_uuid = linked.partition('.')
            name = sql.get_scalar(
                f"SELECT name FROM `{entity_table}` WHERE uuid = ?", (entity_uuid,)
            )
            if name:
                recent_items.append({
                    'text': name,
                    'target': partial(self.run_workflow_on_layer, entity_uuid, entity_table),
                })
        if recent_items:
            schema.append({'type': 'separator'})
            schema.extend(recent_items)
        return schema

    def choose_workflow_from_library(self):
        """Pick an entity from the library and run it on the current layer."""
        dialog = LibraryDialog(
            parent=self,
            callback=lambda item, link=False: self.run_workflow_on_layer(item.text(1), item.text(3)),
            kind='conversation',
        )
        dialog.open()

    def run_workflow_on_layer(self, entity_uuid: str, entity_table: str = 'entities'):
        """Run an entity workflow on the current layer's image."""
        from plugins.workflows.widgets.workflow_popup import run_entity_workflow_on_file

        layer = self.doc.active
        if not layer:
            return
        if layer.locked:
            display_message("Layer is locked", "Run Workflow")
            return

        fd, input_path = tempfile.mkstemp(prefix='layer_', suffix='.png')
        os.close(fd)
        layer.image.save(input_path, 'PNG')

        run_entity_workflow_on_file(
            parent=self,
            entity_uuid=entity_uuid,
            entity_table=entity_table,
            filepath=input_path,
            on_result=partial(self._replace_layer_image, layer),
        )

    def _replace_layer_image(self, layer: Layer, filepath: str):
        """Replace a layer's pixels in place with the image at filepath."""
        if layer not in self.doc.layers:
            display_message("The layer no longer exists", "Run Workflow")
            return
        try:
            with Image.open(filepath) as img:
                layer.image = img
        except Exception as e:
            display_message(f"Failed to load image: {e}", "Run Workflow")
            return
        self.doc.changed()
        self.doc.history.push('Run Workflow')


class StaticWidget(QWidget):
    """Wraps a display-only widget for a FieldsDialog."""
    changed = Signal()

    def __init__(self, widget: QWidget):
        super().__init__()
        self.layout = CVBoxLayout(self)
        self.layout.addWidget(widget)

    def value(self):
        return None


class CompositeItem(QGraphicsItem):
    """Draws the composited document, only the part that needs repainting."""

    def __init__(self, canvas):
        super().__init__()
        self.canvas = canvas
        self.image = QImage()
        self.setFlag(QGraphicsItem.ItemUsesExtendedStyleOption)

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self.image.width(), self.image.height())

    def paint(self, painter, option, widget=None):
        rect = option.exposedRect.toAlignedRect().intersected(self.image.rect())
        if not rect.isEmpty():
            painter.setRenderHint(QPainter.SmoothPixmapTransform, self.canvas.zoom < 1)
            painter.drawImage(rect, self.image, rect)


class ImageCanvas(QGraphicsView):
    """
    Shows the document and turns pointer and key events into tool events
    in document coordinates. Renders are coalesced to one per frame and
    only recomposite the area that changed.
    """

    def __init__(self, studio: ImageStudio):
        super().__init__()
        self.studio = studio
        self.scene = QGraphicsScene(self)
        self.setScene(self.scene)
        self.composite = CompositeItem(self)
        self.scene.addItem(self.composite)

        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.setResizeAnchor(QGraphicsView.NoAnchor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)

        self.auto_fit = True
        self.preview = False
        self.pressing = False
        self.scene_press = False
        self.panning = None
        self.space_held = False
        self.tablet_pressure = 1.0
        self.tablet_down = False

        self.dirty = QRect()
        self.full_render = True
        self.render_timer = QTimer(self, singleShot=True, interval=16)
        self.render_timer.timeout.connect(self.render)

        self.outline = []
        self.ants_offset = 0
        self.ants_timer = QTimer(self, interval=150)
        self.ants_timer.timeout.connect(self.march_ants)

        checker = QPixmap(16, 16)
        checker.fill(QColor(255, 255, 255))
        painter = QPainter(checker)
        painter.fillRect(0, 0, 8, 8, QColor(204, 204, 204))
        painter.fillRect(8, 8, 8, 8, QColor(204, 204, 204))
        painter.end()
        self.checker = QBrush(checker)

        # Floating "Open in studio" button, shown over the preview
        self.studio_button = QPushButton("Open in studio", self)
        self.studio_button.setObjectName('imageStudioOpenButton')
        self.studio_button.setCursor(Qt.PointingHandCursor)
        self.studio_button.clicked.connect(lambda: self.studio.set_fullscreen(not self.studio.full_screen))
        self.studio_button.hide()

    @property
    def zoom(self) -> float:
        return self.transform().m11()

    def set_preview(self, preview: bool):
        self.preview = preview
        policy = Qt.ScrollBarAlwaysOff if preview else Qt.ScrollBarAlwaysOn
        self.setHorizontalScrollBarPolicy(policy)
        self.setVerticalScrollBarPolicy(policy)
        if not preview:
            self.studio_button.hide()
        self.update_cursor()
        if self.auto_fit:
            self.zoom_fit()

    # ---------- rendering ----------
    def setup(self):
        """Fit a new document size."""
        self.full_render = True
        self.render()
        self.zoom_fit()

    def request_render(self, rect: QRect = None):
        """Recomposite a document rect (or everything) on the next frame."""
        if rect is None or rect.isNull():
            self.full_render = True
        else:
            self.dirty = self.dirty.united(rect)
        if not self.render_timer.isActive():
            self.render_timer.start()

    def render(self):
        doc = self.studio.doc
        item = self.composite
        if self.full_render or item.image.size() != QSize(doc.width, doc.height):
            item.prepareGeometryChange()
            item.image = doc.composite()
            item.update()
        else:
            rect = self.dirty.intersected(doc.rect)
            if not rect.isEmpty():
                painter = QPainter(item.image)
                painter.setClipRect(rect)
                painter.setCompositionMode(QPainter.CompositionMode_Source)
                painter.fillRect(rect, Qt.transparent)
                painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
                doc.paint_layers(painter)
                painter.end()
                item.update(QRectF(rect))
        self.dirty = QRect()
        self.full_render = False

    def update_selection(self):
        selection = self.studio.doc.selection
        self.outline = mask_outline(selection) if selection is not None else []
        if self.outline:
            self.ants_timer.start()
        else:
            self.ants_timer.stop()
        self.viewport().update()

    def march_ants(self):
        self.ants_offset = (self.ants_offset + 1) % 8
        self.viewport().update()

    def drawBackground(self, painter, rect):
        painter.fillRect(rect, QColor(72, 72, 72))
        doc_rect = self.mapFromScene(QRectF(self.studio.doc.rect)).boundingRect()
        painter.save()
        painter.resetTransform()
        painter.fillRect(doc_rect, self.checker)
        painter.restore()

    def drawForeground(self, painter, rect):
        if self.preview:
            return
        painter.setPen(QPen(QColor(0, 0, 0, 120), 0))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(self.studio.doc.rect))
        tool = self.studio.tool
        if self.outline and not tool.hides_selection:
            draw_ants(painter, self.outline, self.ants_offset)
        tool.draw_overlay(painter, self.zoom)

    # ---------- zoom and scroll ----------
    def update_scene_rect(self):
        doc = self.studio.doc
        margin_x = self.viewport().width() / 2 / self.zoom
        margin_y = self.viewport().height() / 2 / self.zoom
        self.scene.setSceneRect(QRectF(-margin_x, -margin_y, doc.width + 2 * margin_x, doc.height + 2 * margin_y))

    def set_zoom(self, zoom: float, anchor: QPointF = None):
        """Zoom keeping the document point under `anchor` (viewport
        coordinates, the centre by default) in place."""
        zoom = max(ZOOM_LEVELS[0], min(zoom, ZOOM_LEVELS[-1]))
        anchor = anchor if anchor is not None else QPointF(self.viewport().rect().center())
        point = self.to_doc(anchor)
        self.setTransform(QTransform.fromScale(zoom, zoom))
        self.update_scene_rect()
        self.pan_by(anchor - self.mapFromScene(point).toPointF())
        self.zoom_changed()

    def zoom_step(self, direction: int, anchor: QPointF = None):
        zoom = self.zoom
        if direction > 0:
            target = next((z for z in ZOOM_LEVELS if z > zoom * 1.001), ZOOM_LEVELS[-1])
        else:
            target = next((z for z in reversed(ZOOM_LEVELS) if z < zoom / 1.001), ZOOM_LEVELS[0])
        self.auto_fit = False
        self.set_zoom(target, anchor)

    def zoom_actual(self):
        self.auto_fit = False
        self.set_zoom(1.0)

    def zoom_fit(self):
        """Fit the whole document in view."""
        self.auto_fit = True
        self.zoom_to_rect(QRectF(self.studio.doc.rect), margin=0 if self.preview else 20)
        self.auto_fit = True

    def zoom_to_rect(self, rect: QRectF, margin: int = 0):
        if rect.width() < 1 or rect.height() < 1:
            return
        self.auto_fit = False
        view = self.viewport().size()
        zoom = min((view.width() - margin) / rect.width(), (view.height() - margin) / rect.height())
        zoom = max(ZOOM_LEVELS[0], min(zoom, ZOOM_LEVELS[-1]))
        self.setTransform(QTransform.fromScale(zoom, zoom))
        self.update_scene_rect()
        self.centerOn(rect.center())
        self.zoom_changed()

    def zoom_changed(self):
        self.studio.status_bar.update_info()
        self.update_cursor()
        self.viewport().update()

    def pan_by(self, delta: QPointF):
        """Move the document by a viewport distance."""
        h, v = self.horizontalScrollBar(), self.verticalScrollBar()
        h.setValue(round(h.value() - delta.x()))
        v.setValue(round(v.value() - delta.y()))

    def to_doc(self, view_pos: QPointF) -> QPointF:
        return self.viewportTransform().inverted()[0].map(view_pos)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        hint = self.studio_button.sizeHint()
        self.studio_button.setGeometry(self.width() - hint.width() - 10, 10, hint.width(), hint.height())
        self.studio_button.raise_()
        if self.auto_fit:
            self.zoom_fit()
        else:
            self.update_scene_rect()

    def wheelEvent(self, event):
        """Ctrl or Alt + wheel zooms at the pointer, Shift + wheel scrolls
        sideways."""
        delta = event.angleDelta().y() or event.angleDelta().x()
        if event.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            if delta:
                self.zoom_step(1 if delta > 0 else -1, event.position())
            event.accept()
        elif event.modifiers() & Qt.ShiftModifier:
            self.pan_by(QPointF(delta / 2, 0))
            event.accept()
        else:
            super().wheelEvent(event)

    # ---------- pointer ----------
    def update_cursor(self):
        if self.preview:
            self.viewport().setCursor(Qt.ArrowCursor)
        elif self.space_held or self.panning is not None:
            self.viewport().setCursor(Qt.ClosedHandCursor if self.panning is not None else Qt.OpenHandCursor)
        elif self.studio.tool is not None:
            self.viewport().setCursor(self.studio.tool.get_cursor())

    def tool_event(self, event) -> ToolEvent:
        pressure = self.tablet_pressure if self.tablet_down and event.source() != Qt.MouseEventNotSynthesized \
            else 1.0
        return ToolEvent(self.to_doc(event.position()), event.position(), event.button(),
                         event.modifiers(), pressure)

    def viewportEvent(self, event):
        """Note the pen pressure of tablet events, letting Qt turn them
        into mouse events."""
        if event.type() in (QEvent.TabletPress, QEvent.TabletMove, QEvent.TabletRelease):
            self.tablet_pressure = max(event.pressure(), 0.01)
            self.tablet_down = event.type() != QEvent.TabletRelease
            event.ignore()
            return False
        return super().viewportEvent(event)

    def mousePressEvent(self, event):
        if self.preview:
            return
        self.setFocus()
        tool = self.studio.tool
        if self.pressing:
            self.end_press(event)
        if tool.passes_to_scene(event):
            self.scene_press = True
            super().mousePressEvent(event)
            return
        if event.button() == Qt.MiddleButton or (event.button() == Qt.LeftButton and self.space_held):
            self.panning = event.position()
            self.update_cursor()
            return
        if event.button() != Qt.LeftButton:
            return
        self.pressing = True
        tool.on_press(self.tool_event(event))

    def mouseMoveEvent(self, event):
        if self.preview:
            return
        if self.panning is not None:
            self.pan_by(event.position() - self.panning)
            self.panning = event.position()
            return
        if self.scene_press:
            super().mouseMoveEvent(event)
            return
        tool_event = self.tool_event(event)
        self.studio.status_bar.show_position(tool_event.pos)
        if self.pressing:
            self.studio.tool.on_move(tool_event)
        else:
            self.studio.tool.on_hover(tool_event)

    def mouseReleaseEvent(self, event):
        if self.panning is not None:
            self.panning = None
            self.update_cursor()
            return
        if self.scene_press:
            self.scene_press = False
            super().mouseReleaseEvent(event)
            return
        if self.pressing and event.button() == Qt.LeftButton:
            self.end_press(event)

    def end_press(self, event):
        self.pressing = False
        self.studio.tool.on_release(self.tool_event(event))

    def mouseDoubleClickEvent(self, event):
        if self.preview:
            return
        tool = self.studio.tool
        if tool.passes_to_scene(event):
            super().mouseDoubleClickEvent(event)
        elif type(tool).on_double_click is not CanvasTool.on_double_click and event.button() == Qt.LeftButton:
            tool.on_double_click(self.tool_event(event))
        else:
            # Tools without a double-click take it as a second press
            self.mousePressEvent(event)

    def focusOutEvent(self, event):
        """Finish a drag the release of which won't arrive."""
        super().focusOutEvent(event)
        if self.pressing and not QApplication.mouseButtons() & Qt.LeftButton:
            self.pressing = False
            self.studio.tool.on_release(None)
        self.space_held = False
        self.panning = None

    def enterEvent(self, event):
        super().enterEvent(event)
        if self.preview:
            self.studio_button.show()
        elif not self.studio.typing() and self.isVisible():
            self.setFocus()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.studio_button.hide()

    # ---------- keys ----------
    def keyPressEvent(self, event):
        tool = self.studio.tool
        if self.preview:
            super().keyPressEvent(event)
        elif tool.on_key(event):
            event.accept()
        elif self.scene.focusItem() is not None:
            super().keyPressEvent(event)
        elif event.key() == Qt.Key_Space:
            if not event.isAutoRepeat() and not self.pressing:
                self.space_held = True
                self.update_cursor()
            event.accept()
        elif self.studio.handle_shortcut(event):
            event.accept()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key_Space and not event.isAutoRepeat() and self.space_held:
            self.space_held = False
            self.update_cursor()
            event.accept()
        else:
            super().keyReleaseEvent(event)

    # ---------- drops ----------
    def dragEnterEvent(self, event):
        if not self.preview and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if not self.preview and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths and not self.preview:
            event.acceptProposedAction()
            self.studio.run(lambda: self.studio.import_files(paths))


class ToolsPanel(QWidget):
    """The toolbar: a grid of tool buttons and the colour swatches."""

    def __init__(self, studio: ImageStudio):
        super().__init__()
        self.studio = studio
        self.buttons = {}
        self.layout = CVBoxLayout(self)
        grid = QGridLayout()
        grid.setSpacing(2)
        group = QButtonGroup(self)
        for index, name in enumerate(studio.tool_names()):
            tool_class = studio.tool_class(name)
            button = QToolButton()
            button.setText(tool_class.icon)
            shortcut = f' ({tool_class.shortcut})' if tool_class.shortcut else ''
            button.setToolTip(f'{tool_class.display_name} Tool{shortcut}')
            button.setCheckable(True)
            button.setFixedSize(34, 34)
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(partial(studio.set_tool, name))
            group.addButton(button)
            grid.addWidget(button, index // 2, index % 2)
            self.buttons[name] = button
        self.layout.addLayout(grid)
        self.swatches = ColorSwatches(studio)
        self.layout.addWidget(self.swatches, 0, Qt.AlignHCenter)
        self.layout.addStretch()

    def select(self, name):
        for tool_name, button in self.buttons.items():
            button.setChecked(tool_name == name)


class ColorSwatches(QWidget):
    """Foreground and background squares, with swap (X) and default (D)
    corners. Clicking a square opens the colour picker."""

    def __init__(self, studio: ImageStudio):
        super().__init__()
        self.studio = studio
        self.setFixedSize(60, 60)
        self.setToolTip('Foreground and background colors\nX swaps them, D resets them')

    def squares(self):
        return QRect(4, 4, 32, 32), QRect(22, 22, 32, 32)

    def paintEvent(self, event):
        painter = QPainter(self)
        fg_rect, bg_rect = self.squares()
        doc = self.studio.doc
        for rect, color in ((bg_rect, doc.bg), (fg_rect, doc.fg)):
            painter.fillRect(rect, color)
            painter.setPen(QPen(QColor(0, 0, 0), 1))
            painter.drawRect(rect.adjusted(0, 0, -1, -1))
            painter.setPen(QPen(QColor(255, 255, 255), 1))
            painter.drawRect(rect.adjusted(1, 1, -2, -2))
        painter.setPen(QPen(self.palette().text().color(), 1))
        painter.drawText(QRect(40, 0, 20, 20), Qt.AlignCenter, '⇄')
        painter.fillRect(QRect(2, 42, 9, 9), QColor(255, 255, 255))
        painter.fillRect(QRect(0, 40, 9, 9), QColor(0, 0, 0))

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        fg_rect, bg_rect = self.squares()
        doc = self.studio.doc
        if QRect(40, 0, 20, 20).contains(pos):
            doc.swap_colors()
        elif QRect(0, 40, 14, 14).contains(pos):
            doc.reset_colors()
        elif fg_rect.contains(pos):
            self.studio.choose_foreground_color()
        elif bg_rect.contains(pos):
            self.studio.choose_background_color()


class OptionsBar(QWidget):
    """Options of the active tool, across the top."""

    def __init__(self, studio: ImageStudio):
        super().__init__()
        self.studio = studio
        self.inputs = {}
        self.layout = CHBoxLayout(self)
        self.layout.setContentsMargins(6, 2, 6, 2)
        self.layout.setSpacing(6)

    def build(self, tool):
        while self.layout.count():
            item = self.layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.inputs = {}
        title = QLabel(f'{tool.icon} {tool.display_name}'.strip())
        title.setProperty('class', 'title')
        self.layout.addWidget(title)
        for option in tool.options:
            self.add_option(tool, option)
        for text, tooltip, callback in tool.option_buttons():
            button = QPushButton(text)
            button.setToolTip(tooltip)
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(lambda checked=False, c=callback: c())
            self.layout.addWidget(button)
        self.layout.addStretch()

    def add_option(self, tool, option):
        key, kind = option['key'], option['type']
        value = self.studio.tool_option(tool, key)
        set_value = partial(self.studio.set_tool_option, key)
        if kind == 'bool':
            widget = QCheckBox(option['text'])
            widget.setChecked(value)
            widget.setFocusPolicy(Qt.NoFocus)
            widget.toggled.connect(set_value)
        else:
            self.layout.addWidget(QLabel(f"{option['text']}:"))
            if kind == 'choice':
                widget = QComboBox()
                widget.addItems(option['choices'])
                widget.setCurrentText(value)
                widget.setFocusPolicy(Qt.NoFocus)
                widget.currentTextChanged.connect(set_value)
            elif kind == 'font':
                widget = QFontComboBox()
                widget.setCurrentFont(QFont(value))
                widget.setMaximumWidth(200)
                widget.currentFontChanged.connect(lambda font: set_value(font.family()))
            else:
                widget = QSpinBox()
                widget.setRange(option['min'], option['max'])
                widget.setValue(value)
                widget.setSuffix(option.get('suffix', ''))
                widget.setKeyboardTracking(False)
                widget.valueChanged.connect(set_value)
        self.layout.addWidget(widget)
        self.inputs[key] = widget

    def set_value(self, key, value):
        widget = self.inputs.get(key)
        if widget is None:
            return
        with block_signals(widget):
            if isinstance(widget, QCheckBox):
                widget.setChecked(value)
            elif isinstance(widget, QFontComboBox):
                widget.setCurrentFont(QFont(value))
            elif isinstance(widget, QComboBox):
                widget.setCurrentText(value)
            else:
                widget.setValue(value)


class LayerTree(QTreeWidget):
    """The layers list, top layer first, reordered by dragging."""
    reordered = Signal()

    def dropEvent(self, event):
        super().dropEvent(event)
        self.reordered.emit()


class LayersPanel(QWidget):
    """The Layers panel: blend mode and opacity of the active layer, the
    layers with visibility, thumbnail, name and lock, and layer buttons.
    Click the eye or lock to toggle them, double-click a name to rename
    the layer, Ctrl+click a layer to select its pixels and drag to reorder."""
    EYE, NAME, LOCK = range(3)

    def __init__(self, studio: ImageStudio):
        super().__init__()
        self.studio = studio
        self.thumbnails = {}
        self.layout = CVBoxLayout(self)
        self.layout.addWidget(QLabel('Layers'))

        controls = CHBoxLayout()
        self.blend_combo = QComboBox()
        self.blend_combo.addItems([mode.value for mode in BlendMode])
        self.blend_combo.setFocusPolicy(Qt.NoFocus)
        self.blend_combo.currentTextChanged.connect(self.on_blend_mode_changed)
        self.opacity_spin = QSpinBox()
        self.opacity_spin.setRange(0, 100)
        self.opacity_spin.setSuffix('%')
        self.opacity_spin.setKeyboardTracking(False)
        self.opacity_spin.valueChanged.connect(self.on_opacity_spin)
        controls.addWidget(self.blend_combo, 1)
        controls.addWidget(QLabel('Opacity:'))
        controls.addWidget(self.opacity_spin)
        self.layout.addLayout(controls)
        self.opacity_slider = QSlider(Qt.Horizontal)
        self.opacity_slider.setRange(0, 100)
        self.opacity_slider.setFocusPolicy(Qt.NoFocus)
        self.opacity_slider.valueChanged.connect(self.on_opacity_slider)
        self.opacity_slider.sliderReleased.connect(lambda: self.commit_opacity())
        self.layout.addWidget(self.opacity_slider)

        self.tree = LayerTree()
        self.tree.setFocusPolicy(Qt.NoFocus)
        self.tree.setColumnCount(3)
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(False)
        self.tree.setIconSize(QSize(36, 36))
        self.tree.setDragDropMode(QAbstractItemView.InternalMove)
        self.tree.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(self.NAME, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(self.EYE, QHeaderView.ResizeToContents)
        self.tree.header().setSectionResizeMode(self.LOCK, QHeaderView.ResizeToContents)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.show_layer_menu)
        self.tree.itemPressed.connect(self.on_item_pressed)
        self.tree.itemChanged.connect(self.on_item_changed)
        self.tree.reordered.connect(self.on_reordered)
        self.layout.addWidget(self.tree, 1)

        buttons = CHBoxLayout()
        for text, target, tooltip in (
                ('+', studio.add_layer, 'New Layer (Shift+Ctrl+N)'),
                ('⎘', studio.duplicate_layer, 'Duplicate Layer (Ctrl+J)'),
                ('↑', lambda: studio.move_layer(self.active_index() + 1), 'Bring Forward (Ctrl+])'),
                ('↓', lambda: studio.move_layer(self.active_index() - 1), 'Send Backward (Ctrl+[)'),
                ('⤓', studio.merge_down, 'Merge Down (Ctrl+E)'),
                ('-', studio.delete_layer, 'Delete Layer')):
            buttons.addWidget(icon_button(text, partial(studio.run, target), tooltip))
        buttons.addStretch()
        self.layout.addLayout(buttons)

    def active_index(self) -> int:
        doc = self.studio.doc
        return doc.layers.index(doc.active) if doc.active in doc.layers else 0

    def thumbnail(self, layer) -> QIcon:
        """A small picture of the layer on the canvas, cached until its
        pixels change."""
        cached = self.thumbnails.get(layer.id)
        if cached and cached[0]() is layer.pixels and cached[1] == (layer.x, layer.y):
            return cached[2]
        doc = self.studio.doc
        scale = 36 / max(doc.width, doc.height)
        image = QImage(max(1, round(doc.width * scale)), max(1, round(doc.height * scale)),
                       QImage.Format_ARGB32_Premultiplied)
        image.fill(QColor(255, 255, 255))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.scale(scale, scale)
        pixels = layer.pixels
        painter.drawImage(QPointF(layer.x, layer.y), array_to_qimage(pixels))
        painter.end()
        icon = QIcon(QPixmap.fromImage(image))
        self.thumbnails[layer.id] = (weakref.ref(pixels), (layer.x, layer.y), icon)
        return icon

    def refresh(self):
        doc = self.studio.doc
        tree = self.tree
        with block_signals(tree):
            tree.clear()
            for layer in reversed(doc.layers):
                item = QTreeWidgetItem()
                item.setData(0, Qt.UserRole, layer.id)
                item.setText(self.EYE, '👁' if layer.visible else '')
                item.setToolTip(self.EYE, 'Hide layer' if layer.visible else 'Show layer')
                item.setIcon(self.NAME, self.thumbnail(layer))
                item.setText(self.NAME, layer.name)
                item.setText(self.LOCK, '🔒' if layer.locked else '')
                item.setToolTip(self.LOCK, 'Unlock layer' if layer.locked else 'Lock layer')
                if not layer.visible:
                    item.setForeground(self.NAME, QColor(128, 128, 128))
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable | Qt.ItemIsDragEnabled)
                tree.addTopLevelItem(item)
                if layer is doc.active:
                    tree.setCurrentItem(item, self.NAME)
        live = {layer.id for layer in doc.layers}
        self.thumbnails = {key: value for key, value in self.thumbnails.items() if key in live}
        self.load_layer_properties()

    def layer_of(self, item):
        layer_id = item.data(0, Qt.UserRole)
        return next((layer for layer in self.studio.doc.layers if layer.id == layer_id), None)

    def later(self, fn):
        """Run a change after the tree's signal returns, as changes rebuild
        the tree."""
        QTimer.singleShot(0, lambda: self.studio.run(fn))

    def on_item_pressed(self, item, column):
        layer = self.layer_of(item)
        if layer is None:
            return
        studio = self.studio
        if column == self.EYE:
            self.later(lambda: studio.toggle_layer_visibility(layer))
        elif column == self.LOCK:
            self.later(lambda: studio.toggle_layer_lock(layer))
        elif QApplication.keyboardModifiers() & Qt.ControlModifier:
            self.later(lambda: studio.select_layer_pixels(layer))
        elif layer is not studio.doc.active:
            self.later(lambda: studio.doc.set_active(layer))

    def on_item_changed(self, item, column):
        layer = self.layer_of(item)
        if layer is not None and column == self.NAME:
            name = item.text(self.NAME).strip()
            self.later(lambda: self.studio.set_layer_name(layer, name))

    def on_reordered(self):
        order = [self.layer_of(self.tree.topLevelItem(i)) for i in range(self.tree.topLevelItemCount())]
        if None not in order and len(order) == len(self.studio.doc.layers):
            self.later(lambda: self.studio.reorder_layers(list(reversed(order))))
        QTimer.singleShot(0, self.refresh)

    def show_layer_menu(self, pos):
        """Show the Layer menu for the layer right-clicked."""
        item = self.tree.itemAt(pos)
        layer = self.layer_of(item) if item is not None else None
        if layer is not None:
            self.studio.doc.set_active(layer)
        self.studio.menu.show_popup_menu(
            parent=self,
            schema=self.studio.layer_menu(),
            position=self.tree.viewport().mapToGlobal(pos),
        )

    def load_layer_properties(self):
        layer = self.studio.doc.active
        enabled = layer is not None
        for widget in (self.blend_combo, self.opacity_spin, self.opacity_slider):
            widget.setEnabled(enabled)
        if not enabled:
            return
        opacity = round(layer.opacity * 100)
        with block_signals(self.opacity_slider, self.opacity_spin, self.blend_combo):
            self.opacity_slider.setValue(opacity)
            self.opacity_spin.setValue(opacity)
            self.blend_combo.setCurrentText(layer.blend_mode.value)

    def on_opacity_slider(self, value: int):
        with block_signals(self.opacity_spin):
            self.opacity_spin.setValue(value)
        self.apply_opacity(value, record=not self.opacity_slider.isSliderDown())

    def on_opacity_spin(self, value: int):
        with block_signals(self.opacity_slider):
            self.opacity_slider.setValue(value)
        self.apply_opacity(value, record=True)

    def apply_opacity(self, value: int, record: bool):
        layer = self.studio.doc.active
        if layer is not None:
            if layer.opacity != value / 100:
                layer.opacity = value / 100
                self.studio.doc.changed(layer.rect)
            if record:
                self.commit_opacity()

    def commit_opacity(self):
        """Record an opacity change as a step, once per slider drag."""
        doc = self.studio.doc
        layer = doc.active
        if layer is None:
            return
        states = doc.history.states[doc.history.index][1][4]
        recorded = next((props for state_layer, props, _ in states if state_layer is layer), None)
        if recorded is not None and recorded[Layer.PROPS.index('opacity')] != layer.opacity:
            doc.history.push('Opacity Change')

    def on_blend_mode_changed(self, name: str):
        layer = self.studio.doc.active
        if layer is not None:
            self.studio.run(lambda: self.studio.set_layer_blend_mode(layer, BlendMode(name)))


class HistoryPanel(QWidget):
    """The History panel: one row per step, newest last. Clicking a row
    returns the document to that step, greying the steps after it."""

    def __init__(self, studio: ImageStudio):
        super().__init__()
        self.studio = studio
        self.layout = CVBoxLayout(self)
        self.layout.addWidget(QLabel('History'))
        self.list = QListWidget()
        self.list.setFocusPolicy(Qt.NoFocus)
        # Deferred, as jumping rebuilds the list
        self.list.itemClicked.connect(
            lambda item: QTimer.singleShot(0, partial(studio.history_jump, self.list.row(item))))
        self.layout.addWidget(self.list)

    def refresh(self):
        history = self.studio.doc.history
        with block_signals(self.list):
            self.list.clear()
            for index, (label, _) in enumerate(history.states):
                self.list.addItem(label)
                if index > history.index:
                    self.list.item(index).setForeground(QColor(128, 128, 128))
            self.list.setCurrentRow(history.index)
        self.list.scrollToItem(self.list.currentItem())


class ColorPanel(QWidget):
    """The Color panel: RGB sliders and hex code of the foreground colour,
    and swatches (click for the foreground, Alt+click for the background)."""

    def __init__(self, studio: ImageStudio):
        super().__init__()
        self.studio = studio
        self.layout = CVBoxLayout(self)
        self.layout.addWidget(QLabel('Color'))
        self.channels = []  # (slider, spin box) of R, G and B
        for channel in 'RGB':
            row = CHBoxLayout()
            row.addWidget(QLabel(channel))
            slider = QSlider(Qt.Horizontal)
            slider.setRange(0, 255)
            slider.setFocusPolicy(Qt.NoFocus)
            spin = QSpinBox()
            spin.setRange(0, 255)
            spin.setKeyboardTracking(False)
            slider.valueChanged.connect(spin.setValue)
            spin.valueChanged.connect(slider.setValue)
            spin.valueChanged.connect(self.on_rgb_changed)
            row.addWidget(slider, 1)
            row.addWidget(spin)
            self.layout.addLayout(row)
            self.channels.append((slider, spin))
        row = CHBoxLayout()
        row.addWidget(QLabel('#'))
        self.hex_edit = QLineEdit()
        self.hex_edit.setMaxLength(6)
        self.hex_edit.editingFinished.connect(self.on_hex_changed)
        row.addWidget(self.hex_edit)
        self.layout.addLayout(row)

        grid = QGridLayout()
        grid.setSpacing(1)
        for index, color in enumerate(SWATCHES):
            swatch = Swatch(QColor(color), self.on_swatch)
            grid.addWidget(swatch, index // 12, index % 12)
        self.layout.addLayout(grid)
        self.layout.addStretch()
        self.refresh()

    def refresh(self):
        fg = self.studio.doc.fg
        for (slider, spin), value in zip(self.channels, (fg.red(), fg.green(), fg.blue())):
            with block_signals(slider, spin):
                slider.setValue(value)
                spin.setValue(value)
        self.hex_edit.setText(fg.name()[1:])

    def on_rgb_changed(self):
        color = QColor(*(spin.value() for _, spin in self.channels))
        if color != self.studio.doc.fg:
            self.studio.doc.set_fg(color)

    def on_hex_changed(self):
        color = QColor(f'#{self.hex_edit.text()}')
        if color.isValid():
            self.studio.doc.set_fg(color)
        else:
            self.refresh()

    def on_swatch(self, color: QColor, alt: bool):
        if alt:
            self.studio.doc.set_bg(color)
        else:
            self.studio.doc.set_fg(color)


class Swatch(QWidget):
    def __init__(self, color: QColor, on_click):
        super().__init__()
        self.color = color
        self.on_click = on_click
        self.setFixedSize(16, 16)
        self.setToolTip(color.name())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.color)
        painter.setPen(QColor(0, 0, 0, 80))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))

    def mousePressEvent(self, event):
        self.on_click(self.color, bool(event.modifiers() & Qt.AltModifier))


class StatusBar(QWidget):
    """Document name, zoom, size and pointer position, and messages."""

    def __init__(self, studio: ImageStudio):
        super().__init__()
        self.studio = studio
        self.layout = CHBoxLayout(self)
        self.layout.setContentsMargins(6, 2, 6, 2)
        self.layout.setSpacing(8)
        self.title_label = QLabel('Untitled')
        self.layout.addWidget(self.title_label)
        self.layout.addWidget(icon_button('-', lambda: studio.canvas.zoom_step(-1), 'Zoom Out (Ctrl+-)'))
        self.zoom_label = QLabel('100%')
        self.layout.addWidget(self.zoom_label)
        self.layout.addWidget(icon_button('+', lambda: studio.canvas.zoom_step(1), 'Zoom In (Ctrl++)'))
        fit = QPushButton('Fit')
        fit.setFocusPolicy(Qt.NoFocus)
        fit.setToolTip('Fit on Screen (Ctrl+0)')
        fit.clicked.connect(studio.canvas.zoom_fit)
        self.layout.addWidget(fit)
        self.size_label = QLabel()
        self.layout.addWidget(self.size_label)
        self.position_label = QLabel()
        self.layout.addWidget(self.position_label)
        self.message_label = QLabel()
        self.layout.addWidget(self.message_label, 1)
        self.message_timer = QTimer(self, singleShot=True, interval=5000)
        self.message_timer.timeout.connect(self.message_label.clear)

    def set_title(self, title: str):
        self.title_label.setText(title)

    def update_info(self):
        doc = self.studio.doc
        self.zoom_label.setText(f'{self.studio.canvas.zoom * 100:.4g}%')
        self.size_label.setText(f'{doc.width} x {doc.height} px')

    def show_position(self, pos: QPointF):
        self.position_label.setText(f'X: {int(pos.x())}  Y: {int(pos.y())}')

    def show_message(self, message: str):
        self.message_label.setText(message)
        self.message_timer.start()
