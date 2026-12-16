from functools import partial
import inspect
import json

from PySide6.QtWidgets import *
from PySide6.QtGui import Qt
from typing_extensions import override

from utils.helpers import block_signals, convert_to_safe_case, llm_tool, set_module_type, tr

from gui.gui_utils.helpers import clear_layout, get_field_widget, set_widget_value
from gui.gui_utils.layouts import CVBoxLayout, CHBoxLayout, FlowLayout

from gui.widgets.config_widget import ConfigWidget


@set_module_type('Widgets')
class ConfigFields(ConfigWidget):
    param_schema = [
        {
            'text': 'Field alignment',
            'key': 'w_field_alignment',
            'type': ('Left', 'Center', 'Right',),
            'default': 'left',
        },
        {
            'text': 'Label width',
            'key': 'w_label_width',
            'type': int,
            'has_toggle': True,
            'default': 150,
        },
        {
            'text': 'Margin left',
            'key': 'w_margin_left',
            'type': int,
            'default': 0,
        },
        {
            'text': 'Add stretch to end',
            'key': 'w_add_stretch_to_end',
            'type': bool,
            'default': True,
        },
    ]

    def __init__(self, parent, *args, **kwargs):
        super().__init__(parent=parent)

        self.conf_namespace = kwargs.get('conf_namespace', None)
        self.field_alignment = kwargs.get('field_alignment', Qt.AlignLeft)
        self.layout = CVBoxLayout(self)
        self.label_width = kwargs.get('label_width', None)
        self.auto_label_width = kwargs.get('auto_label_width', False)
        self.label_text_alignment = kwargs.get('label_text_alignment', Qt.AlignLeft)
        self.margin_left = kwargs.get('margin_left', 0)
        self.add_stretch_to_end = kwargs.get('add_stretch_to_end', True)
        self.flow_rows = kwargs.get('flow_rows', False)
        self.schema = kwargs.get('schema', [])

    @override
    def build_schema(self):
        """Build the widgets from the schema list"""
        clear_layout(self.layout)
        schema = self.schema
        if not schema:
            self.layout.addStretch(1)

            if hasattr(self, 'after_init'):
                self.after_init()
            return

        self.layout.setContentsMargins(self.margin_left, 0, 0, 5)
        row_layout = None
        last_row_key = None
        has_stretch_y = False
        auto_sized = []

        for param_dict in schema:
            if not isinstance(param_dict, dict):
                continue
            _type = param_dict.get('type', None)
            row_key = param_dict.get('row_key', None)
            if row_key != last_row_key and (
                    row_key is not None or _type != 'stretch'):
                if row_layout is not None:
                    self.layout.addLayout(row_layout)
                row_layout = (self.new_row_layout()
                              if row_key is not None else None)
                last_row_key = row_key

            if _type == 'stretch':
                if isinstance(row_layout, CHBoxLayout):
                    row_layout.addStretch(1)
                else:
                    self.layout.addStretch(1)
            elif _type == 'header':
                header = QLabel(tr(param_dict['text']))
                header.setObjectName('configFieldsHeader')
                self.layout.addWidget(header)
            else:
                has_stretch_y |= self._add_field(
                    param_dict, row_layout, auto_sized)

        if row_layout:
            self.layout.addLayout(row_layout)

        if self.auto_label_width:
            # biggest_label_width = 0
            # auto_size_fields = []
            # for param_dict in self.schema:
            #     key = convert_to_safe_case(param_dict.get('key', param_dict['text'].lower()))
            #     if param_dict.get('label_width', None):
            #         continue

            #     auto_size_fields.append(key)
            #     label_widget = getattr(self, f'{key}_lbl', None)
            #     if label_widget:
            #         biggest_label_width = max(biggest_label_width, label_widget.width())

            biggest_label_width = max(
                (width for _, width in auto_sized), default=0)
            for key, _ in auto_sized:
                getattr(self, f'{key}_lbl_ct').setFixedWidth(
                    biggest_label_width)

        if self.add_stretch_to_end and not has_stretch_y:
            self.layout.addStretch(1)

        if hasattr(self, 'after_init'):
            self.after_init()

    def _add_field(self, param_dict, row_layout, auto_sized):
        """Adds a field, returns whether it stretches vertically"""
        key = convert_to_safe_case(param_dict.get('key', param_dict['text'].lower()))
        label_position = param_dict.get('label_position', 'left')
        has_toggle = param_dict.get('has_toggle', False)
        visible = param_dict.get('visible', True)
        stretch_x = bool(param_dict.get('stretch_x', False))
        stretch_y = bool(param_dict.get('stretch_y', False))

        widget = get_field_widget(param_dict, parent=self)
        if not widget:
            print(f'Widget type {param_dict.get("type", "text")} not found in modules. Skipping field: {key}')
            return False

        current_value = self.config.get(key)
        if current_value is not None and hasattr(widget, 'set_value'):
            with block_signals(widget):
                widget.set_value(current_value)

        setattr(self, f'{key}_wgt', widget)

        if getattr(widget, 'DISABLE_DEFAULT_LABEL', False):
            label_position = None  # workaround for model combo box

        if stretch_x or stretch_y:
            current_policy = widget.sizePolicy()
            x_pol = QSizePolicy.Expanding if stretch_x else current_policy.horizontalPolicy()
            y_pol = QSizePolicy.Expanding if stretch_y else current_policy.verticalPolicy()
            widget.setSizePolicy(x_pol, y_pol)

        if hasattr(widget, 'build_schema'):
            widget.build_schema()

        param_layout = CHBoxLayout() if label_position == 'left' else CVBoxLayout()
        param_layout.setContentsMargins(2, 4, 2, 0)
        param_layout.setAlignment(self.field_alignment)
        setattr(self, f'{key}_lyt', param_layout)

        toggle = None
        if has_toggle:
            toggle = get_field_widget({'type': bool}, parent=self)
            toggle.setFixedWidth(toggle.sizeHint().width())
            setattr(self, f'{key}_tgl', toggle)
            toggle.stateChanged.connect(
                partial(self.toggle_widget, toggle, key))
            if not visible:
                toggle.setVisible(False)

        if label_position is not None:
            param_layout.addWidget(self._create_label(
                param_dict, key, label_position, toggle, auto_sized))

        if toggle is not None and label_position != 'top':
            param_layout.addWidget(toggle)

        param_layout.addWidget(widget)

        if isinstance(param_layout, CHBoxLayout) and not stretch_x:
            param_layout.addStretch(1)

        if isinstance(row_layout, FlowLayout):
            param_container = QWidget()
            param_container.setLayout(param_layout)
            row_layout.addWidget(param_container)
        elif row_layout:
            row_layout.addLayout(param_layout, int(stretch_x))
        else:
            self.layout.addLayout(param_layout, int(stretch_y))

        if not visible or has_toggle:
            widget.setVisible(False)

        return stretch_y

    def _create_label(self, param_dict, key, label_position, toggle, auto_sized):
        """Creates a field's label container"""
        visible = param_dict.get('visible', True)
        tooltip = param_dict.get('tooltip', None)
        label_layout = CHBoxLayout()
        label_layout.setAlignment(self.label_text_alignment)
        param_label = QLabel(tr(param_dict['text']))
        param_label.setAlignment(self.label_text_alignment)
        if not visible:
            param_label.setVisible(False)
        if label_position == 'left':
            param_label.setMinimumHeight(22)
        setattr(self, f'{key}_lbl', param_label)
        label_layout.addWidget(param_label)

        label_extra_width = 0
        if tooltip:
            from gui.gui_utils.help_icon import HelpIcon
            info_label = HelpIcon(parent=self, tooltip=tr(tooltip))
            info_label.setAlignment(self.label_text_alignment)
            label_extra_width += 22
            label_layout.addWidget(info_label)

        if toggle is not None and label_position == 'top':
            label_extra_width += toggle.width()
            label_layout.addWidget(toggle)

        # Wrap in a QWidget container to enforce width
        label_container = QWidget()
        label_container.setLayout(label_layout)
        if not visible:
            label_container.setVisible(False)
        setattr(self, f'{key}_lbl_ct', label_container)

        label_width = param_dict.get('label_width', None) or self.label_width
        if label_width:
            label_container.setFixedWidth(label_width)
        else:
            # param_lbl_width = param_label.width()
            param_lbl_ideal_width = (
                param_label.fontMetrics().boundingRect(
                    param_label.text()).width()
                + 20 + label_extra_width
            )
            # if param_lbl_width > 300:
            #     pass
            auto_sized.append((key, param_lbl_ideal_width))
        return label_container

    def new_row_layout(self):
        return FlowLayout(justify=True) if self.flow_rows else CHBoxLayout()

    @override
    def load(self):
        """Loads the widget values from the config dict"""
        with block_signals(self):
            for param_dict in self.schema:
                _type = param_dict.get('type', 'text')  # todo dedupe
                skip_types = ('stretch', 'header')
                if _type in skip_types:
                    continue

                key = convert_to_safe_case(param_dict.get('key', param_dict['text'].lower()))
                widget = getattr(self, f'{key}_wgt', None)
                if not widget:
                    print(f'Widget `{key}_wgt` not found in config fields. Skipping.')
                    continue
                config_key = f"{self.conf_namespace}.{key}" if self.conf_namespace else key

                config_value = self.config.get(config_key, None)
                has_config_value = config_value is not None


                if param_dict.get('has_toggle', False):
                    toggle = getattr(self, f'{key}_tgl', None)
                    if toggle:
                        toggle.setChecked(has_config_value)
                        widget.setVisible(has_config_value)
                #
                # is_encrypted = param_dict.get('encrypt', False)
                # if is_encrypted:
                #     # todo decrypt
                #     pass

                if hasattr(widget, 'set_value'):  # todo
                    if self.__class__.__name__ == 'HeaderFields':
                        pass
                    if has_config_value:
                        set_widget_value(widget, config_value)
                    else:
                        set_widget_value(widget, param_dict.get('default', ''))
                        
        self.refresh_visibility()

    def load_config(self, config=None):
        """Only accepts keys that are in the schema"""
        super().load_config(config)

        schema_keys = [convert_to_safe_case(param_dict.get('key', param_dict['text'].lower()))
                       for param_dict in self.schema
                       if param_dict.get('type', 'text') not in ('stretch', 'header')]

        # Collect namespaces owned by widgets with use_namespace
        owned_namespaces = set()
        for param_dict in self.schema:
            ns = param_dict.get('use_namespace')
            if ns:
                owned_namespaces.add(ns)

        filtered_config = {}
        for key, value in self.config.items():
            # Keep keys that belong to a child widget's namespace
            if any(key.startswith(f"{ns}.") for ns in owned_namespaces):
                filtered_config[key] = value
                continue

            if self.conf_namespace and key.startswith(f"{self.conf_namespace}."):
                schema_key = key[len(f"{self.conf_namespace}."): ]
            else:
                schema_key = key

            if schema_key in schema_keys:
                filtered_config[key] = value

        self.config = filtered_config

    @override
    def get_config(self):
        config = super().get_config()
        format_block_keys = []
        for param_dict in self.schema:
            if param_dict.get('format_blocks', False):
                param_key = convert_to_safe_case(
                    param_dict.get('key', param_dict['text'].lower()))
                config_key = (f"{self.conf_namespace}.{param_key}"
                              if self.conf_namespace else param_key)
                format_block_keys.append(config_key)

            # Hoist format_block_keys from model param schemas
            if param_dict.get('type') == 'model':
                param_key = convert_to_safe_case(
                    param_dict.get('key', param_dict['text'].lower()))
                config_key = (f"{self.conf_namespace}.{param_key}"
                              if self.conf_namespace else param_key)
                widget = getattr(self, f'{param_key}_wgt', None)
                if widget and hasattr(widget, 'config_widget'):
                    for mp in widget.config_widget.schema:
                        if mp.get('format_blocks', False):
                            mp_key = convert_to_safe_case(
                                mp.get('key', mp['text'].lower()))
                            format_block_keys.append(
                                [config_key, 'model_params', mp_key])
                    # Strip nested _format_block_keys from model_params
                    model_val = config.get(config_key)
                    if isinstance(model_val, dict):
                        mp = model_val.get('model_params')
                        if isinstance(mp, dict) \
                                and '_format_block_keys' in mp:
                            config[config_key] = dict(model_val)
                            config[config_key]['model_params'] = {
                                k: v for k, v in mp.items()
                                if k != '_format_block_keys'}

        if format_block_keys:
            # `existing` includes the copy persisted by the last save, so a
            # plain concat re-appends the same keys on every save. Entries can
            # be lists, so dedupe by equality rather than with a set.
            merged = []
            for key in config.get('_format_block_keys', []) + format_block_keys:
                if key not in merged:
                    merged.append(key)
            config['_format_block_keys'] = merged
        return config

    @override
    def update_config(self):
        config = {}
        for param_dict in self.schema:
            # is_table_field = param_dict.get('is_table_field', False)
            # if is_table_field:
            #     continue
            _type = param_dict.get('type', 'text')  # todo dedupe
            skip_types = ('stretch', 'header')
            if _type in skip_types:
                continue

            param_key = convert_to_safe_case(param_dict.get('key', param_dict['text'].lower()))
            config_key = f"{self.conf_namespace}.{param_key}" if self.conf_namespace else param_key

            widget_toggle = getattr(self, f'{param_key}_tgl', None)
            if widget_toggle:
                if not widget_toggle.isChecked():
                    config.pop(config_key, None)
                    continue
                
            widget = getattr(self, f'{param_key}_wgt', None)
            if not widget:
                print(f'Widget `{param_key}_wgt` not found in config fields. Skipping.')
                continue

            if hasattr(widget, 'get_value'):
                widget_value = widget.get_value()
                if getattr(widget, 'use_namespace', None):
                    config.update(widget_value)
                else:
                    config[config_key] = widget_value

        self.config = config
        super().update_config()
        self.refresh_visibility()

    def refresh_visibility(self):
        """Refreshes the visibility of widgets based on their visibility predicates"""
        for param_dict in self.schema:
            _type = param_dict.get('type', 'text')  # todo dedupe
            skip_types = ('stretch', 'header')
            if _type in skip_types:
                continue

            key = convert_to_safe_case(param_dict.get('key', param_dict['text'].lower()))
            widget = getattr(self, f'{key}_wgt', None)
            if not widget:
                continue

            visibility_predicate = param_dict.get('visibility_predicate', None)
            if visibility_predicate and callable(visibility_predicate):
                takes_params = len(inspect.signature(visibility_predicate).parameters) > 0
                if takes_params:
                    is_visible = visibility_predicate(self)
                else:
                    is_visible = visibility_predicate()
                label_widget = getattr(self, f'{key}_lbl', None)
                label_container = getattr(self, f'{key}_lbl_ct', None)
                toggle_box = getattr(self, f'{key}_tgl', None)
                target = label_container or label_widget
                if target:
                    target.setVisible(is_visible)

                if toggle_box:
                    toggle_box.setVisible(is_visible)
                    widget.setVisible(is_visible and toggle_box.isChecked())
                else:
                    widget.setVisible(is_visible)

    def agent_fields(self):
        """{key: (label, widget, toggle, readonly)} of each field shown to the user."""
        fields = {}
        for param_dict in self.schema:
            if param_dict.get('type', 'text') in ('stretch', 'header') or not param_dict.get('visible', True):
                continue
            key = convert_to_safe_case(param_dict.get('key', param_dict['text'].lower()))
            widget = getattr(self, f'{key}_wgt', None)
            toggle = getattr(self, f'{key}_tgl', None)
            shown = toggle.isVisibleTo(self) if toggle else widget is not None and widget.isVisibleTo(self)
            if shown and hasattr(widget, 'get_value'):
                readonly = param_dict.get('readonly', False) or not widget.isEnabled()
                fields[key] = (param_dict.get('text', key), widget, toggle, readonly)
        return fields

    @override
    def agent_visualisation(self):
        lines = []
        for key, (label, widget, toggle, readonly) in self.agent_fields().items():
            if toggle and not toggle.isChecked():
                value = '(off)'
            else:
                value = json.dumps(widget.get_value(), default=str)
                if len(value) > 200:
                    value = value[:200] + '...'
            lines.append(f'    - {label} ({key}): {value}{" (readonly)" if readonly else ""}')
        return '\n'.join(['Fields:', *lines]) if lines else ''

    @llm_tool(
        name='set_field',
        description='Set the value of a field in this form and save it',
        params={
            'key': 'Key of the field, as listed under Fields',
            'value': 'The new value, as JSON for numbers, booleans, lists and objects',
        },
    )
    def set_field(self, key: str, value: str):
        fields = self.agent_fields()
        if key not in fields:
            raise ValueError(f'No field {key!r}, the fields are: {", ".join(fields)}')
        _, widget, toggle, readonly = fields[key]
        if readonly:
            raise ValueError(f'Field {key!r} is readonly')
        if not isinstance(widget.get_value(), str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                pass
        with block_signals(self):
            if toggle:
                toggle.setChecked(True)
                widget.setVisible(True)
            widget.set_value(value)
        self.update_config()

    def toggle_widget(self, toggle, key, _):
        widget = getattr(self, f'{key}_wgt')
        widget.setVisible(toggle.isChecked())

    def clear_fields(self):
        """Clears all fields in the config widget"""
        for param_dict in self.schema:
            key = convert_to_safe_case(param_dict.get('key', param_dict['text'].lower()))
            widget = getattr(self, f'{key}_wgt', None)
            if widget and hasattr(widget, 'clear_value'):
                widget.clear_value()