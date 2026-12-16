# Plugins
An AgentPilot plugin is a collection of modules bundled together.

By organizing related modules into a single plugin, all modules related to a feature or integration are kept together, making development and maintenance easier.

The application automatically discovers and loads plugins from the `src/plugins` directory at startup. Each module inside a plugin is registered and made available in the app.

## Plugin Structure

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

## How Plugins Are Discovered

Each module type's controller scans `src/plugins` for its modules:
- In `<plugin>/<type folder>/` (the last part of `load_to_path`, e.g. `pages/`), or else the full `load_to_path` (e.g. `<plugin>/gui/pages/`), which allows the `core`/`gui` grouping. Sub-folders are scanned too, except `core` and `gui`.
- Names starting with `_`, and files named `base`, are skipped.
- A file with several classes only registers the one marked `@set_module_type('<Type>')` (from `utils.helpers`).

## Dependencies

List the plugin's pip dependencies in its `plugin.toml`, then run `python scripts/sync_plugin_deps.py` to regenerate the plugins group in `pyproject.toml`, which is never edited by hand. Conflicting pins across plugins are an error.

```toml
[plugin]
name = "my_plugin"
version = "0.1.0"
description = "What the plugin does"

[dependencies]
some-package = { version = "1.2.3", import = "some_package" }
```

## Defining Module Types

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

## Features

A plugin can keep a `features.yaml` in its folder, in the same format as the one at the project root. The Features tab of an Application project shows them under `Plugins`, and writes edits back to the plugin's own file.