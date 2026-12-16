# Modules
The codebase is highly modular and extensible, allowing anyone to extend or override almost any aspect of the app.

The following are different types of modules supported by the app, where they are used, how they interact, and how to create them. Each list shows the core modules first, then the modules of each plugin.


## Core Modules:

### Controllers


Define different types of modules and how they're tested





























































<details>
  <summary>Implementations</summary>


**Core**


- [FieldsController](src/core/controllers/fields.py)


- [ControllersController](src/core/controllers/controllers.py)


- [HighlightersController](src/core/controllers/highlighters.py)


- [DaemonsController](src/core/controllers/daemons.py)


- [ConnectorsController](src/core/controllers/connectors.py)


- [UtilsController](src/core/controllers/utils.py)


- [WidgetsController](src/core/controllers/widgets.py)


- [GuiUtilsController](src/core/controllers/gui_utils.py)


- [PagesController](src/core/controllers/pages.py)


- [ManagersController](src/core/controllers/managers.py)



**Workflows**


- [EnvironmentsController](src/plugins/workflows/controllers/environments.py)


- [MembersController](src/plugins/workflows/controllers/members.py)


- [ProvidersController](src/plugins/workflows/controllers/providers.py)


- [BubblesController](src/plugins/workflows/controllers/bubbles.py)


- [BehaviorsController](src/plugins/workflows/controllers/behaviors.py)



**Studio**


- [TextOperationsController](src/plugins/studio/controllers/text_operations.py)


- [StudiosController](src/plugins/studio/controllers/studios.py)


- [AudioOperationsController](src/plugins/studio/controllers/audio_operations.py)


- [VideoOperationsController](src/plugins/studio/controllers/video_operations.py)


- [ImageToolsController](src/plugins/studio/controllers/image_tools.py)


- [ImageOperationsController](src/plugins/studio/controllers/image_operations.py)


- [ImageEffectsController](src/plugins/studio/controllers/image_effects.py)


- [ThreeDOperationsController](src/plugins/studio/controllers/3d_operations.py)


- [AudioEffectsController](src/plugins/studio/controllers/audio_effects.py)



**Finance**


- [ControllersController](src/plugins/finance/controllers/finance_apis.py)


- [ControllersController](src/plugins/finance/controllers/finance_operations.py)



**Projects**


- [WebStacksController](src/plugins/projects/core/controllers/web_stacks.py)


- [ControllersController](src/plugins/projects/core/controllers/project_types.py)



**Telephony**


- [CarriersController](src/plugins/telephony/controllers/carriers.py)


</details>
<details>
  <summary>Create a Controller</summary>
To create a Controller module, add a new file under `src/core/controllers/`, or under `src/plugins/<your_plugin>/controllers/` to ship it in a plugin, with the name of your module, for example `my_controller.py`.


This file must contain a class definition that inherits from `ModulesController`.

Note: If more than one class is declared in the file, then you must mark your controller class with the decorator `@set_module_type('Controllers')`.

</details>

### Connectors


Handle connections to external sources such as databases











<details>
  <summary>Implementations</summary>


**Core**


- [SqliteConnector](src/core/connectors/sqlite.py)



**Mysql**


- [MysqlConnector](src/plugins/mysql/connectors/mysql.py)



**Postgresql**


- [PostgresConnector](src/plugins/postgresql/connectors/postgres.py)



**Finance**


- [PriceFile](src/plugins/finance/connectors/h5.py)


</details>
<details>
  <summary>Create a Connector</summary>
To create a Connector module, add a new file under `src/core/connectors/`, or under `src/plugins/<your_plugin>/connectors/` to ship it in a plugin, with the name of your module, for example `my_connector.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your connector class with the decorator `@set_module_type('Connectors')`.

</details>

### Daemons


Background processes that run continuously















<details>
  <summary>Implementations</summary>


**Ebay**


- [EbayDaemon](src/plugins/ebay/daemons/ebay.py)



**Companies_house**


- [CompaniesHouseDaemon](src/plugins/companies_house/daemons/companies_house.py)



**Telephony**


- [TelephonyWebhookDaemon](src/plugins/telephony/daemons/telephony_webhook.py)



**Tasks**


- [TasksDaemon](src/plugins/tasks/daemons/tasks.py)



**Workflows**


- [UsagePacerDaemon](src/plugins/workflows/daemons/usage_pacer.py)


</details>
<details>
  <summary>Create a Daemon</summary>
To create a Daemon module, add a new file under `src/core/daemons/`, or under `src/plugins/<your_plugin>/daemons/` to ship it in a plugin, with the name of your module, for example `my_daemon.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your daemon class with the decorator `@set_module_type('Daemons')`.

</details>

### Managers


Initialized on startup, often a collection and have CRUD abilities with persistance to a database table





























































<details>
  <summary>Implementations</summary>


**Core**


- [SecretManager](src/core/managers/secrets.py)


- [ConfigManager](src/core/managers/config.py)


- [DaemonManager](src/core/managers/daemons.py)


- [ModuleManager](src/core/managers/modules.py)



**Workflows**


- [EnvironmentManager](src/plugins/workflows/managers/environments.py)


- [ToolManager](src/plugins/workflows/managers/tools.py)


- [ModelsManager](src/plugins/workflows/managers/models.py)


- [VariableManager](src/plugins/workflows/managers/variables.py)


- [MediaGenManager](src/plugins/workflows/managers/gens.py)


- [WorkflowRunManager](src/plugins/workflows/managers/runs.py)


- [APIManager](src/plugins/workflows/managers/apis.py)


- [McpServerManager](src/plugins/workflows/managers/mcp_server.py)


- [LiveManager](src/plugins/workflows/managers/live.py)


- [VoiceManager](src/plugins/workflows/managers/voices.py)


- [VenvManager](src/plugins/workflows/managers/venvs.py)


- [SkillsManager](src/plugins/workflows/managers/skills.py)


- [ProviderManager](src/plugins/workflows/managers/providers.py)


- [BlockManager](src/plugins/workflows/managers/blocks.py)


- [AgentManager](src/plugins/workflows/managers/agents.py)


- [ContactManager](src/plugins/workflows/managers/contacts.py)



**Open_food**


- [OpenFoodManager](src/plugins/open_food/managers/open_food.py)



**Companies_house**


- [CompaniesHouseManager](src/plugins/companies_house/managers/companies_house.py)



**Job_search**


- [JobSearchManager](src/plugins/job_search/managers/job_search.py)



**Tasks**


- [TaskManager](src/plugins/tasks/managers/tasks.py)



**Projects**


- [ProjectManager](src/plugins/projects/core/managers/projects.py)



**Telephony**


- [TelephonyManager](src/plugins/telephony/managers/telephony.py)



**Voice_training**


- [VoiceTrainingManager](src/plugins/voice_training/managers/voice_training.py)



**A2ui**


- [A2uiManager](src/plugins/a2ui/managers/a2ui.py)



**Ebay**


- [EbayManager](src/plugins/ebay/managers/ebay.py)


</details>
<details>
  <summary>Create a Manager</summary>
To create a Manager module, add a new file under `src/core/managers/`, or under `src/plugins/<your_plugin>/managers/` to ship it in a plugin, with the name of your module, for example `my_manager.py`.


This file must contain a class definition that inherits from `BaseManager`.

Note: If more than one class is declared in the file, then you must mark your manager class with the decorator `@set_module_type('Managers')`.

</details>

### Utils


Reusable methods, classes and helpers that don't depend on the GUI



























































<details>
  <summary>Implementations</summary>


**Projects**


- [deploy](src/plugins/projects/utils/deploy.py)


- [deploy_transport](src/plugins/projects/utils/deploy_transport.py)


- [services](src/plugins/projects/utils/services.py)


- [tls_proxy](src/plugins/projects/utils/tls_proxy.py)


- [worktrees](src/plugins/projects/utils/worktrees.py)


- [new_project_dialog](src/plugins/projects/utils/new_project_dialog.py)


- [complexity](src/plugins/projects/utils/complexity.py)


- [vcs](src/plugins/projects/utils/vcs.py)


- [sync](src/plugins/projects/utils/sync.py)


- [github](src/plugins/projects/utils/github.py)


- [new_project_type_dialog](src/plugins/projects/utils/new_project_type_dialog.py)



**Workflows**


- [live](src/plugins/workflows/utils/live.py)


- [workflows](src/plugins/workflows/utils/workflows.py)


- [media_export](src/plugins/workflows/utils/media_export.py)


- [messages](src/plugins/workflows/utils/messages.py)


- [git](src/plugins/workflows/utils/git.py)


- [jsonrpc](src/plugins/workflows/utils/jsonrpc.py)



**Finance**


- [shares](src/plugins/finance/utils/shares.py)


- [assets](src/plugins/finance/utils/assets.py)



**Grok**


- [usage](src/plugins/grok/utils/usage.py)



**Computer_use**


- [desktop](src/plugins/computer_use/utils/desktop.py)


- [browser](src/plugins/computer_use/utils/browser.py)



**A2ui**


- [renderer](src/plugins/a2ui/utils/renderer.py)


- [surface](src/plugins/a2ui/utils/surface.py)


- [validation](src/plugins/a2ui/utils/validation.py)



**Claude_code**


- [projects](src/plugins/claude_code/utils/projects.py)


- [api_requests](src/plugins/claude_code/utils/api_requests.py)



**Studio**


- [image_ops](src/plugins/studio/utils/image_ops.py)


</details>
<details>
  <summary>Create a Util</summary>
To create a Util module, add a new file under `src/core/utils/`, or under `src/plugins/<your_plugin>/utils/` to ship it in a plugin, with the name of your module, for example `my_util.py`.


</details>


## GUI Modules:

### Fields


QWidget modules that represent a single data field, such as a text field, a number field, a checkbox, etc

























































<details>
  <summary>Implementations</summary>


**Core**


- [Boolean](src/gui/fields/boolean.py)


- [ModelComboBox](src/gui/fields/model.py)


- [VenvComboBox](src/gui/fields/venv.py)


- [MultiSelect](src/gui/fields/multi_select.py)


- [ColorPickerWidget](src/gui/fields/color_picker.py)


- [Float](src/gui/fields/float.py)


- [Integer](src/gui/fields/integer.py)


- [PopupList](src/gui/fields/popup_list.py)


- [ConditionPopupButton](src/gui/fields/condition_popup_button.py)


- [FilePicker](src/gui/fields/file_picker.py)


- [PresetMenu](src/gui/fields/preset_menu.py)


- [MemberTypeMenu](src/gui/fields/member_type_menu.py)


- [InputTargetComboBox](src/gui/fields/input_target.py)


- [Text](src/gui/fields/text.py)


- [MemberPopupButton](src/gui/fields/popup_button.py)


- [MediaUpload](src/gui/fields/media_upload.py)


- [Secret](src/gui/fields/secret.py)


- [ProjectTypeMenu](src/gui/fields/project_type_menu.py)


- [EntityField](src/gui/fields/entity.py)


- [ModuleComboBox](src/gui/fields/module.py)


- [InputSourceComboBox](src/gui/fields/input_source.py)


- [Button](src/gui/fields/button.py)


- [List](src/gui/fields/list.py)


- [BaseCombo](src/gui/fields/combo.py)


- [Image](src/gui/fields/image.py)


- [FontComboBox](src/gui/fields/font.py)


- [ButtonToggle](src/gui/fields/button_toggle.py)


</details>
<details>
  <summary>Create a Field</summary>
To create a Field module, add a new file under `src/gui/fields/`, or under `src/plugins/<your_plugin>/fields/` to ship it in a plugin, with the name of your module, for example `my_field.py`.


This file must contain a class definition that inherits from `QWidget`.

Note: If more than one class is declared in the file, then you must mark your field class with the decorator `@set_module_type('Fields')`.

</details>

### Gui_utils


Reusable GUI classes: helpers, buttons, menus, dialogs, delegates, layouts etc

























































<details>
  <summary>Implementations</summary>


**Core**


- [layouts](src/gui/gui_utils/layouts.py)


- [tree_buttons](src/gui/gui_utils/tree_buttons.py)


- [form_dialog](src/gui/gui_utils/form_dialog.py)


- [delegates](src/gui/gui_utils/delegates.py)


- [base_tree_widget](src/gui/gui_utils/base_tree_widget.py)


- [notifications](src/gui/gui_utils/notifications.py)


- [breadcrumb_widget](src/gui/gui_utils/breadcrumb_widget.py)


- [media_icon_list_widget](src/gui/gui_utils/media_icon_list_widget.py)


- [custom_menu](src/gui/gui_utils/custom_menu.py)


- [frameless_resize_mixin](src/gui/gui_utils/frameless_resize_mixin.py)


- [style](src/gui/gui_utils/style.py)


- [tree_dialog](src/gui/gui_utils/tree_dialog.py)


- [text_editor_window](src/gui/gui_utils/text_editor_window.py)


- [toggle_icon_button](src/gui/gui_utils/toggle_icon_button.py)


- [help_icon](src/gui/gui_utils/help_icon.py)


- [helpers](src/gui/gui_utils/helpers.py)


- [library_dialog](src/gui/gui_utils/library_dialog.py)


- [new_item_dialog](src/gui/gui_utils/new_item_dialog.py)


- [icon_button](src/gui/gui_utils/icon_button.py)


- [filter_widget](src/gui/gui_utils/filter_widget.py)



**Studio**


- [image_dialogs](src/plugins/studio/gui_utils/image_dialogs.py)


- [image_document](src/plugins/studio/gui_utils/image_document.py)



**Projects**


- [git_identity](src/plugins/projects/gui/gui_utils/git_identity.py)


- [deploy_target](src/plugins/projects/gui/gui_utils/deploy_target.py)


- [github_publish](src/plugins/projects/gui/gui_utils/github_publish.py)


- [github_sign_in](src/plugins/projects/gui/gui_utils/github_sign_in.py)


- [add_remote](src/plugins/projects/gui/gui_utils/add_remote.py)


</details>
<details>
  <summary>Create a Gui_util</summary>
To create a Gui_util module, add a new file under `src/gui/gui_utils/`, or under `src/plugins/<your_plugin>/gui_utils/` to ship it in a plugin, with the name of your module, for example `my_gui_util.py`.


</details>

### Highlighters


Define the syntax highlighting of text areas for different files and languages













































































<details>
  <summary>Implementations</summary>


**Core**


- [MarkdownHighlighter](src/gui/highlighters/markdown.py)


- [LatexHighlighter](src/gui/highlighters/latex.py)


- [PythonHighlighter](src/gui/highlighters/python.py)


- [CssHighlighter](src/gui/highlighters/css.py)


- [ZigHighlighter](src/gui/highlighters/zig.py)


- [GraphqlHighlighter](src/gui/highlighters/graphql.py)


- [ShellHighlighter](src/gui/highlighters/shell.py)


- [ProtobufHighlighter](src/gui/highlighters/protobuf.py)


- [RustHighlighter](src/gui/highlighters/rust.py)


- [XMLHighlighter](src/gui/highlighters/xml.py)


- [TomlHighlighter](src/gui/highlighters/toml.py)


- [SwiftHighlighter](src/gui/highlighters/swift.py)


- [SqlHighlighter](src/gui/highlighters/sql.py)


- [CHighlighter](src/gui/highlighters/c.py)


- [JsonHighlighter](src/gui/highlighters/json.py)


- [LogHighlighter](src/gui/highlighters/log.py)


- [CppHighlighter](src/gui/highlighters/cpp.py)


- [YamlHighlighter](src/gui/highlighters/yaml.py)


- [JavaHighlighter](src/gui/highlighters/java.py)


- [CsharpHighlighter](src/gui/highlighters/csharp.py)


- [MakefileHighlighter](src/gui/highlighters/makefile.py)


- [PowershellHighlighter](src/gui/highlighters/powershell.py)


- [RubyHighlighter](src/gui/highlighters/ruby.py)


- [DartHighlighter](src/gui/highlighters/dart.py)


- [HaskellHighlighter](src/gui/highlighters/haskell.py)


- [BatchHighlighter](src/gui/highlighters/batch.py)


- [CelHighlighter](src/gui/highlighters/cel.py)


- [IniHighlighter](src/gui/highlighters/ini.py)


- [HTMLHighlighter](src/gui/highlighters/html.py)


- [CsvHighlighter](src/gui/highlighters/csv.py)


- [KotlinHighlighter](src/gui/highlighters/kotlin.py)


- [GoHighlighter](src/gui/highlighters/go.py)


- [PhpHighlighter](src/gui/highlighters/php.py)


- [LuaHighlighter](src/gui/highlighters/lua.py)


- [JavascriptHighlighter](src/gui/highlighters/javascript.py)


- [RHighlighter](src/gui/highlighters/r.py)



**Projects**


- [DiffHighlighter](src/plugins/projects/gui/highlighters/diff.py)


</details>
<details>
  <summary>Create a Highlighter</summary>
To create a Highlighter module, add a new file under `src/gui/highlighters/`, or under `src/plugins/<your_plugin>/highlighters/` to ship it in a plugin, with the name of your module, for example `my_highlighter.py`.


This file must contain a class definition that inherits from `QSyntaxHighlighter`.

Note: If more than one class is declared in the file, then you must mark your highlighter class with the decorator `@set_module_type('Highlighters')`.

</details>

### Pages


QWidget modules that are composed of configured Widget definitions















































































<details>
  <summary>Implementations</summary>


**Core**


- [Page_Module_Settings](src/gui/pages/modules.py)


- [Page_Secrets_Settings](src/gui/pages/secrets.py)


- [Page_System_Settings](src/gui/pages/system.py)


- [Page_Icons](src/gui/pages/icons.py)


- [Page_Settings](src/gui/pages/settings.py)


- [Page_Display_Settings](src/gui/pages/display.py)


- [Page_Daemons_Settings](src/gui/pages/daemons.py)


- Page_Post_its_Settings _(database only)_



**Workflows**


- [Page_Environments_Settings](src/plugins/workflows/pages/environments.py)


- [Page_Block_Settings](src/plugins/workflows/pages/blocks.py)


- [Page_Models_Settings](src/plugins/workflows/pages/models.py)


- [Page_Contacts](src/plugins/workflows/pages/contacts.py)


- [Page_Chat](src/plugins/workflows/pages/chat.py)


- [Page_Contexts](src/plugins/workflows/pages/contexts.py)


- [Page_Entities](src/plugins/workflows/pages/agents.py)


- [Page_Voice_Settings](src/plugins/workflows/pages/voices.py)


- [Page_Tool_Settings](src/plugins/workflows/pages/tools.py)


- [Page_Usage](src/plugins/workflows/pages/usage.py)


- [Page_Skill_Settings](src/plugins/workflows/pages/skills.py)



**Telephony**


- [Page_Telephony_Settings](src/plugins/telephony/pages/telephony.py)



**Embroidery**


- [Page_Embroidery](src/plugins/embroidery/pages/embroidery.py)



**Tasks**


- [Page_Tasks_Settings](src/plugins/tasks/pages/tasks.py)



**Companies_house**


- [Page_CompaniesHouse_Settings](src/plugins/companies_house/pages/companies_house.py)


- [Page_CompanySearch](src/plugins/companies_house/pages/company_search.py)



**Voice_training**


- [Page_Voice_Training_Settings](src/plugins/voice_training/pages/voice_training_settings.py)


- [Page_Voice_Training](src/plugins/voice_training/pages/voice_models.py)



**Open_food**


- [Page_ProductSearch](src/plugins/open_food/pages/product_search.py)


- [Page_OpenFood_Settings](src/plugins/open_food/pages/open_food.py)



**Studio**


- [Page_Videos](src/plugins/studio/pages/videos.py)



**Job_search**


- [Page_Jobs](src/plugins/job_search/pages/jobs.py)



**Projects**


- [Page_Projects](src/plugins/projects/gui/pages/projects.py)



**Slopify**


- [Page_Slopify](src/plugins/slopify/pages/slopify.py)



**Ebay**


- [Page_Ebay_Settings](src/plugins/ebay/pages/ebay_settings.py)


- [Page_Ebay](src/plugins/ebay/pages/ebay.py)



**Finance**


- [Page_Finance](src/plugins/finance/pages/finance.py)



**Files**


- [Page_Files](src/plugins/files/pages/files.py)



**Codex**


- [Page_Codex_Settings](src/plugins/codex/pages/codex.py)



**Claude_code**


- [Page_Claude_Settings](src/plugins/claude_code/pages/claude.py)


</details>
<details>
  <summary>Create a Page</summary>
To create a Page module, add a new file under `src/gui/pages/`, or under `src/plugins/<your_plugin>/pages/` to ship it in a plugin, with the name of your module, for example `my_page.py`.


This file must contain a class definition that inherits from `QWidget`.

Note: If more than one class is declared in the file, then you must mark your page class with the decorator `@set_module_type('Pages')`.

</details>

### Widgets


QWidget modules that can be used as a component of a page or used as a workflow member settings widget





























































































































<details>
  <summary>Implementations</summary>


**Core**


- [ConfigTabs](src/gui/widgets/config_tabs.py)


- [ConfigTree](src/gui/widgets/config_tree.py)


- [ConfigJsonDBTree](src/gui/widgets/config_json_db_tree.py)


- [ConfigJoined](src/gui/widgets/config_joined.py)


- [ConfigDBTree](src/gui/widgets/config_db_tree.py)


- [ConfigJsonTree](src/gui/widgets/config_json_tree.py)


- [ConfigPages](src/gui/widgets/config_pages.py)


- [ConfigSideTabs](src/gui/widgets/config_side_tabs.py)


- [ConfigFields](src/gui/widgets/config_fields.py)


- [ConfigCollection](src/gui/widgets/config_collection.py)


- [FilterBuilder](src/gui/widgets/filter_builder.py)


- [ConfigWidget](src/gui/widgets/config_widget.py)


- [ConfigTable](src/gui/widgets/config_table.py)


- [ConfigExtTree](src/gui/widgets/config_ext_tree.py)



**Computer_use**


- [ComputerUseOverlay](src/plugins/computer_use/widgets/overlay.py)


- [ComputerUseSettings](src/plugins/computer_use/widgets/computer_use_settings.py)



**Workflows**


- [QuerySettings](src/plugins/workflows/widgets/query_settings.py)


- [MemoryFiles](src/plugins/workflows/widgets/memory_files.py)


- [GitCheckpointSettings](src/plugins/workflows/widgets/git_checkpoint_settings.py)


- [NotifSettings](src/plugins/workflows/widgets/notif_settings.py)


- [AudioSettings](src/plugins/workflows/widgets/audio_settings.py)


- [MediaSettings](src/plugins/workflows/widgets/media_settings.py)


- [ChattableWorkflowWidget](src/plugins/workflows/widgets/chat_widget.py)


- [VideoSettings](src/plugins/workflows/widgets/video_settings.py)


- [UserSettings](src/plugins/workflows/widgets/user_settings.py)


- [AgentTools](src/plugins/workflows/widgets/agent_tools.py)


- [LiveAgentSettings](src/plugins/workflows/widgets/live_agent_settings.py)


- [TextSettings](src/plugins/workflows/widgets/text_settings.py)


- [DecisionSettings](src/plugins/workflows/widgets/decision_settings.py)


- [GenerateWidget](src/plugins/workflows/widgets/generate_widget.py)


- [AgentSettings](src/plugins/workflows/widgets/agent_settings.py)


- [CodeSettings](src/plugins/workflows/widgets/code_settings.py)


- [MultiPreview](src/plugins/workflows/widgets/multi_preview.py)


- [AgentContext](src/plugins/workflows/widgets/agent_context.py)


- [AgentKindTree](src/plugins/workflows/widgets/agent_kind_tree.py)


- [ProbabilitySettings](src/plugins/workflows/widgets/probability_settings.py)


- [GitDiffSettings](src/plugins/workflows/widgets/git_diff_settings.py)


- [TextGeneratePopup](src/plugins/workflows/widgets/text_generate_popup.py)


- [AcpAgentSettings](src/plugins/workflows/widgets/acp_agent_settings.py)


- [PromptSettings](src/plugins/workflows/widgets/prompt_settings.py)


- [ContactSettings](src/plugins/workflows/widgets/contact_settings.py)


- [WaitSettings](src/plugins/workflows/widgets/wait_settings.py)


- [InputSettings](src/plugins/workflows/widgets/input_settings.py)


- [SetVariableSettings](src/plugins/workflows/widgets/set_variable_settings.py)


- [ImageSettings](src/plugins/workflows/widgets/image_settings.py)


- [MessageCollection](src/plugins/workflows/widgets/message_collection.py)


- [ConditionSettings](src/plugins/workflows/widgets/condition_settings.py)


- [WorkflowSettings](src/plugins/workflows/widgets/workflow_settings.py)


- [RunWorkflowPopup](src/plugins/workflows/widgets/workflow_popup.py)



**Projects**


- [FileTreeVcs](src/plugins/projects/gui/widgets/file_tree_vcs.py)


- [FileTreeDeploy](src/plugins/projects/gui/widgets/file_tree_deploy.py)


- [GitHubAccount](src/plugins/projects/gui/widgets/github_account.py)


- [DeployPanel](src/plugins/projects/gui/widgets/deploy_panel.py)


- [VcsPanel](src/plugins/projects/gui/widgets/vcs_panel.py)



**Grok**


- [GrokSettings](src/plugins/grok/widgets/grok_settings.py)



**Codex**


- [CodexSettings](src/plugins/codex/widgets/codex_settings.py)



**Finance**


- [FundMapWidget](src/plugins/finance/widgets/fund_map.py)



**Claude_code**


- [CC_User_Settings](src/plugins/claude_code/widgets/cc_user_settings.py)


- [ClaudeCodeSettings](src/plugins/claude_code/widgets/claude_code_settings.py)



**Files**


- [FileTree](src/plugins/files/widgets/file_tree.py)


</details>
<details>
  <summary>Create a Widget</summary>
To create a Widget module, add a new file under `src/gui/widgets/`, or under `src/plugins/<your_plugin>/widgets/` to ship it in a plugin, with the name of your module, for example `my_widget.py`.


This file must contain a class definition that inherits from `QWidget`.

Note: If more than one class is declared in the file, then you must mark your widget class with the decorator `@set_module_type('Widgets')`.

</details>


## Plugin Modules:

### 3d_operations

_Defined by the Studio plugin._


AI-powered 3D operations (generate, remix, etc.)



<details>
  <summary>Implementations</summary>

</details>
<details>
  <summary>Create a 3d_operation</summary>
To create a 3d_operation module, add a new file under `src/plugins/studio/operations/3d/`, or under `src/plugins/<your_plugin>/3d/` to ship it in a plugin, with the name of your module, for example `my_3d_operation.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your 3d_operation class with the decorator `@set_module_type('3d_operations')`.

</details>

### Audio_effects

_Defined by the Studio plugin._


Audio effects modules define sound transformations and filters for audio





<details>
  <summary>Implementations</summary>


**Studio**


- [Pitch](src/plugins/studio/effects/audio/pitch.py)


</details>
<details>
  <summary>Create a Audio_effect</summary>
To create a Audio_effect module, add a new file under `src/plugins/studio/effects/audio/`, or under `src/plugins/<your_plugin>/audio/` to ship it in a plugin, with the name of your module, for example `my_audio_effect.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your audio_effect class with the decorator `@set_module_type('Audio_effects')`.

</details>

### Audio_operations

_Defined by the Studio plugin._


AI-powered audio operations (remix, extend, transcribe, etc.)





<details>
  <summary>Implementations</summary>


**Studio**


- [Transcribe](src/plugins/studio/operations/audio/transcribe.py)


</details>
<details>
  <summary>Create a Audio_operation</summary>
To create a Audio_operation module, add a new file under `src/plugins/studio/operations/audio/`, or under `src/plugins/<your_plugin>/audio/` to ship it in a plugin, with the name of your module, for example `my_audio_operation.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your audio_operation class with the decorator `@set_module_type('Audio_operations')`.

</details>

### Behaviors

_Defined by the Workflows plugin._


Behavior modules define how a workflow is executed, there is only one built-in behavior. Behaviors can be adapted to support different types of workflows.





<details>
  <summary>Implementations</summary>


**Workflows**


- [DefaultBehavior](src/plugins/workflows/behaviors/default.py)


</details>
<details>
  <summary>Create a Behavior</summary>
To create a Behavior module, add a new file under `src/plugins/workflows/behaviors/`, or under `src/plugins/<your_plugin>/behaviors/` to ship it in a plugin, with the name of your module, for example `my_behavior.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your behavior class with the decorator `@set_module_type('Behaviors')`.

</details>

### Bubbles

_Defined by the Workflows plugin._


Bubble modules define the appearance and behavior of message bubbles









































<details>
  <summary>Implementations</summary>


**Workflows**


- [AgentToolBubble](src/plugins/workflows/bubbles/agent_tool.py)


- [CodeBubble](src/plugins/workflows/bubbles/code.py)


- [ResultBubble](src/plugins/workflows/bubbles/result.py)


- [SystemBubble](src/plugins/workflows/bubbles/system.py)


- [UserBubble](src/plugins/workflows/bubbles/user.py)


- [QuestionBubble](src/plugins/workflows/bubbles/question.py)


- [ImageBubble](src/plugins/workflows/bubbles/image.py)


- [ThinkingBubble](src/plugins/workflows/bubbles/thinking.py)


- [InstructionBubble](src/plugins/workflows/bubbles/instruction.py)


- [ToolBubble](src/plugins/workflows/bubbles/tool.py)


- [AssistantBubble](src/plugins/workflows/bubbles/assistant.py)


- [VideoBubble](src/plugins/workflows/bubbles/video.py)


- [HiddenBubble](src/plugins/workflows/bubbles/hidden.py)


- [AgentToolResultBubble](src/plugins/workflows/bubbles/agent_tool_result.py)


- [ErrorBubble](src/plugins/workflows/bubbles/error.py)


- [OutputBubble](src/plugins/workflows/bubbles/output.py)


- [AudioBubble](src/plugins/workflows/bubbles/audio.py)



**A2ui**


- [A2uiBubble](src/plugins/a2ui/bubbles/a2ui.py)


- [A2uiActionBubble](src/plugins/a2ui/bubbles/a2ui_action.py)


</details>
<details>
  <summary>Create a Bubble</summary>
To create a Bubble module, add a new file under `src/plugins/workflows/bubbles/`, or under `src/plugins/<your_plugin>/bubbles/` to ship it in a plugin, with the name of your module, for example `my_bubble.py`.


This file must contain a class definition that inherits from `MessageBubble`.

Note: If more than one class is declared in the file, then you must mark your bubble class with the decorator `@set_module_type('Bubbles')`.

</details>

### Carriers

_Defined by the Telephony plugin._


Carrier modules place and receive phone calls and bridge them to the OpenAI SIP endpoint for live agents







<details>
  <summary>Implementations</summary>


**Telephony**


- [Twilio](src/plugins/telephony/carriers/twilio.py)


- [Telnyx](src/plugins/telephony/carriers/telnyx.py)


</details>
<details>
  <summary>Create a Carrier</summary>
To create a Carrier module, add a new file under `src/plugins/telephony/carriers/`, or under `src/plugins/<your_plugin>/carriers/` to ship it in a plugin, with the name of your module, for example `my_carrier.py`.


This file must contain a class definition that inherits from `Carrier`.

Note: If more than one class is declared in the file, then you must mark your carrier class with the decorator `@set_module_type('Carriers')`.

</details>

### Environments

_Defined by the Workflows plugin._


Environment modules define a code execution environment







<details>
  <summary>Implementations</summary>


**Workflows**


- [Docker](src/plugins/workflows/environments/docker.py)


- [SafeIntegratedEnvironment](src/plugins/workflows/environments/safe_integrated.py)


</details>
<details>
  <summary>Create a Environment</summary>
To create a Environment module, add a new file under `src/plugins/workflows/environments/`, or under `src/plugins/<your_plugin>/environments/` to ship it in a plugin, with the name of your module, for example `my_environment.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your environment class with the decorator `@set_module_type('Environments')`.

</details>

### Finance_apis

_Defined by the Finance plugin._


Modules for syncing finance data from various APIs









<details>
  <summary>Implementations</summary>


**Finance**


- [RevolutXAPI](src/plugins/finance/apis/revolut_x_api.py)


- [TwelveDataAPI](src/plugins/finance/apis/twelvedata_api.py)


- [CoingeckoAPI](src/plugins/finance/apis/coingecko_api.py)


</details>
<details>
  <summary>Create a Finance_api</summary>
To create a Finance_api module, add a new file under `src/plugins/finance/apis/`, or under `src/plugins/<your_plugin>/apis/` to ship it in a plugin, with the name of your module, for example `my_finance_api.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your finance_api class with the decorator `@set_module_type('Finance_apis')`.

</details>

### Finance_operations

_Defined by the Finance plugin._


Operations for finance data









<details>
  <summary>Implementations</summary>


**Finance**


- [EMA](src/plugins/finance/operations/ema.py)


- [SMA](src/plugins/finance/operations/sma.py)



**Studio**


- [Transcribe](src/plugins/studio/operations/audio/transcribe.py)


</details>
<details>
  <summary>Create a Finance_operation</summary>
To create a Finance_operation module, add a new file under `src/plugins/finance/operations/`, or under `src/plugins/<your_plugin>/operations/` to ship it in a plugin, with the name of your module, for example `my_finance_operation.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your finance_operation class with the decorator `@set_module_type('Finance_operations')`.

</details>

### Image_effects

_Defined by the Studio plugin._


Image effects modules define visual transformations and filters for images and videos





<details>
  <summary>Implementations</summary>


**Studio**


- [Greyscale](src/plugins/studio/effects/image/greyscale.py)


</details>
<details>
  <summary>Create a Image_effect</summary>
To create a Image_effect module, add a new file under `src/plugins/studio/effects/image/`, or under `src/plugins/<your_plugin>/image/` to ship it in a plugin, with the name of your module, for example `my_image_effect.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your image_effect class with the decorator `@set_module_type('Image_effects')`.

</details>

### Image_operations

_Defined by the Studio plugin._


AI-powered image operations (remix, outpaint, etc.)



<details>
  <summary>Implementations</summary>

</details>
<details>
  <summary>Create a Image_operation</summary>
To create a Image_operation module, add a new file under `src/plugins/studio/operations/image/`, or under `src/plugins/<your_plugin>/image/` to ship it in a plugin, with the name of your module, for example `my_image_operation.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your image_operation class with the decorator `@set_module_type('Image_operations')`.

</details>

### Image_tools

_Defined by the Studio plugin._


Image tool modules define the canvas tools (brush, eraser, etc.) used by the image studio.



















































<details>
  <summary>Implementations</summary>


**Studio**


- [Move](src/plugins/studio/tools/image/move.py)


- [Eraser](src/plugins/studio/tools/image/eraser.py)


- [Burn](src/plugins/studio/tools/image/burn.py)


- [Crop](src/plugins/studio/tools/image/crop.py)


- [RectMarquee](src/plugins/studio/tools/image/rect_marquee.py)


- [Ellipse](src/plugins/studio/tools/image/ellipse.py)


- [Sharpen](src/plugins/studio/tools/image/sharpen.py)


- [Hand](src/plugins/studio/tools/image/hand.py)


- [Dodge](src/plugins/studio/tools/image/dodge.py)


- [Brush](src/plugins/studio/tools/image/brush.py)


- [Fill](src/plugins/studio/tools/image/fill.py)


- [MagicWand](src/plugins/studio/tools/image/magic_wand.py)


- [Zoom](src/plugins/studio/tools/image/zoom.py)


- [Lasso](src/plugins/studio/tools/image/lasso.py)


- [Rectangle](src/plugins/studio/tools/image/rectangle.py)


- [Text](src/plugins/studio/tools/image/text.py)


- [EllipseMarquee](src/plugins/studio/tools/image/ellipse_marquee.py)


- [Line](src/plugins/studio/tools/image/line.py)


- [PolygonalLasso](src/plugins/studio/tools/image/polygonal_lasso.py)


- [CloneStamp](src/plugins/studio/tools/image/clone_stamp.py)


- [Transform](src/plugins/studio/tools/image/transform.py)


- [Blur](src/plugins/studio/tools/image/blur.py)


- [Gradient](src/plugins/studio/tools/image/gradient.py)


- [Eyedropper](src/plugins/studio/tools/image/eyedropper.py)


</details>
<details>
  <summary>Create a Image_tool</summary>
To create a Image_tool module, add a new file under `src/plugins/studio/tools/image/`, or under `src/plugins/<your_plugin>/image/` to ship it in a plugin, with the name of your module, for example `my_image_tool.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your image_tool class with the decorator `@set_module_type('Image_tools')`.

</details>

### Members

_Defined by the Workflows plugin._


Member modules define the different types of members available in a Workflow























































<details>
  <summary>Implementations</summary>


**Workflows**


- [Code](src/plugins/workflows/members/blocks/code.py)


- [Decision](src/plugins/workflows/members/flow/decision.py)


- [Probability](src/plugins/workflows/members/flow/probability.py)


- [Condition](src/plugins/workflows/members/flow/condition.py)


- [Video](src/plugins/workflows/members/media/video.py)


- [Audio](src/plugins/workflows/members/media/audio.py)


- [User](src/plugins/workflows/members/conversation/user.py)


- [Iterate](src/plugins/workflows/members/flow/iterate.py)


- [Query](src/plugins/workflows/members/system/query.py)


- [GitCheckpoint](src/plugins/workflows/members/git/git_checkpoint.py)


- [SetVariable](src/plugins/workflows/members/system/state.py)


- [Node](src/plugins/workflows/members/flow/node.py)


- [Prompt](src/plugins/workflows/members/blocks/prompt.py)


- [Agent](src/plugins/workflows/members/conversation/agent.py)


- [Workflow](src/plugins/workflows/members/workflow.py)


- [Wait](src/plugins/workflows/members/system/wait.py)


- [LiveAgent](src/plugins/workflows/members/conversation/live_agent.py)


- [Contact](src/plugins/workflows/members/conversation/contact.py)


- [Text](src/plugins/workflows/members/blocks/text.py)


- [Image](src/plugins/workflows/members/media/image.py)


- [GitDiff](src/plugins/workflows/members/git/git_diff.py)


- [Notif](src/plugins/workflows/members/system/notif.py)



**Grok**


- [Grok](src/plugins/grok/members/conversation/grok.py)



**Muse_code**


- [MuseCode](src/plugins/muse_code/members/conversation/muse_code.py)



**Codex**


- [Codex](src/plugins/codex/members/conversation/codex.py)



**Claude_code**


- [ClaudeCode](src/plugins/claude_code/members/conversation/claude_code.py)


</details>
<details>
  <summary>Create a Member</summary>
To create a Member module, add a new file under `src/plugins/workflows/members/`, or under `src/plugins/<your_plugin>/members/` to ship it in a plugin, with the name of your module, for example `my_member.py`.


This file must contain a class definition that inherits from `Member`.

Note: If more than one class is declared in the file, then you must mark your member class with the decorator `@set_module_type('Members')`.

</details>

### Project_types

_Defined by the Projects plugin._


Modules for project types















<details>
  <summary>Implementations</summary>


**Projects**


- [PluginProject](src/plugins/projects/gui/project_types/plugin.py)


- [WebsiteProject](src/plugins/projects/gui/project_types/website.py)


- [GeneralProject](src/plugins/projects/gui/project_types/general.py)


- [AndroidProject](src/plugins/projects/gui/project_types/android.py)


- [ApplicationProject](src/plugins/projects/gui/project_types/application.py)


- [PythonProject](src/plugins/projects/gui/project_types/python.py)


</details>
<details>
  <summary>Create a Project_type</summary>
To create a Project_type module, add a new file under `src/plugins/projects/gui/project_types/`, or under `src/plugins/<your_plugin>/project_types/` to ship it in a plugin, with the name of your module, for example `my_project_type.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your project_type class with the decorator `@set_module_type('Project_types')`.

</details>

### Providers

_Defined by the Workflows plugin._


Provider modules serve AI models from a dedicated service



















<details>
  <summary>Implementations</summary>


**Workflows**


- [LitellmProvider](src/plugins/workflows/providers/litellm.py)


- [SeedanceProvider](src/plugins/workflows/providers/seedance.py)


- [SonautoProvider](src/plugins/workflows/providers/sonauto.py)


- [DecisionsProvider](src/plugins/workflows/providers/decisions.py)


- [FalProvider](src/plugins/workflows/providers/fal.py)


- [WavespeedProvider](src/plugins/workflows/providers/wavespeed.py)


- [ReplicateProvider](src/plugins/workflows/providers/replicate.py)



**Voice_training**


- [TrainedVoiceProvider](src/plugins/voice_training/providers/trained_voice.py)


</details>
<details>
  <summary>Create a Provider</summary>
To create a Provider module, add a new file under `src/plugins/workflows/providers/`, or under `src/plugins/<your_plugin>/providers/` to ship it in a plugin, with the name of your module, for example `my_provider.py`.


This file must contain a class definition that inherits from `Provider`.

Note: If more than one class is declared in the file, then you must mark your provider class with the decorator `@set_module_type('Providers')`.

</details>

### Studios

_Defined by the Studio plugin._


Studio modules define editors for creating and modifying different types of content.











<details>
  <summary>Implementations</summary>


**Studio**


- [ImageStudio](src/plugins/studio/studios/image_studio.py)


- [VideoStudio](src/plugins/studio/studios/video_studio.py)


- [TextStudio](src/plugins/studio/studios/text_studio.py)



**Finance**


- [H5Studio](src/plugins/finance/studios/h5_studio.py)


</details>
<details>
  <summary>Create a Studio</summary>
To create a Studio module, add a new file under `src/plugins/studio/studios/`, or under `src/plugins/<your_plugin>/studios/` to ship it in a plugin, with the name of your module, for example `my_studio.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your studio class with the decorator `@set_module_type('Studios')`.

</details>

### Text_operations

_Defined by the Studio plugin._


AI-powered text operations (summarize, translate, etc.)



<details>
  <summary>Implementations</summary>

</details>
<details>
  <summary>Create a Text_operation</summary>
To create a Text_operation module, add a new file under `src/plugins/studio/operations/text/`, or under `src/plugins/<your_plugin>/text/` to ship it in a plugin, with the name of your module, for example `my_text_operation.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your text_operation class with the decorator `@set_module_type('Text_operations')`.

</details>

### Video_operations

_Defined by the Studio plugin._


AI-powered video operations (remix, extend, transcribe, etc.)





<details>
  <summary>Implementations</summary>


**Studio**


- [Transcribe](src/plugins/studio/operations/video/transcribe.py)


</details>
<details>
  <summary>Create a Video_operation</summary>
To create a Video_operation module, add a new file under `src/plugins/studio/operations/video/`, or under `src/plugins/<your_plugin>/video/` to ship it in a plugin, with the name of your module, for example `my_video_operation.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your video_operation class with the decorator `@set_module_type('Video_operations')`.

</details>

### Web_stacks

_Defined by the Projects plugin._


Runtimes that serve a Website project: how to recognise one, what to run for it, and where the preview points















<details>
  <summary>Implementations</summary>


**Projects**


- [PythonStack](src/plugins/projects/core/web_stacks/python.py)


- [StaticStack](src/plugins/projects/core/web_stacks/static.py)


- [XamppStack](src/plugins/projects/core/web_stacks/xampp.py)


- [WampStack](src/plugins/projects/core/web_stacks/wamp.py)


- [NodeStack](src/plugins/projects/core/web_stacks/node.py)


- [PhpStack](src/plugins/projects/core/web_stacks/php.py)


</details>
<details>
  <summary>Create a Web_stack</summary>
To create a Web_stack module, add a new file under `src/plugins/projects/core/web_stacks/`, or under `src/plugins/<your_plugin>/web_stacks/` to ship it in a plugin, with the name of your module, for example `my_web_stack.py`.


This file must contain a class definition.

Note: If more than one class is declared in the file, then you must mark your web_stack class with the decorator `@set_module_type('Web_stacks')`.

</details>

