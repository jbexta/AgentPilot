# Project Overview

This application is a modular desktop platform built with Python, PySide6 and qAsync. At its core, it features a dynamic architecture where modules—ranging from backend services to interactive GUI widgets—are loaded and can be modified, even at runtime. This design empowers both developers and users to customize functionality and adapt the user interface to their evolving needs.

Beyond its modular foundation, the application ships with a powerful and extensible workflow engine, a task scheduler, project manager and workflow library. Together, these tools provide a robust environment for building AI agents and interactive user interfaces with ease.

## Dependencies
- Uses Poetry for dependency management (pyproject.toml)
- Python 3.11 required (any 3.11.x)
- Core dependencies: PySide6, qasync, keyring, pyautogui, cryptography. Plugin dependencies (e.g. jinja2, openai) are declared in each plugin's `plugin.toml` (see Plugins).
- LiteLLM is vendored at `src/plugins/litellm/litellm`, not installed from PyPI. `src/__main__.py` adds it to `sys.path`, as it does `src/plugins/finance/vendor`.

## Architecture Overview

The application follows a modular, plugin-based architecture centered around the `SystemManager`:

- **SystemManager** (`src/gui/main.py`): Central orchestrator. It creates the `ModuleManager` itself, then uses it to find and build every other Manager module. When `modules.py` is reloaded, the `ModuleManager` is rebuilt first.

- **ModuleManager** (`src/core/managers/modules.py`): A special `manager` module that loads and maintains all modules, even other `manager` modules.

All modules fall under a specific type, each of these types are defined as `controller` modules under `src/core/controllers/`.
Note that because Controllers are themselves a type of module, they have their own `controller` module (`src/core/controllers/controllers.py`)
Plugins can define their own module types with a controller module in the plugin (see Plugins).

The types of modules (Controllers) built in to the app are listed below:

### Core module types:

- **Controllers**: Define different types of modules and how they're tested 
- **Connectors**: Handle connections to external sources such as databases 
- **Daemons**: Background processes that run continuously 
- **Managers**: Initialized on startup, often a collection and have CRUD abilities with persistance to a database table 
- **Utils**: Reusable methods, classes and helpers that don't depend on the GUI 

### GUI module types:

- **Fields**:  QWidget modules that represent a single data field, such as a text field, a number field, a checkbox, etc 
- **Gui_utils**:  Reusable GUI classes: helpers, buttons, menus, dialogs, delegates, layouts etc 
- **Highlighters**:  Define the syntax highlighting of text areas for different files and languages 
- **Pages**:  QWidget modules that are composed of configured Widget definitions 
- **Widgets**:  QWidget modules that can be used as a component of a page or used as a workflow member settings widget 

### Plugin module types:

#### Projects

- **Web_stacks**: Runtimes that serve a Website project: how to recognise one, what to run for it, and where the preview points 
- **Project_types**: Modules for project types 

#### Studio

- **Audio_effects**: Audio effects modules define sound transformations and filters for audio 
- **Image_effects**: Image effects modules define visual transformations and filters for images and videos 
- **3d_operations**: AI-powered 3D operations (generate, remix, etc.) 
- **Audio_operations**: AI-powered audio operations (remix, extend, transcribe, etc.) 
- **Image_operations**: AI-powered image operations (remix, outpaint, etc.) 
- **Text_operations**: AI-powered text operations (summarize, translate, etc.) 
- **Video_operations**: AI-powered video operations (remix, extend, transcribe, etc.) 
- **Studios**: Studio modules define editors for creating and modifying different types of content. 
- **Image_tools**: Image tool modules define the canvas tools (brush, eraser, etc.) used by the image studio. 

#### Telephony

- **Carriers**: Carrier modules place and receive phone calls and bridge them to the OpenAI SIP endpoint for live agents 

#### Workflows

- **Behaviors**: Behavior modules define how a workflow is executed, there is only one built-in behavior. Behaviors can be adapted to support different types of workflows. 
- **Bubbles**: Bubble modules define the appearance and behavior of message bubbles 
- **Environments**: Environment modules define a code execution environment 
- **Members**: Member modules define the different types of members available in a Workflow 
- **Providers**: Provider modules serve AI models from a dedicated service 

## GUI Architecture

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

### Pages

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

#### Nested Widget Classes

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

### Widgets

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

#### In-app tools (`@llm_tool`)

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

### Fields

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

#### Common field kwargs

A field is created by `get_field_widget(schema_dict, parent)` (`gui/gui_utils/helpers.py`), which passes the **whole** schema dict to the field class as kwargs. So these keys can be used with any field module:

- `type`: which field to create, defaults to `'text'`. `str`, `int`, `float` and `bool` map to Text, Integer, Float and Boolean, a tuple or list makes a Combo of those items, and any other value is a field module name (`'model'`, `'combo'`, `'file_picker'`, …)
- `default`: the value set by `clear_value()`, for fields that don't define their own
- `tooltip`: the field's tooltip
- `readonly`: makes the field read-only, or disables it if it has no `setReadOnly`

Every other key is read, or ignored, by the field itself, e.g. `width`, `placeholder`, `items`, `minimum`/`maximum`/`step` or `num_lines`. A field's `option_schema` lists its main ones.

### Schema-Driven UI

Some widgets have a `schema` attribute, a list of dictionaries. What an entry means depends on the widget: in a ConfigFields it's a form field, in a tree or table it's a column.

#### Field schema (ConfigFields)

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

#### Column schema (trees and tables)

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

## Database and Persistence

- SQLite database (`data.db`) stores contexts, messages, configurations
- Message history with branching support
- Workflow state persistence and resumption

### Database Upgrades

On startup, `Main.check_db()` compares the database's `app_version` setting to the newest version in `SQLUpgrade.versions` (`src/utils/sql_upgrade.py`). If it's older, it asks once whether to upgrade (No quits the app), then runs each newer version's method (`v0_5_0`, `v0_6_0`, …) in order on a copy of `data.db`. The original is kept as `data.db.old`, or `data.db.old.old` and so on if that exists. A database from a newer version than the app makes it quit.

- Schema changes go in the current version's method, never in a released one. Each method ends by setting `app_version` to its own version.
- Mirror them in `Main.patch_db()`, which runs on every startup, so databases already on the current version get them too.

### Baking

Baking saves an item from the database into a file in the source code, so it ships with the app. Right-click an item and choose Bake. Baking is only possible when running from source.

**Baking items** (blocks, agents, skills, tasks, …) saves the database entry as a YAML file in `src/utils/baked/[table]`, or in a plugin's `baked/[table]` (see Plugins). When running from source, the YAML is loaded back into the database on every startup. So edit items in the app, not the YAML, or your change will be overwritten.

**Baking modules** saves a module database entry as a `.py` file in the source code. Here the file is the source of truth, and it's loaded into the database on every startup. So for modules, edit the `.py` files directly. Modules that aren't baked only exist in the database, so their database entry is the source of truth. They're only loaded when the System setting "Allow importing db modules" is on (off by default).

Baked files are kept in sync with the database automatically, so they never need re-baking by hand.
- **Items:** whenever a baked item is saved, renamed or moved in the app, its YAML file is rewritten, and a rename removes the old file. Items that aren't baked have no YAML file and are left alone.
- **Modules:** new modules are baked as soon as they're created from within the application. Whenever a baked module is saved or renamed in the app, its `.py` file is rewritten, and a rename removes the old file.

## Live modification


## Features

`features.yaml` at the project root describes the app's features as a nested mapping by name, each with an optional `desc`. Each plugin keeps its own in its folder. Tests mark the steps testing a feature with `with ui.feature('GUI/Pages/System'):`, and an Application project's Features tab shows and edits them all.

Renaming or moving a feature rewrites its `ui.feature('...')` paths in `tests/`. The Tests tab groups steps by feature and flags paths that aren't features, and Add Test only offers features without a test.

## Plugins
An AgentPilot plugin is a collection of modules bundled together.

By organizing related modules into a single plugin, all modules related to a feature or integration are kept together, making development and maintenance easier.

The application automatically discovers and loads plugins from the `src/plugins` directory at startup. Each module inside a plugin is registered and made available in the app.

### Plugin Structure

Plugins are stored in a folder under `src/plugins`.
A plugin called `my_plugin` would be stored under `src/plugins/my_plugin`.

Modules within a plugin should be organized by type (e.g., managers, providers, widgets, etc.) where each has its own folder inside the directory, mirroring the core codebase structure. If the plugin has many different types of modules, the module folders can optionally be grouped into `core` and `gui` folders like the main codebase does.

Example structure:
```
src/
    plugins/
        my_plugin/
            __init__.py
            plugin.toml
            features.yaml
            CLAUDE.md
            AGENTS.md
            baked/
            pages/
                __init__.py
                my_page_module.py
            widgets/
                __init__.py
                my_widget_module.py
            managers/
                __init__.py
                my_manager_module.py
            [any other type of module]/
                [my_other_module.py]
```

Besides its modules, a plugin folder can hold:
- `plugin.toml`: its pip dependencies (see Dependencies).
- `features.yaml`: its features (see Features).
- `baked/`: its baked items, by table like `src/utils/baked`. New bakes go to `src/utils/baked`; move a YAML here to ship it with the plugin, and it's rewritten here from then on.
- `CLAUDE.md` / `AGENTS.md`: context for coding agents, written by the Context tab of the plugin's own project, which the app creates under Agent Pilot.

### How Plugins Are Discovered

Each module type's controller scans `src/plugins` for its modules:
- In `<plugin>/<type folder>/` (the last part of `load_to_path`, e.g. `pages/`), or else the full `load_to_path` (e.g. `<plugin>/gui/pages/`), which allows the `core`/`gui` grouping. Sub-folders are scanned too, except `core` and `gui`.
- Names starting with `_`, and files named `base`, are skipped.
- A file with several classes only registers the one marked `@set_module_type('<Type>')` (from `utils.helpers`).

### Dependencies

List the plugin's pip dependencies in its `plugin.toml`, then run `python scripts/sync_plugin_deps.py` to regenerate the plugins group in `pyproject.toml`, which is never edited by hand. Conflicting pins across plugins are an error.

```toml
[plugin]
name = "my_plugin"
version = "0.1.0"
description = "What the plugin does"

[dependencies]
some-package = { version = "1.2.3", import = "some_package" }
```

### Defining Module Types

A plugin can define its own module types, with a Controller module in its `controllers/` folder:

```python
from core.managers.modules import ModulesController


class MyThingsController(ModulesController):
    def __init__(self, system):
        super().__init__(
            system,
            module_type='my_things',
            load_to_path='plugins.my_plugin.my_things',
            class_based=True,
            inherit_from='MyThing',
            description='Short description',
            long_description='What these modules are for',
        )
```

The type's modules live in `load_to_path`, here `src/plugins/my_plugin/my_things/`, and other plugins can add more in their own `my_things/` folder. The Workflows plugin defines Members, Providers, Behaviors, Bubbles and Environments this way.

### Features

A plugin can keep a `features.yaml` in its folder, in the same format as the one at the project root. The Features tab of an Application project shows them under `Plugins`, and writes edits back to the plugin's own file.
## Workflow Engine Overview

The Workflow Engine provides a graph-based execution environment for designing infinitely nestable, AI-driven workflows.
The underlying engine handles state management, dependency resolution, message persistence, and asynchronous execution—while supporting real-time interaction and branching contexts.

### Members
Member types by category, as grouped in the add-member menu, plus `Workflow` (see below):

- **Blocks**: Code, Prompt, Text
- **Conversation**: Agent, Claude Code, Codex, Contact, Grok, Live Agent, Muse Code, User
- **Flow**: Condition, Decision, Iterate, Node, Probability
- **Git**: Git Checkpoint, Git Diff
- **Media**: Audio, Image, Video
- **System**: Notif, Query, State, Wait

Each member type is a `Members` module in a category folder, either under `src/plugins/workflows/members/<category>` or under `members/<category>` in another plugin.
The folder name sets its category in the add-member menu, and the file name sets its `_TYPE`.

```python
from plugins.workflows.members import Member
from utils.helpers import set_module_type


@set_module_type(module_type='Members', settings='my_member_settings')
class MyMember(Member):
    default_name = 'My Member'
    default_avatar = ':/resources/icon-blocks.png'
    workflow_insert_mode = 'single'

    @property
    def INPUTS(self):
        return {'CONFIG': {'text': str}}

    async def receive(self):
        content = await self.format_config_value('text')
        yield 'block', content
        self.save_output('block', content)
```

- `receive()` yields `(role, content)` chunks, and `save_output()` keeps the output in the history. The base `run()` calls `receive()`, stops when the workflow is stopped and saves errors to the chat, so don't override `run()`.
- `workflow_insert_mode`: `'single'` adds it straight from the menu, `'list'` picks a saved item first. Without it, or without a category folder, the type isn't in the menu.
- `INPUTS` lists what an incoming connection can target, by its top-level keys like `CONFIG`. It's read from an instance created without arguments, so it can't depend on the workflow.
- `settings` names the Widgets module that edits `self.config` (see `widgets/wait_settings.py`).

#### Templatable Fields
Templates can be used throughout many text fields across the members, such as system messages or text members etc.

- `{{ my_block }}` — Inserts a block's output. Dashes and spaces in block names become underscores.
- `{{ my_block(topic='foo') }}` — Runs a block with parameters. Pass keyword arguments, or bare variable names, which become `topic=topic`.
- `{{ assistant_2 }}` — The latest output of another member in the same workflow, named after the member's name and id, or its `output_placeholder` if it has one.
- `{{ topic }}` — A param of the current workflow, or a global variable saved by a Set Variable member.

Put a heading before a block, like `## {{ my_block }}`, to shift the block's own headings so its first one becomes `##`. A block without headings gets the `##` on its first line.



### Workflow Member (`src/plugins/workflows/members/workflow.py`)

A `Workflow` has a collection of members joined by connections that pass output from one member to the next.
This `Workflow` object is *itself* a member type, and can be nested inside other `Workflow`'s to any depth.
Every chat, block, task etc opens as a root `Workflow`, built from its saved config.
Even a chat with one agent is a `Workflow` with two members, a `User` and an `Agent`.

#### Key Responsibilities:
1.  **Context Management:**
    *   Manages a specific `context_id` in the SQLite database.
    *   Initializes the `MessageHistory` to handle conversation retrieval.
2.  **Member Orchestration:**
    *   Dynamically instantiates child members based on the configuration (`load_members`).
    *   maintains a registry `self.members` mapping IDs to instances.
3.  **Execution:**
    *   Hands its run loop to a `Behavior` module (`DefaultBehavior` by default), keeping the execution logic separate from the member graph.
    *   Runs as a single member when nested, so a parent workflow treats it like any other member.
4.  **Message Persistence:**
    *   Provides `save_message()` so members can write their output to the context's history, keyed by `full_member_id()`.
5.  **Template Resolution:**
    *   Exposes its params and its members' outputs to templated fields, so `{{ topic }}` or `{{ assistant_2 }}` resolve within the current workflow.

#### Configuration & State
The workflow state is persisted in the `contexts` table. A config that isn't a workflow, like a single agent, is wrapped into one when loaded. Its keys:
*   **`members`**: A list of members, each with its `id`, `linked_id`, `loc_x`, `loc_y`, `width`, `height` and `config`.
*   **`inputs`**: Connections between members, each with its `source_member_id`, `target_member_id` and `config` (e.g. `looper`, `max_loops`, `conditional`, `condition`, `branch`, `mappings.data`).
*   **`params`**: The workflow's parameters, which its templated fields can use.
*   **`options.autorun`**: Whether the workflow executes immediately without the user stepping through it.

The `Behavior` that runs it is the Behaviors module named after its members' shared `group_key`, or `DefaultBehavior` if they don't share one.

At runtime, the workflow also tracks:
*   **`leaf_id`**: The latest message in the current branch, which `MessageHistory` traces back from.
*   **`turn_output`**: Each member's output for the current turn, used to decide which members can run next.
*   **`last_output`**: Each member's most recent output, cleared along with `turn_output` when a loop triggers.

### Message System (`src/plugins/workflows/utils/messages.py`)

The application uses a database-backed message history that supports branching conversations.

#### `MessageHistory`
This class abstracts the complexity of SQL recursive queries to present a given branch of the chat history.

*   **Branching:** It uses Recursive Common Table Expressions (CTEs) over the `contexts` table (`parent_id` and `branch_msg_id`) to find the current `leaf_id` and the branch leading to it, and reads that branch's messages from the `contexts_messages` table.
*   **Context Filtering:**
    *   `get_llm_messages(calling_member_id)`: Prepares messages specifically for AI ingestion. It handles:
        *   Role filtering (User, Assistant, System, Tool).
        *   JSON parsing for Tool Calls and Results.
        *   Base64 image encoding for Vision models.
        *   Injecting "Preload" data (system prompts).
*   **Structure Mapping:**
    *   If a connection maps a specific JSON key from a source member (e.g., `{ "topic": "coding" }`), `MessageHistory` extracts that specific value and presents it as a message to the target member.

#### `Message` Object
Represents a discrete unit of communication. It tracks:
*   `role`: (user, assistant, system, tool, etc.)
*   `content`: The text payload.
*   `member_id`: The full id of the member that wrote it.
*   `alt_turn`: A 0/1 flag that flips each turn, grouping messages into turns (execution cycles).

### Execution Engine (`src/plugins/workflows/behaviors/default.py`)

The execution logic is decoupled from the data structure and resides in `DefaultBehavior`. It implements a topological execution flow using `asyncio`.

#### The Execution Loop (`receive`)
The engine runs a continuous loop until a stop condition is met (e.g., user input required, final result produced).

1.  **Dependency Resolution (`get_async_members`):**
    *   Walks the members in order, skipping ones that already ran this turn, and stops at the first whose inputs haven't all produced a `turn_output`.
    *   A member whose condition or branch fails is skipped, and it and the members downstream of it are marked unreachable.
    *   Concurrency: If multiple members are ready at once, they run in parallel, and if one fails the others are cancelled.

2.  **Looping Logic:**
    *   A connection marked `looper` feeds output back to an earlier member.
    *   When a looper's source outputs, `MessageHistory.refresh_messages()` clears the `turn_output` and `last_output` of the members in the loop so they run again in the same turn, up to the connection's `max_loops`.

3.  **Termination:**
    *   The loop ends when no members are runnable, the turn finishes, the workflow is stopped, a member has `break_on_run`, or `autorun` is off (after one step).
    *   `next_expected_is_last_member()` doesn't end the loop. It decides whether a member's chunks are streamed up as the workflow's final output.
    *   A nested workflow then saves its final message under its own id, as its output.

### Visual Editor (`src/plugins/workflows/widgets/workflow_settings.py`)

The Workflow Editor is a node-based graphical interface built on Qt Graphics View Framework.

#### Architecture
*   **`WorkflowSettings` (ConfigWidget):** The main container. It serializes the visual state back into the JSON configuration required by the backend.
*   **`CustomGraphicsView`:** Handles zooming, panning, and interaction events. Supports a "Mini View" (read-only overview) and an editable canvas.

#### Components
1.  **`DraggableMember` (Nodes):**
    *   Represents an Agent, Block, or Tool.
    *   Contains a `MemberProxy` which renders the specific configuration widget for that member (e.g., Model selection, Temperature).
    *   Handles resizing and visual selection states.
2.  **`ConnectionLine` (Edges):**
    *   Draws Bezier curves between nodes.
    *   **Circular Detection:** Changes visual style and logic if a line creates a loop (`looper`).
    *   **Dynamic Pathing:** Automatically adjusts curvature based on the relative positions of nodes (left/right logic).
3.  **`WorkflowButtons` (Toolbar):**
    *   Provides Copy/Paste functionality (via JSON clipboard serialization).
    *   Allows "Exploding" a nested workflow (breaking a sub-workflow into its constituent nodes on the current canvas).
    *   Manages "Group" functionality to collapse multiple nodes into a new sub-workflow.

#### Visual Abstraction
The editor implements a "Compact Mode" logic:
*   If a workflow contains only 1 Member (or User + Agent), it simplifies the view to hide the node graph, presenting it as a single member.
*   As soon as a third member or complex connection is added, it toggles to the full Graph View.