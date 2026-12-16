# Fields

Fields are atomic, reusable input field, typically used from a ConfigFields or ConfigTree derived widget.

- Purpose: Individual form controls (text inputs, combos, buttons, color
pickers, etc.)
- Examples: Text, Combo, Boolean, FilePicker, ModelField
- Key traits:
- Extend Qt base widgets (QWidget, QLineEdit, etc.)
- Most implement `get_value()` and `set_value()`. Some inherit them (Font, Module and Venv from BaseCombo), some only read a value (PopupButton and ConditionPopupButton have just `get_value()`), and action fields (Button, PresetMenu) hold no value at all
- Self-contained with their own validation and styling
- Have an `option_schema` listing the options they can be configured with, as `f_`-prefixed keys. It's empty for fields with no options of their own

**All field modules:** Boolean, Model, Venv, Multi_select, Color_picker, Float, Integer, Popup_list, Condition_popup_button, File_picker, Preset_menu, Member_type_menu, Input_target, Text, Popup_button, Media_upload, Secret, Project_type_menu, Entity, Module, Input_source, Button, List, Combo, Image, Font, Button_toggle

## Common field kwargs

A field is created by `get_field_widget(schema_dict, parent)` (`gui/gui_utils/helpers.py`), which passes the **whole** schema dict to the field class as kwargs. So these keys can be used with any field module:

- `type`: which field to create, defaults to `'text'`. `str`, `int`, `float` and `bool` map to Text, Integer, Float and Boolean, a tuple or list makes a Combo of those items, and any other value is a field module name (`'model'`, `'combo'`, `'file_picker'`, …)
- `default`: the value set by `clear_value()`, for fields that don't define their own
- `tooltip`: the field's tooltip
- `readonly`: makes the field read-only, or disables it if it has no `setReadOnly`

Every other key is read, or ignored, by the field itself, e.g. `width`, `placeholder`, `items`, `minimum`/`maximum`/`step` or `num_lines`. A field's `option_schema` lists its main ones.