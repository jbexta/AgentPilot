"""Renders an A2UI v1.0 surface with the basic catalog as native Qt widgets."""

import copy
import html
import re

from PySide6.QtCore import QDateTime, QTime, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices, QDoubleValidator, QIcon, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PySide6.QtWidgets import (
    QAbstractScrollArea, QButtonGroup, QCheckBox, QDateTimeEdit, QDialog, QFrame, QLabel,
    QLineEdit, QPlainTextEdit, QPushButton, QRadioButton, QScrollArea, QSlider, QTabWidget, QWidget,
)

from gui.gui_utils.helpers import clear_layout, colorize_pixmap
from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout, FlowLayout
from plugins.a2ui.utils.surface import VERSION, absolute_path, to_number, to_text

ICONS = {  # an app resource, or a glyph
    'accountCircle': 'icon-user', 'add': 'icon-new', 'arrowBack': 'icon-arrow-left',
    'arrowForward': 'icon-arrow-right', 'attachFile': 'icon-link', 'calendarToday': 'icon-schedule',
    'call': 'icon-call', 'camera': 'icon-screenshot', 'close': 'icon-cross', 'delete': 'icon-delete',
    'download': 'icon-pull', 'edit': 'icon-edit', 'event': 'icon-schedule', 'folder': 'icon-folder',
    'info': 'icon-info', 'menu': 'icon-dots', 'moreHoriz': 'icon-dots', 'moreVert': 'icon-dots',
    'notifications': 'icon-notif', 'pause': 'icon-pause', 'person': 'icon-user', 'phone': 'icon-call',
    'photo': 'icon-image', 'play': 'icon-play', 'refresh': 'icon-refresh', 'search': 'icon-search',
    'send': 'icon-send', 'settings': 'icon-settings', 'share': 'icon-share', 'skipNext': 'icon-next-track',
    'skipPrevious': 'icon-prev-track', 'stop': 'icon-stop', 'upload': 'icon-push', 'visibility': 'icon-eye',
    'visibilityOff': 'icon-eye-cross', 'volumeOff': 'icon-volume-off', 'volumeMute': 'icon-volume-off',
    'volumeUp': 'icon-volume', 'volumeDown': 'icon-volume',
    'check': '✓', 'error': '⚠', 'warning': '⚠', 'help': '?', 'home': '⌂', 'mail': '✉', 'favorite': '♥',
    'favoriteOff': '♡', 'star': '★', 'starHalf': '⯪', 'starOff': '☆', 'lock': '🔒', 'lockOpen': '🔓',
    'locationOn': '📍', 'shoppingCart': '🛒', 'payment': '💳', 'print': '🖨', 'fastForward': '⏩',
    'rewind': '⏪', 'notificationsOff': '🔕',
}
IMAGE_SIZES = {
    'icon': (24, 24), 'avatar': (40, 40), 'smallFeature': (100, 100),
    'mediumFeature': (300, 300), 'largeFeature': (600, 400), 'header': (800, 200),
}
ALIGNMENTS = {  # keyed by horizontal
    True: {'start': Qt.AlignTop, 'center': Qt.AlignVCenter, 'end': Qt.AlignBottom},
    False: {'start': Qt.AlignLeft, 'center': Qt.AlignHCenter, 'end': Qt.AlignRight},
}


def safe_url(url, allow_data=False):
    """The url if it is an http(s) url with a host, or optionally a data url."""
    url = re.sub(r'[\t\n\r]', '', to_text(url)).strip()
    if re.match(r'https?://[^/\\]', url, re.I) or (allow_data and url[:5].lower() == 'data:'):
        return url
    return None


def open_link(url):
    if safe_url(url):
        QDesktopServices.openUrl(QUrl(url))


def icon(name):
    """A pixmap of the icon, or a glyph for it."""
    value = ICONS.get(name, '•') if isinstance(name, str) else ''
    if not value.startswith('icon-'):
        return value
    pixmap = QPixmap(f':/resources/{value}.png')
    return colorize_pixmap(pixmap.scaled(20, 20, Qt.KeepAspectRatio, Qt.SmoothTransformation))


def set_quietly(widget, setter, value):
    widget.blockSignals(True)
    setter(value)
    widget.blockSignals(False)


class SurfaceView(QWidget):
    """Renders a Surface, re-evaluating its bindings whenever its data model
    changes. A component is built by the `build_<snake_case type>` method.
    Emits `action` with the A2UI action message of each Button event."""
    action = Signal(dict)

    def __init__(self, parent, surface):
        super().__init__(parent)
        self.surface = surface
        self.updaters = []
        self.touched = set()
        self.modal_triggers = {}
        self.rebuild_pending = False
        self.network = QNetworkAccessManager(self)
        self.layout = CVBoxLayout(self)
        self.rebuild()

    def rebuild(self):
        """Rebuild every widget from the surface's components."""
        self.rebuild_pending = False
        for dialog in self.findChildren(QDialog):
            dialog.deleteLater()
        clear_layout(self.layout)
        self.updaters, self.modal_triggers = [], {}
        self.layout.addWidget(self.build('root', ''))

    def refresh(self):
        """Re-evaluate every binding against the data model."""
        for update in list(self.updaters):
            update()

    def schedule_rebuild(self):
        if not self.rebuild_pending:
            self.rebuild_pending = True
            QTimer.singleShot(0, self.rebuild)

    def watch(self, update):
        """Run `update` now and after every data model change."""
        update()
        self.updaters.append(update)

    def bind(self, value, scope, apply):
        """Call `apply` with the value of a dynamic value now and whenever it changes."""
        if not isinstance(value, (dict, list)):
            apply(value)
            return
        last = []

        def update():
            current = self.surface.resolve(value, scope)
            if last != [current]:
                last[:] = [copy.deepcopy(current)]
                apply(current)
        self.watch(update)

    def on_input(self, pointer, value):
        if pointer is None:
            return
        self.touched.add(pointer)
        self.surface.set(pointer, value)
        self.refresh()

    def build(self, component_id, scope, ancestors=()):
        component = self.surface.components.get(component_id, {})
        name = re.sub(r'(?<!^)(?=[A-Z])', '_', str(component.get('component', ''))).lower()
        builder = getattr(self, f'build_{name}', None)
        if builder is None or component_id in ancestors:
            placeholder = QLabel('…')
            placeholder.setProperty('class', 'a2ui-caption')
            return placeholder
        return builder(component, scope, ancestors + (component_id,))

    def child_widgets(self, component, scope, ancestors):
        """(widget, component) pairs of the component's children. A template
        list rebuilds the surface when its item count changes."""
        child_list = component.get('children', [])
        pairs = self.surface.children(child_list, scope)
        if isinstance(child_list, dict):
            self.updaters.append(lambda: len(self.surface.children(child_list, scope)) != len(pairs)
                                 and self.schedule_rebuild())
        return [
            (self.build(child_id, child_scope, ancestors), self.surface.components.get(child_id, {}))
            for child_id, child_scope in pairs
        ]

    @staticmethod
    def value_pointer(component, scope):
        """The data model pointer an input writes to, if its value is bound."""
        value = component.get('value')
        if isinstance(value, dict) and '@path' in value:
            return absolute_path(value['@path'], scope)
        return None

    def labeled(self, component, scope, input_widget, show_label=True):
        """An input with its label above and its first failing check below."""
        widget = QWidget()
        layout = CVBoxLayout(widget)
        layout.setSpacing(3)
        if show_label and 'label' in component:
            label = QLabel()
            label.setProperty('class', 'a2ui-label')
            self.bind(component['label'], scope, lambda v: label.setText(to_text(v)))
            layout.addWidget(label)
        layout.addWidget(input_widget)
        if component.get('@checks'):
            error = QLabel()
            error.setProperty('class', 'a2ui-error')
            error.setWordWrap(True)
            layout.addWidget(error)
            pointer = self.value_pointer(component, scope)

            def update_error():
                failed = self.surface.failed_checks(component, scope) if pointer in self.touched else []
                error.setText(failed[0] if failed else '')
                error.setVisible(bool(failed))
            self.watch(update_error)
        return widget

    def build_text(self, component, scope, ancestors):
        label = QLabel()
        label.setTextFormat(Qt.MarkdownText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        label.linkActivated.connect(open_link)
        if component.get('variant') == 'caption':
            label.setProperty('class', 'a2ui-caption')
        self.bind(component.get('text', ''), scope, lambda v: label.setText(to_text(v)))
        return label

    def build_image(self, component, scope, ancestors):
        label = QLabel()
        variant = component.get('variant', 'mediumFeature')
        width, height = IMAGE_SIZES.get(variant, IMAGE_SIZES['mediumFeature'])
        cover = component.get('fit') == 'cover' or variant in ('icon', 'avatar', 'header')
        if cover:
            label.setFixedSize(width, height)
        self.bind(component.get('description', ''), scope, lambda v: label.setToolTip(to_text(v)))

        def show(reply):
            pixmap = QPixmap()
            pixmap.loadFromData(reply.readAll())
            mode = Qt.KeepAspectRatioByExpanding if cover else Qt.KeepAspectRatio
            pixmap = pixmap.scaled(width, height, mode, Qt.SmoothTransformation)
            if cover:
                pixmap = pixmap.copy((pixmap.width() - width) // 2, (pixmap.height() - height) // 2, width, height)
            label.setPixmap(pixmap)

        def load(url):
            label.clear()
            url = safe_url(url, allow_data=True)
            if url:
                reply = self.network.get(QNetworkRequest(QUrl(url)))
                reply.setParent(label)
                reply.finished.connect(lambda: show(reply))
        self.bind(component.get('url', ''), scope, load)
        return label

    def build_icon(self, component, scope, ancestors):
        label = QLabel()
        label.setFixedSize(24, 24)
        label.setAlignment(Qt.AlignCenter)

        def show(name):
            value = icon(name)
            label.setPixmap(value) if isinstance(value, QPixmap) else label.setText(value)
        self.bind(component.get('name', ''), scope, show)
        return label

    def build_video(self, component, scope, ancestors):
        label = QLabel()
        label.linkActivated.connect(open_link)
        kind = 'video' if component['component'] == 'Video' else 'audio'
        self.bind(component.get('url', ''), scope, lambda url: label.setText(
            f'<a href="{html.escape(url)}">▶ Play {kind}</a>' if safe_url(url) else ''))
        return label

    build_audio_player = build_video

    def build_column(self, component, scope, ancestors, horizontal=False):
        widget = QWidget()
        layout = CHBoxLayout(widget) if horizontal else CVBoxLayout(widget)
        layout.setSpacing(8)
        children = self.child_widgets(component, scope, ancestors)
        weighted = any(child.get('weight') for _, child in children)
        justify = 'stretch' if weighted else component.get('justify', 'start')
        alignment = ALIGNMENTS[horizontal].get(component.get('align'), Qt.Alignment())
        if justify in ('end', 'center', 'spaceAround', 'spaceEvenly'):
            layout.addStretch(1)
        for i, (child_widget, child) in enumerate(children):
            if i and justify in ('spaceBetween', 'spaceAround', 'spaceEvenly'):
                layout.addStretch(1)
            layout.addWidget(child_widget, round(child.get('weight', 0) * 10), alignment)
        if justify in ('start', 'center', 'spaceAround', 'spaceEvenly'):
            layout.addStretch(1)
        return widget

    def build_row(self, component, scope, ancestors):
        return self.build_column(component, scope, ancestors, horizontal=True)

    def build_list(self, component, scope, ancestors):
        if component.get('direction') != 'horizontal':
            return self.build_column(component, scope, ancestors)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setSizeAdjustPolicy(QAbstractScrollArea.AdjustToContents)
        scroll.setWidget(self.build_row(component, scope, ancestors))
        return scroll

    def build_card(self, component, scope, ancestors):
        card = QFrame()
        card.setProperty('class', 'a2ui-card')
        layout = CVBoxLayout(card)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addWidget(self.build(component.get('child'), scope, ancestors))
        return card

    def build_tabs(self, component, scope, ancestors):
        tabs = QTabWidget()
        for i, tab in enumerate(component.get('tabs', [])):
            tabs.addTab(self.build(tab.get('child'), scope, ancestors), '')
            self.bind(tab.get('title', ''), scope, lambda v, i=i: tabs.setTabText(i, to_text(v)))
        return tabs

    def build_divider(self, component, scope, ancestors):
        line = QFrame()
        line.setProperty('class', 'a2ui-divider')
        if component.get('axis') == 'vertical':
            line.setFixedWidth(1)
        else:
            line.setFixedHeight(1)
        return line

    def build_modal(self, component, scope, ancestors):
        dialog = QDialog(self)
        layout = CVBoxLayout(dialog)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.addWidget(self.build(component.get('content'), scope, ancestors))
        self.modal_triggers[component.get('trigger')] = dialog.open
        return self.build(component.get('trigger'), scope, ancestors)

    def build_button(self, component, scope, ancestors):
        button = QPushButton()
        child = self.surface.components.get(component.get('child'), {})
        if child.get('component') == 'Text':
            self.bind(child.get('text', ''), scope, lambda v: button.setText(to_text(v)))
        elif child.get('component') == 'Icon':
            value = icon(child.get('name'))
            button.setIcon(QIcon(value)) if isinstance(value, QPixmap) else button.setText(value)
        else:
            CHBoxLayout(button).addWidget(self.build(component.get('child'), scope, ancestors))
        if component.get('variant') == 'primary':
            button.setProperty('class', 'a2ui-primary')
        button.setFlat(component.get('variant') == 'borderless')
        if component.get('@checks'):
            self.watch(lambda: button.setEnabled(not self.surface.failed_checks(component, scope)))
        button.clicked.connect(self.modal_triggers.get(component['id'])
                               or (lambda: self.run_action(component, scope)))
        return button

    def run_action(self, component, scope):
        action = component.get('action', {})
        if 'event' in action:
            payload = self.surface.resolve_event(action['event'], scope)
            payload['sourceComponentId'] = component['id']
            payload['timestamp'] = QDateTime.currentDateTimeUtc().toString(Qt.ISODate)
            self.action.emit({'version': VERSION, 'action': payload})
        elif action.get('functionCall', {}).get('@call') == 'openUrl':
            open_link(to_text(self.surface.resolve(action['functionCall'].get('args', {}).get('url'), scope)))

    def build_text_field(self, component, scope, ancestors):
        variant = component.get('variant', 'shortText')
        multiline = variant == 'longText'
        edit = QPlainTextEdit() if multiline else QLineEdit()
        get_text = edit.toPlainText if multiline else edit.text
        set_text = edit.setPlainText if multiline else edit.setText
        if multiline:
            edit.setFixedHeight(80)
        elif variant == 'obscured':
            edit.setEchoMode(QLineEdit.Password)
        elif variant == 'number':
            edit.setValidator(QDoubleValidator(edit))
        self.bind(component.get('placeholder', ''), scope, lambda v: edit.setPlaceholderText(to_text(v)))
        self.bind(component.get('value', ''), scope, lambda v: get_text() != to_text(v)
                  and set_quietly(edit, set_text, to_text(v)))
        pointer = self.value_pointer(component, scope)
        convert = to_number if variant == 'number' else str
        edit.textChanged.connect(lambda *_: self.on_input(pointer, convert(get_text())))
        return self.labeled(component, scope, edit)

    def build_check_box(self, component, scope, ancestors):
        check_box = QCheckBox()
        self.bind(component.get('label', ''), scope, lambda v: check_box.setText(to_text(v)))
        self.bind(component.get('value', False), scope, lambda v: set_quietly(check_box, check_box.setChecked, bool(v)))
        pointer = self.value_pointer(component, scope)
        check_box.toggled.connect(lambda checked: self.on_input(pointer, checked))
        return self.labeled(component, scope, check_box, show_label=False)

    def build_choice_picker(self, component, scope, ancestors):
        multiple = component.get('variant') == 'multipleSelection'
        chips = component.get('displayStyle') == 'chips'
        widget = QWidget()
        layout = CVBoxLayout(widget)
        layout.setSpacing(3)
        options = QWidget()
        options_layout = FlowLayout(options) if chips else CVBoxLayout(options)
        group = None if multiple else QButtonGroup(options)
        pointer = self.value_pointer(component, scope)
        buttons = []
        for option in component.get('options', []):
            button = QPushButton() if chips else QCheckBox() if multiple else QRadioButton()
            if chips:
                button.setCheckable(True)
                button.setProperty('class', 'a2ui-chip')
            if group:
                group.addButton(button)
            self.bind(option.get('label', ''), scope, lambda v, b=button: b.setText(to_text(v)))
            button.toggled.connect(lambda *_: self.on_input(pointer, [v for v, b in buttons if b.isChecked()]))
            buttons.append((option.get('value'), button))
            options_layout.addWidget(button)

        def show(value):
            selected = value if isinstance(value, list) else [value]
            for option_value, button in buttons:
                set_quietly(button, button.setChecked, option_value in selected)
        self.bind(component.get('value', []), scope, show)

        if component.get('filterable'):
            search = QLineEdit()
            search.setPlaceholderText('Filter')
            search.textChanged.connect(lambda text: [
                b.setVisible(text.lower() in b.text().lower()) for _, b in buttons])
            layout.addWidget(search)
        layout.addWidget(options)
        return self.labeled(component, scope, widget)

    def build_slider(self, component, scope, ancestors):
        low = to_number(self.surface.resolve(component.get('min', 0), scope)) or 0
        high = to_number(self.surface.resolve(component.get('max'), scope))
        high = low + 1 if high is None or high <= low else high
        steps = int(component.get('steps') or 100)
        slider = QSlider(Qt.Horizontal)
        slider.setProperty('class', 'int-slider')
        slider.setRange(0, steps)
        value_label = QLabel()
        value_label.setProperty('class', 'slider-value')

        def show(value):
            number = to_number(value)
            number = low if number is None else number
            set_quietly(slider, slider.setValue, round((number - low) / (high - low) * steps))
            value_label.setText(f'{number:g}')
        self.bind(component.get('value', low), scope, show)

        def on_moved(position):
            value = round(low + (high - low) * position / steps, 6)
            self.on_input(self.value_pointer(component, scope), int(value) if value.is_integer() else value)
        slider.valueChanged.connect(on_moved)
        row = QWidget()
        row_layout = CHBoxLayout(row)
        row_layout.setSpacing(8)
        row_layout.addWidget(slider, 1)
        row_layout.addWidget(value_label)
        return self.labeled(component, scope, row)

    def build_date_time_input(self, component, scope, ancestors):
        enable_time = component.get('enableTime', False)
        enable_date = component.get('enableDate', False) or not enable_time
        edit = QDateTimeEdit(QDateTime.currentDateTime())
        edit.setDisplayFormat(' '.join(f for f, on in (('yyyy-MM-dd', enable_date), ('HH:mm', enable_time)) if on))
        edit.setCalendarPopup(enable_date)
        for key, setter in (('min', edit.setMinimumDateTime), ('max', edit.setMaximumDateTime)):
            bound = QDateTime.fromString(to_text(self.surface.resolve(component.get(key), scope)), Qt.ISODate)
            if bound.isValid():
                setter(bound)

        def show(value):
            date_time = QDateTime.fromString(to_text(value), Qt.ISODate)
            time = QTime.fromString(to_text(value), Qt.ISODate)
            if date_time.isValid():
                set_quietly(edit, edit.setDateTime, date_time)
            elif time.isValid():
                set_quietly(edit, edit.setTime, time)
        self.bind(component.get('value', ''), scope, show)

        def to_iso():
            date_time = edit.dateTime()
            if enable_date and enable_time:
                return date_time.toString(Qt.ISODate)
            return (date_time.date() if enable_date else date_time.time()).toString(Qt.ISODate)
        edit.dateTimeChanged.connect(lambda: self.on_input(self.value_pointer(component, scope), to_iso()))
        return self.labeled(component, scope, edit)
