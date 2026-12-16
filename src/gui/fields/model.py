import json

from PySide6.QtCore import QPoint, QSize, QTimer
from PySide6.QtGui import QPainter, QStandardItemModel, QStandardItem, Qt, QColor
from PySide6.QtWidgets import (
    QLabel, QScrollArea, QSizePolicy, QStyleOptionComboBox, QStylePainter, QStyle, QWidget,
)

from gui import system
from gui.fields.combo import BaseCombo
from gui.gui_utils.helpers import clear_layout, safe_single_shot
from gui.gui_utils.layouts import CVBoxLayout, CHBoxLayout
from gui.gui_utils.icon_button import IconButton
from gui.popup import PopupModel
from gui.widgets.config_fields import ConfigFields
from utils import sql
from utils.helpers import convert_model_json_to_obj, block_signals

_model_rows_cache = {}


def get_model_rows(model_kind, model_names):
    """(api_name, display_name, data_json) of each model for a ModelComboBox.
    Shared by combos loaded in the same event loop tick, eg. a page's fields."""
    key = (model_kind, frozenset(model_names) if model_names is not None else None)
    if key in _model_rows_cache:
        return _model_rows_cache[key]
    if not _model_rows_cache:
        QTimer.singleShot(0, _model_rows_cache.clear)

    kind_filter = "WHERE m.kind = ?" if model_kind != 'ALL' else ""
    api_key_filter = "AND a.api_key IS NOT ''" if model_kind == 'CHAT' else ""
    models = sql.get_results(f"""
        SELECT
            m.name,
            m.kind,
            a.name AS api_name,
            m.provider_plugin,
            m.config,
            a.api_key
        FROM models m
        LEFT JOIN apis a
            ON m.api_id = a.id
        {kind_filter} {api_key_filter}
        ORDER BY m.api_id, m.name""",
        (model_kind,) if kind_filter else None)

    rows = []
    for display_name, kind, api_name, provider_plugin, model_config, api_key in models:
        data = convert_model_json_to_obj(model_config)
        if model_names is not None and data.get('_model_name') not in model_names:
            continue
        data.update({
            'kind': kind,
            'provider': provider_plugin,
        })
            # 'model_name': model_name,  #  or '',  # todo
            # 'model_params': model_config,  purposefully exclude params
        rows.append((api_name, display_name, json.dumps(data)))
    _model_rows_cache[key] = rows
    return rows


class ModelComboBox(QWidget):
    """
    BE CAREFUL SETTING BREAKPOINTS DUE TO PYSIDE COMBOBOX BUG
    """
    option_schema = [
        {
            'text': 'Model kind',
            'key': 'f_model_kind',
            'type': ('ALL', 'CHAT', 'TEXT', 'IMAGE', 'AUDIO', 'VIDEO', '3D',
                     'DECISION'),
            'default': 'ALL',
        },
        {
            'text': 'Popup params',
            'key': 'f_popup_params',
            'type': bool,
            'default': False,
            'tooltip': 'Edit the model parameters in a popup',
        },
    ]

    def __init__(self, parent, **kwargs):
        super().__init__(parent=parent)
        self.parent = parent
        self.first_item = kwargs.pop('first_item', None)
        self.model_kind = kwargs.pop('model_kind', 'ALL')
        self.model_names = kwargs.pop('model_names', None)  # restrict to these model names

        popup_params = kwargs.pop('popup_params', False)
        self.popup_params = popup_params

        self.combo_box = self.ModelCombo(parent=self, **kwargs)
        self.combo_box.currentIndexChanged.connect(self.on_index_changed_lag)

        self.layout = CVBoxLayout(self)
        h_layout = CHBoxLayout()
        h_layout.addWidget(self.combo_box)
        h_layout.addStretch(1)
        self.layout.addLayout(h_layout)

        # A plain QWidget host means the params widgets would inherit
        # propagate_config=False and their values would never be saved.
        self.propagate_config = True
        # Blocked so construction signals from the params fields don't bubble
        # up as an edit before the model itself is set (see update_config).
        with block_signals(self, recurse_children=False):
            if self.model_kind == 'CHAT':
                self.config_widget = PopupModel(self, is_popup=popup_params)
            else:
                self.config_widget = ConfigFields(parent=self)
                # ModelComboBox is a plain QWidget so the params widget inherits
                # propagate_config=False, silently stopping the save chain
                self.config_widget.propagate_config = True
            self.config_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        if popup_params:
            self.options_btn = self.OptionsButton(
                parent=self,
                icon_path=':/resources/icon-settings-solid.png',
                tooltip='Options',
                size=18,
            )
            self.options_btn.setFixedSize(18, 18)
            if self.model_kind != 'CHAT':  # PopupModel handles its own flags
                self.config_widget.setWindowFlags(
                    Qt.Popup | Qt.FramelessWindowHint
                )
                self.config_widget.setFixedWidth(350)

        else:
            self.DISABLE_DEFAULT_LABEL = True
            self.combo_label = QLabel('Model')
            h_layout.insertWidget(0, self.combo_label)

            self.scroll_area = self.ParamsScrollArea(self)
            self.scroll_area.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            self.scroll_area.setWidgetResizable(True)
            self.scroll_area.setWidget(self.config_widget)
            self.scroll_area.setFrameShape(QScrollArea.NoFrame)
            
            self.layout.addWidget(self.scroll_area, 1)

        self.load()
    
    def on_index_changed_lag(self):  # todo temp clean
        QTimer.singleShot(100, self.refresh_and_update_config)

    def refresh_and_update_config(self):
        self.refresh_fields()
        self.parent.update_config()
        
    def refresh_scroll_height(self):
        """Size the scroll area to its content (or hide it when there are no fields)."""
        if not hasattr(self, 'scroll_area'):
            return
        # Deferred: field widgets report their real height only after the
        # pending load/layout pass, so measuring synchronously caps the
        # scroll area at a stale height.
        safe_single_shot(0, self._apply_scroll_height)

    def _apply_scroll_height(self):
        content_height = self.config_widget.sizeHint().height()
        self.scroll_area.setVisible(content_height > 0)
        self.scroll_area.setMaximumHeight(content_height)
        self.scroll_area.updateGeometry()

    class ParamsScrollArea(QScrollArea):
        """Prefers its content's height so layouts grow it to fit the fields,
        but can shrink below that (and scroll) when the parent is smaller."""
        def sizeHint(self):
            w = self.widget()
            if w is None:
                return super().sizeHint()
            frame = self.frameWidth() * 2
            hint = w.sizeHint()
            return QSize(hint.width() + frame, hint.height() + frame)

        def minimumSizeHint(self):
            return QSize(0, 0)

    def refresh_fields(self):
        model_opts = convert_model_json_to_obj(self.combo_box.get_value())
        model_id = sql.get_scalar("""
            SELECT id
            FROM models
            WHERE COALESCE(json_extract(config, '$._model_name'), json_extract(config, '$.model_name')) = ?
                AND kind = ?
                AND provider_plugin = ?
        """, (model_opts['_model_name'], model_opts['kind'], model_opts['provider']))  # todo temp clean

        if not model_id:
            if self.model_kind == 'CHAT':
                self.config_widget.hide()
            else:
                clear_layout(self.config_widget.layout)
            self.refresh_scroll_height()
            return

        if self.model_kind == 'CHAT':
            if not self.popup_params:
                self.config_widget.show()
            model_metadata = sql.get_scalar("""
                SELECT metadata
                FROM models
                WHERE id = ?
            """, (model_id,), load_json=True)
            with block_signals(self, recurse_children=False):
                self.config_widget.set_fields_schema(model_metadata.get('input_schema', []))
            model_config = sql.get_scalar("""
                SELECT config FROM models WHERE id = ?
            """, (model_id,), load_json=True)
            if model_config:
                self.config_widget.load_config(model_config)
                self.config_widget.load()
        else:
            # Dynamic schema from DB metadata
            # todo clean & dedupe
            model_metadata = sql.get_scalar("""
                SELECT metadata
                FROM models
                WHERE id = ?
            """, (model_id,), load_json=True)

            model_input_schema = model_metadata.get('input_schema', [])

            self.config_widget.schema = model_input_schema
            self.config_widget.build_schema()

            model_config = sql.get_scalar("""
                SELECT config FROM models WHERE id = ?
            """, (model_id,), load_json=True)
            if model_config:
                self.config_widget.load_config(model_config)
                self.config_widget.load()

        self.refresh_scroll_height()
        # self.parent.update_config()
        # # # super().on_item_selected()

    def load(self):
        #
        # matched_provider_ids = sql.get_results(f"""
        #     SELECT DISTINCT a.id
        #     FROM apis a
        #     JOIN models m
        #         ON a.id = m.api_id
        #     WHERE m.kind = ? OR ? = 'ALL'
        #     ORDER BY a.pinned DESC, a.name
        # """, (self.model_kind, self.model_kind), return_type='list')  # todo clean
        with block_signals(self), block_signals(self.combo_box):
            self.combo_box.clear()

            model = QStandardItemModel()
            self.combo_box.setModel(model)

            # api_models = {}

            last_api_name = None
            for api_name, display_name, data_json in get_model_rows(self.model_kind, self.model_names):
                if api_name != last_api_name:
                    header_item = QStandardItem(api_name)
                    header_item.setData('header', Qt.UserRole)
                    header_item.setEnabled(False)
                    font = header_item.font()
                    font.setBold(True)
                    header_item.setFont(font)
                    model.appendRow(header_item)
                    last_api_name = api_name

                item = QStandardItem(display_name)
                item.setData(data_json, Qt.UserRole)
                model.appendRow(item)

    def update_config(self):
        """Implements same method as ConfigWidget, as a workaround to avoid inheriting from it"""
        if self.signalsBlocked():
            # Params are being rebuilt by a load, not edited by the user.
            # Widgets built during a load aren't covered by block_signals,
            # so their construction signals would bubble up as edits.
            return

        if hasattr(self.parent, 'update_config'):
            self.parent.update_config()

        if hasattr(self, 'save_config'):
            self.save_config()

        if self.popup_params:
            self.refresh_options_button_visibility()

    def refresh_options_button_visibility(self):
        if not self.popup_params:
            return
        has_config = len(self.config_widget.get_config()) > 0
        has_items = self.combo_box.model().rowCount() > 0
        self.options_btn.setVisible(has_config and has_items)

    def get_value(self):
        """
        DO NOT PUT A BREAKPOINT IN HERE BECAUSE IT WILL FREEZE YOUR PC (LINUX, PYCHARM & VSCODE) ISSUE WITH PYSIDE COMBOBOX
        """
        # from utils.helpers import convert_model_json_to_obj
        model_json = self.combo_box.currentData()
        model_obj = convert_model_json_to_obj(model_json)
        # cnf = self.config_widget.get_config()
        # pretty_printed_cnf = json.dumps(cnf, indent=4, ensure_ascii=False)
        # print(f'Config for model {model_obj["model_name"]}:\n{pretty_printed_cnf}')
        model_obj['model_params'] = self.config_widget.get_config()  #!88!#
        return model_obj

    def set_value(self, value):
        if value is None or value == '':
            default_key = f'system.default_{self.model_kind.lower()}_model'
            value = system.manager.config.get(default_key, '')
        if not value:
            return
        value = convert_model_json_to_obj(value)

        value_copy = value.copy()
        model_params = value_copy.pop('model_params', {})

        value_copy = json.dumps(value_copy)
        # widget.set_key(value_copy)
        with block_signals(self.combo_box):
            self.combo_box.set_value(value_copy)

        if self.model_kind == 'CHAT':
            self.refresh_fields()
            self.config_widget.load_config(model_params)
            self.config_widget.load()
        else:
            self.refresh_fields()
            self.config_widget.load_config(model_params)
            self.config_widget.load()
            self.refresh_scroll_height()

        if self.popup_params:
            self.refresh_options_button_visibility()
        # model_obj = convert_model_json_to_obj(key)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.popup_params:
            self.options_btn.move(
                self.combo_box.x() + self.combo_box.width() - 40, 0
            )

    # only show options button when the mouse is over the combobox
    def enterEvent(self, event):
        if self.popup_params:
            has_schema = bool(
                self.config_widget.schema
                or getattr(self.config_widget, 'widgets', None)
            )
            has_items = self.combo_box.model().rowCount() > 0
            if has_schema and has_items:
                self.options_btn.show()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self.popup_params:
            self.refresh_options_button_visibility()
        super().leaveEvent(event)

    # def mousePressEvent(self, event):
    #     if self.options_btn.geometry().contains(event.pos()):
    #         self.options_btn.show_options()
    #     else:
    #         super().mousePressEvent(event)

    class ModelCombo(BaseCombo):
        def __init__(self, parent, **kwargs):
            super().__init__(parent=parent, **kwargs)
            self.parent = parent
            # self.setMaximumHeight(30)

        def paintEvent(self, event):
            current_item = self.model().item(self.currentIndex())
            if current_item:
                # Check if the selected item's text color is red
                if current_item.foreground().color() == QColor('red'):
                    # Set the text color to red when
                    # painter = QPainter(self)
                    option = QStyleOptionComboBox()
                    self.initStyleOption(option)

                    painter = QStylePainter(self)
                    try:
                        painter.setPen(QColor('red'))
                        painter.drawComplexControl(QStyle.CC_ComboBox, option)

                        # Get the text rectangle
                        text_rect = self.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField)
                        text_rect.adjust(2, 0, -2, 0)  # Adjust the rectangle to provide some padding

                        # Draw the text with red color
                        current_text = self.currentText()
                        painter.drawText(text_rect, Qt.AlignLeft, current_text)
                    finally:
                        painter.end()
                    return

            if self.model().rowCount() == 0:
                painter = QPainter()
                if not painter.begin(self):
                    super().paintEvent(event)
                    return
                try:
                    # painter.setPen(QColor('red'))
                    painter.drawText(self.rect(), Qt.AlignLeft, 'No models found')
                finally:
                    painter.end()
                return

            super().paintEvent(event)

    class OptionsButton(IconButton):
        def __init__(self, parent, *args, **kwargs):
            super().__init__(parent=parent, *args, **kwargs)
            self.clicked.connect(self.show_options)
            self.hide()
            # self.config_widget = CustomDropdown(self)

        def showEvent(self, event):
            super().showEvent(event)
            combo = self.parent.combo_box
            self.move(combo.x() + combo.width() - 40, 0)

        def show_options(self):
            model_combo_box = self.parent
            config_widget = model_combo_box.config_widget
            if config_widget.isVisible():
                config_widget.hide()
            else:
                config_widget.adjustSize()
                btm_right = model_combo_box.rect().bottomRight()
                global_pos = model_combo_box.mapToGlobal(btm_right)
                config_widget.move(
                    global_pos - QPoint(config_widget.width(), 0)
                )
                config_widget.show()