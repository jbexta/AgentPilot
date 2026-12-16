# Pages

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

## Nested Widget Classes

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