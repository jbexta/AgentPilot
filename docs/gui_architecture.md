# GUI Architecture

The codebase implements a three-tier abstraction system for building hierarchical UIs, where complexity is progressively abstracted into reusable components:

**The Hierarchy:**

**Pages:** Highest level - Widget definitions
**Widgets:** Mid level - Configurable interfaces
**Fields:** Lowest level - Input fields

The Abstraction Philosophy:
1. Fields handle their own rendering and value management
2. Widgets handle schema interpretation and config flow
3. Pages just declare "what" (data source, schema), not "how" (UI logic)

All UI logic lives in reusable Widgets and Fields. This means:
- Pages are easily maintainable
- New pages are trivial to create
- Widgets are testable in isolation
- Consistent UX across the app

## Pages

Pages are special widgets with a navigation button added to the sidebar or settings page for users to navigate to. They are typically thin widget definitions, inheritting from any ConfigWidget derived class.

Pattern: Pages instantiate re-usable Widgets with specific configurations rather than implementing UI logic themselves.

Example: Page_Tool_Settings (src/plugins/workflows/pages/tools.py)
```
class Page_Tool_Settings(ConfigDBTree):  # ← Extends ConfigDBTree widget
  display_name = 'Tools'
  icon_path = ":/resources/icon-tool.png"
  page_type = 'any'  # ← 'main', 'settings' or 'any'

  def __init__(self, parent):
      super().__init__(
          parent=parent,
          manager='tools',           # ← Manager of the items
          query="...",              # ← What data to show
          schema=[...],             # ← Tree columns
          config_widget=self.Tool_Config_Widget(parent=self),  # ← Right panel
          layout_type='horizontal',
          searchable=True,
          # ... more configuration
      )

  class Tool_Config_Widget(ChattableWorkflowWidget):  # ← Nested widget class
      ...
```
The Page mostly configures, it:
1. Extends ConfigDBTree widget
2. Configures it with a manager, query and schema
3. Specifies the config widget for the selected item
4. Overrides methods only where it needs to, like on_edited()

### Nested Widget Classes

Pages define widget subclasses inline to configure them, e.g. Page_Entities (src/plugins/workflows/pages/agents.py):

```
class Page_Entities(ConfigDBTree):
  def __init__(self, parent):
      super().__init__(
          config_widget=self.Entity_Config_Widget(parent=self),  # ←
      )

  class Entity_Config_Widget(WorkflowSettings):  # ← Nested class
      # ... configuration ...
```

This keeps related configurations together while maintaining separation.

**All page modules:** Modules, Secrets, System, Icons, Settings, Display, Daemons, Environments, Telephony, Blocks, Embroidery, Tasks, Models, Companies_house, Voice_training_settings, Contacts, Chat, Contexts, Product_search, Videos, Jobs, Projects, Open_food, Agents, Slopify, Voices, Ebay_settings, Company_search, Tools, Ebay, Usage, Voice_models, Skills, Finance, Files, Codex, Claude, Post its

## Widgets

Widgets are reusable configurable components that have a specific functionality.
They can orchestrate multiple fields or other widgets
Ideally they extend ConfigWidget, or any other class derived from ConfigWidget

Key built-in Widgets:
{{ ConfigWidget }}
{{ ConfigFields }}
{{ ConfigJoined }}
{{ ConfigTabs }}
{{ ConfigPages }}
{{ ConfigDBTree }}

a) ConfigFields - Schema-driven form builder
- Takes a schema list defining fields
- Dynamically instantiates Field widgets via get_field_widget()
- Auto-binds values to/from config dict

b) ConfigDBTree - Database-backed tree view with config panel
- Left panel: Tree view of database items (with folders)
- Right panel: Configuration widget for selected item
- Handles CRUD operations, search, filtering

c) ConfigJoined - Combines multiple widgets
- Vertical or horizontal layout
- Aggregates configs from child widgets

d) WorkflowSettings - Complex workflow designer
- Visual graph editor with drag-drop
- Combines header fields + workflow canvas + member config
- A complete specialized configuration interface

e) Other specialized widgets:
- AgentSettings, InputSettings, NotifSettings, etc.
- Domain-specific configurations built from Fields/Widgets

Widget Responsibilities:

- Schema building: `build_schema()` - construct UI from schema
- Config loading: `load_config(json_config)` - populate from data source
- UI loading: `load()` - load UI from the config
- Signal an update: `update_config()` - runs `save_config()` at each level as it propagates up
- Config extraction: `get_config()` - serialize current state
- Config saving: `save_config()` - persist to database: a ConfigDBTree saves to its selected row, other widgets only save if they have a `data_source`

Propagation:
a) Down from root to all leaf widgets:
- `build_schema()`
-` load_config()`
- `load()`

b) Up from any leaf widget to the root, or the nearest ConfigDBTree:
- `update_config()`

Any widget can set the boolean attribute `self.propagate_config`. When it's off, the widget's `update_config` stops before its parent, a ConfigJoined parent leaves it out of `get_config`, and a ConfigTabs/ConfigPages parent skips it in `load_config`.
It is **off by default**, and each widget takes its parent's value when it is constructed. `update_config` checks the flag of every widget it passes through, so all of them need it on. Set `self.propagate_config = True` in the subtree root's `__init__`, **before** it builds any child widgets, so they inherit it (see `MediaSettings.__init__`). ConfigJoined and ConfigTable also take it as a `propagate_config` kwarg (ConfigTable defaults it to off). ConfigDBTree turns it off and ends propagation there.

### In-app tools (`@llm_tool`)

Any widget or page method can be exposed to agents as a tool that controls the UI, by decorating it with `@llm_tool` from `utils.helpers`, bare or with arguments:

```python
@llm_tool(
    name='add',
    description='Add a new item to the tree',
    params={'name': 'Name of the new item'},
)
def add_item(self, name: str = None):
    ...
```

- `name`: tool name, defaults to the method name. It is prefixed with the snake-cased defining class, e.g. `config_db_tree_add`.
- `description`: defaults to the method docstring.
- `params`: maps exposed parameter names to descriptions. When omitted, every signature parameter is exposed. `params={}` exposes none.
- `confirm=True`: the user must approve each call before it runs, in every agent type (LLM, Claude Code and ACP agents).
- `display`: for manager tools, `display(manager, kind, **args)` returns the markdown the call's bubble shows instead of its arguments (see `BaseManager.delete_item`).
- Annotations `str`, `int`, `float` and `bool` map to JSON schema types; anything else, including `Optional[int]`, is a string. Parameters without a default are required.
- The return value is sent back to the agent as the tool output (`None` -> `Done`). Raise an exception to return an error.

Tools are discovered automatically from the classes, nested ones included, of every imported module under `core`, `gui`, `plugins` and `utils`. Each is listed once, under the class that defines it, on the Tools page in the `Application/<module>` folder (e.g. `Application/config_db_tree`), and selected in an agent's tool list like workflow tools. Selecting a folder selects every tool in it, including ones added later.

**Widget references**

Because a widget class can be on screen many times, a non-root tool takes an extra required `widget` argument, e.g. `w3`. The agent gets these references from `view_ui`, which walks the visible UI with `get_agent_visualisation(refs)` and prints a `Tools [wN]:` block for each widget that has tools. A call fails if the referenced widget is no longer in view, so the agent calls `view_ui` again.

- Mark a class with `_ap_llm_tool_root = True` to make the tools it defines unprefixed and called without a `widget` argument. `MainPages` does this for `view_ui`, `restart_app`, `read_console`, `dump_stacks` and `reload_modules`. Inherited tools are unaffected, so `switch_page` (defined on `ConfigCollection`) is still `config_collection_switch_page` and takes a `widget`.
- Override `agent_visualisation()` to describe a widget's state to the agent (see `VideoStudio`). Override `get_agent_visualisation(refs)` to control which children are walked (see `FileTree`).
- The caller fills in these parameters when a tool has them: `refs` (its reference list, cleared, to number widgets itself; only `view_ui` needs this), `caller_context_id` (its chat) and `caller_member`. They aren't hidden from the schema, so list the other parameters in `params`.

**Manager tools**

`@llm_tool` methods of a manager loaded on the system are root tools named after it, e.g. `blocks_list`, listed under `Application/managers/<manager>`. Every manager with a `table_name` gets the generic tools `list`, `get`, `add`, `update` and `delete` (which needs confirming) from `BaseManager`, unless it sets `llm_crud = False` like `ModuleManager`. Managers add their own too, e.g. `tasks_run` and `telephony_call`. A ConfigDBTree whose manager isn't loaded on the system offers the generic tools itself, as `config_db_tree_list` and so on.

**All widget modules:** Config_tabs, Config_tree, Config_json_db_tree, Config_joined, Config_db_tree, Config_voice_tree, Config_json_tree, Config_pages, Config_side_tabs, Config_fields, Config_collection, Filter_builder, Config_widget, Config_table, Config_ext_tree, Overlay, Query_settings, Memory_files, Git_checkpoint_settings, Notif_settings, Computer_use_settings, File_tree_vcs, Audio_settings, File_tree_deploy, Media_settings, Chat_widget, Video_settings, User_settings, Agent_tools, Live_agent_settings, Github_account, Grok_settings, Text_settings, Decision_settings, Codex_settings, Generate_widget, Agent_settings, Code_settings, Fund_map, Multi_preview, Agent_context, Agent_kind_tree, Deploy_panel, Probability_settings, Git_diff_settings, Cc_user_settings, Text_generate_popup, Acp_agent_settings, Prompt_settings, Vcs_panel, Contact_settings, Wait_settings, Input_settings, Set_variable_settings, Image_settings, Message_collection, File_tree, Condition_settings, Claude_code_settings, Workflow_settings, Workflow_popup

## Fields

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

### Common field kwargs

A field is created by `get_field_widget(schema_dict, parent)` (`gui/gui_utils/helpers.py`), which passes the **whole** schema dict to the field class as kwargs. So these keys can be used with any field module:

- `type`: which field to create, defaults to `'text'`. `str`, `int`, `float` and `bool` map to Text, Integer, Float and Boolean, a tuple or list makes a Combo of those items, and any other value is a field module name (`'model'`, `'combo'`, `'file_picker'`, …)
- `default`: the value set by `clear_value()`, for fields that don't define their own
- `tooltip`: the field's tooltip
- `readonly`: makes the field read-only, or disables it if it has no `setReadOnly`

Every other key is read, or ignored, by the field itself, e.g. `width`, `placeholder`, `items`, `minimum`/`maximum`/`step` or `num_lines`. A field's `option_schema` lists its main ones.

## Schema-Driven UI

Some widgets have a `schema` attribute, a list of dictionaries. What an entry means depends on the widget: in a ConfigFields it's a form field, in a tree or table it's a column.

### Field schema (ConfigFields)

```python
schema = [
    {
        'text': 'Name',         # Label
        'key': 'name',          # Config key
        'type': str,            # Field type
        'default': '',
        'width': 150,           # Read by the field itself
    },
]
```

For each entry, ConfigFields (`gui/widgets/config_fields.py`) creates the field with `get_field_widget()`, binds it to the config key and handles value serialization. It reads these keys:

- `text`: the label
- `key`: the config key, defaults to the safe-cased `text`
- `type`: str/int/float/bool, a tuple or list (a Combo), or any field module name (`'model'`, `'combo'`, …). Defaults to `'text'`. Two special types add no field: `'stretch'` adds a stretch and `'header'` a header label showing `text`
- `default`, `tooltip`, `readonly`: see Common field kwargs
- `visible`: hides the field and its label when False
- `has_toggle`: adds a checkbox that shows or hides the field
- `label_position`: `'left'` (default), `'top'`, or `None` for no label
- `label_width`: a fixed label width
- `stretch_x`, `stretch_y`: let the field expand horizontally or vertically
- `row_key`: consecutive fields with the same `row_key` are put on one row
- `visibility_predicate`: a callable deciding whether the field is shown
- `format_blocks`: the value is a template that can use blocks
- `use_namespace`: the field owns config keys under this namespace (`<namespace>.<key>`)

The whole dict is also passed to the field as kwargs, so each field reads its own extras (`width`, `placeholder`, `items`, `minimum`/`maximum`/`step`, `num_lines`, …).

### Column schema (trees and tables)

In ConfigDBTree, ConfigJsonTree and ConfigTable, each entry is a column, not a field. All three read:

- `text`: the column header
- `key`: the column's key, defaults to `text`
- `visible`: hides the column
- `width`: the column width
- `stretch`: the column fills the remaining width

The trees (ConfigTree subclasses, drawn by `gui/gui_utils/base_tree_widget.py`) also read:

- `type`: a column whose `type` isn't `'text'`/`str` gets a field widget in each cell, made by `get_field_widget()` from the column's dict, so `default`, `readonly` and the field's own kwargs apply to it
- `wrap_text`: wraps the cell text
- `multiline`: edits the cell in a multi-line editor
- `hide_header`: leaves the column header blank
- `image_key`: the key of the column holding the item's icon or avatar

And some are read by one widget only:

- `is_config_field` (ConfigDBTree): the value is stored in the item's JSON config rather than a database column
- `change_callback` (ConfigDBTree): called after a config field is edited
- `on_edit_reload` (ConfigJsonTree): reloads the tree after the cell is edited
- `format` (ConfigTable): a function applied to each cell value