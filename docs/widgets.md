# Widgets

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

## In-app tools (`@llm_tool`)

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