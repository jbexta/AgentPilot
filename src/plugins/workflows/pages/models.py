import qasync
from PySide6.QtWidgets import QLineEdit, QMessageBox, QStyledItemDelegate

from gui import system
from gui.fields.model import ModelComboBox
from gui.widgets.config_db_tree import ConfigDBTree
from gui.widgets.config_fields import ConfigFields
from gui.widgets.config_joined import ConfigJoined
from gui.widgets.config_tabs import ConfigTabs
from plugins.workflows.widgets.explore_models import ExploreModels
from plugins.workflows.widgets.multi_preview import MultiPreview
from gui.gui_utils.helpers import clear_layout, find_ancestor_tree_item_id, find_main
from plugins.workflows.widgets.generate_widget import GenerateWidget
from utils.helpers import block_signals
from utils import sql
from utils.helpers import display_message_box, display_message
from utils.reset import reset_models


class Page_Models_Settings(ConfigDBTree):
    display_name = 'Models'
    page_type = 'settings'  # either 'settings', 'main', or 'any' ('any' means it can be pinned between main and settings)

    def __init__(self, parent):
        super().__init__(
            parent=parent,
            table_name='apis',
            manager='apis',
            query="""
                SELECT
                    name,
                    id,
                    CASE WHEN client_key LIKE '$%' THEN client_key WHEN client_key != '' THEN '••••••••' ELSE '' END,
                    CASE WHEN api_key LIKE '$%' THEN api_key WHEN api_key != '' THEN '••••••••' ELSE '' END
                FROM apis
                ORDER BY
                    provider_plugin = 'local' DESC,
                    pinned DESC,
                    api_key != '' DESC, 
                    name""",
            schema=[
                {
                    'text': 'Provider',
                    'key': 'name',
                    'type': str,
                    'width': 150,
                },
                {
                    'text': 'id',
                    'key': 'id',
                    'type': int,
                    'visible': False,
                },
                {
                    'text': 'Client Key',
                    'key': 'client_key',
                    'type': str,
                    'width': 100,
                },
                {
                    'text': 'API Key',
                    'type': str,
                    'key': 'api_key',
                    'stretch': True,
                },
            ],
            add_item_options={'title': 'Add API', 'prompt': 'Enter a name for the API:'},
            del_item_options={'title': 'Delete API', 'prompt': 'Are you sure you want to delete this API?'},
            readonly=False,
            layout_type='vertical',
            config_widget=self.Kinds_Tab_Widget(parent=self),
            extra_buttons=[
                {
                    'text': 'Sync models',
                    'icon_path': ':/resources/icon-refresh.png',
                    'submenu': self.sync_menu,
                },
            ],
        )

        for column in (2, 3):
            self.tree.setItemDelegateForColumn(column, CredentialDelegate(self.tree))

    def on_cell_edited(self, item, column=None):
        if column is None:
            column = self.tree.currentColumn()
        if column not in (2, 3):
            return super().on_cell_edited(item)
        value = item.text(column).strip()
        if value == '••••••••':
            return
        try:
            self.manager.save_credential(int(item.text(1)), self.schema[column]['key'], value)
        except Exception:
            display_message('Could not save the credential. Check the OS keyring or enter $VARIABLE.',
                            icon=QMessageBox.Warning)
        finally:
            with block_signals(self.tree):
                item.setText(column, '' if not value else '••••••••')
            self.load()
        self.on_edited()

    def sync_menu(self):
        providers = set(sql.get_results(
            "SELECT DISTINCT provider_plugin FROM models WHERE provider_plugin IS NOT NULL",
            return_type='list',
        )) | {'local'}
        return [
            {'text': 'Sync All', 'target': lambda: self.sync_models()},
            {'type': 'separator'},
            *(
                {'text': provider.replace('_', ' ').title(), 'target': lambda *_, p=provider: self.sync_models(p)}
                for provider in sorted(providers)
            ),
        ]

    @qasync.asyncSlot()
    async def sync_models(self, provider=None):
        if provider != 'local':
            what = f"{provider.replace('_', ' ').title()} models" if provider else 'APIs and models'
            res = display_message_box(
                icon=QMessageBox.Question,
                text=f"This will reset your {what} to the latest known models.\nAll model parameters will be reset\nAPI keys will be preserved\nAre you sure you want to continue?",
                title=f"Reset {what}",
                buttons=QMessageBox.Yes | QMessageBox.No,
            )

            if res != QMessageBox.Yes:
                return

            reset_models(provider=provider)
        if provider in (None, 'local'):
            await system.manager.providers['local'].sync_models()
        self.on_edited()
        self.load()

        display_message('Models synced successfully', 'Success')

    def on_edited(self):
        system.manager.apis.load()
        system.manager.models.load()
        system.manager.providers.load()
        main = find_main()
        for model_combobox in main.findChildren(ModelComboBox):
            model_combobox.load()
    
    class Kinds_Tab_Widget(ConfigTabs):
        def __init__(self, parent):
            super().__init__(parent=parent)
            self.propagate_config = True
            self.provider = None
            self.pages = {
                'Chat': self.Tab_Kind(parent=self, kind='CHAT'),
                'Video': self.Tab_Kind(parent=self, kind='VIDEO'),
                'Image': self.Tab_Kind(parent=self, kind='IMAGE'),
                'Audio': self.Tab_Kind(parent=self, kind='AUDIO'),
                'Text': self.Tab_Kind(parent=self, kind='TEXT'),
                '3D': self.Tab_Kind(parent=self, kind='3D'),
                'Decision': self.Tab_Kind(parent=self, kind='DECISION'),
                'Embedding': self.Tab_Kind(parent=self, kind='EMBEDDING'),
            }

        def load_config(self, json_config=None):
            super().load_config(json_config)

            api_id = find_ancestor_tree_item_id(self)
            kinds_in_api = sql.get_results("""
                SELECT DISTINCT kind
                FROM models
				WHERE api_id = ?""", 
                (api_id,), return_type='list'
            )
            provider = sql.get_scalar("SELECT provider_plugin FROM apis WHERE id = ?", (api_id,))
            if provider == 'local':
                kinds_in_api += ['CHAT', 'EMBEDDING']

            with block_signals(self.content, recurse_children=False):
                while self.content.count() > 0:
                    self.content.removeTab(0)

                for tab_name, tab_widget in self.pages.items():
                    is_visible = tab_name.upper() in kinds_in_api
                    if is_visible:
                        self.content.addTab(tab_widget, tab_name)

                if self.content.count() > 0:
                    self.content.setCurrentIndex(0)

        class Tab_Kind(ConfigTabs):
            def __init__(self, parent, kind):
                super().__init__(parent=parent)
                self.kind = kind
                self.pages = {
                    'Models': self.Tab_Kind_Models(parent=self),
                    'Config': self.Tab_Kind_Config(parent=self),
                }
            
            class Tab_Kind_Models(ConfigDBTree):
                def __init__(self, parent):
                    super().__init__(
                        parent=parent,
                        table_name='models',
                        manager='models',
                        kind=parent.kind,
                        query="""
                            SELECT
                                name,
                                id
                            FROM models
                            WHERE api_id = :api_id
                                AND kind = :kind
                            ORDER BY pinned DESC, name COLLATE NOCASE""",
                        query_params={
                            'api_id': lambda: find_ancestor_tree_item_id(self.parent),
                        },
                        schema=[
                            {
                                'text': 'Name',
                                'key': 'name',
                                'type': str,
                                'stretch': True,
                            },
                            {
                                'text': 'id',
                                'key': 'id',
                                'type': int,
                                'visible': False,
                            },
                        ],
                        add_item_options={'title': 'Add Model', 'prompt': 'Enter a name for the model:'},
                        del_item_options={'title': 'Delete Model', 'prompt': 'Are you sure you want to delete this model?'},
                        layout_type='horizontal',
                        readonly=False,
                        config_widget=self.Kind_Model_Config(parent=self),
                        tree_header_hidden=True,
                        extra_buttons=[
                            {
                                'text': 'Explore',
                                'icon_path': ':/resources/icon-globe.png',
                                'tooltip': 'Explore models to download',
                                'checkable': True,
                                'visibility_predicate': lambda: getattr(self, 'is_local', False),
                                'target': self.toggle_explore,
                            },
                        ],
                    )
                    self.explore_action = self.tree_buttons.inner_widget.btn_explore
                    self.explore_widget = ExploreModels(parent=self, kind=parent.kind)
                    self.explore_widget.hide()
                    self.config_layout.addWidget(self.explore_widget)

                def load(self, *args, **kwargs):
                    super().load(*args, **kwargs)
                    api_id = find_ancestor_tree_item_id(self.parent)
                    self.is_local = sql.get_scalar("SELECT provider_plugin FROM apis WHERE id = ?", (api_id,)) == 'local'
                    self.tree_buttons.reload_predicates()
                    if not self.is_local:
                        self.explore_action.setChecked(False)

                def toggle_explore(self, checked):
                    self.explore_widget.setVisible(checked)
                    if checked:
                        self.toggle_config_widget(None)
                        self.explore_widget.refresh()
                    else:
                        self.on_item_selected()

                def update_name(self):
                    pass

                def on_edited(self):
                    parent = self.parent
                    while parent:
                        if hasattr(parent, 'on_edited'):
                            parent.on_edited()
                            return
                        parent = getattr(parent, 'parent', None)

                def on_item_selected(self):
                    with block_signals(self.explore_action, recurse_children=False):
                        self.explore_action.setChecked(False)
                    self.explore_widget.hide()
                    model_id = self.get_selected_item_id()
                    if not model_id:
                        clear_layout(self.config_widget.model_params.layout)
                        return

                    # todo clean & dedupe
                    model_metadata = sql.get_scalar("""
                        SELECT metadata
                        FROM models
                        WHERE id = ?
                    """, (model_id,), load_json=True)

                    model_input_schema = model_metadata.get('input_schema', [])

                    self.config_widget.model_params.schema = model_input_schema
                    self.config_widget.model_params.build_schema()
                    super().on_item_selected()

                class Kind_Model_Config(ConfigJoined):
                    def __init__(self, parent):
                        super().__init__(parent=parent)
                        self.propagate_config = True
                        self.model_params = self.Kind_Model_Params(parent=self)
                        self.multi_preview = MultiPreview(parent=self)
                        self.widgets = [
                            self.Kind_Model_Header(parent=self),
                            self.model_params,
                            self.GenerateFields(parent=self),
                            self.multi_preview,
                        ]

                    class Kind_Model_Header(ConfigFields):
                        def __init__(self, parent):
                            super().__init__(parent=parent)  # , add_stretch_to_end=False)
                            self.schema = [
                                {
                                    'text': 'Model name',
                                    'key': '_model_name',
                                    'type': str,
                                },
                            ]

                    class GenerateFields(GenerateWidget):
                        def get_current_model(self):
                            config_joined = self.parent
                            header = config_joined.widgets[0]
                            model_name = header._model_name_wgt.get_value()
                            if not model_name:
                                return None

                            kind = self._get_kind()
                            provider_plugin = self._get_provider_plugin()
                            model_params = config_joined.model_params.get_config()

                            return {
                                'model_name': model_name,
                                'kind': kind,
                                'provider': provider_plugin,
                                'model_params': model_params,
                            }

                        def _get_kind(self):
                            widget = self.parent
                            while widget is not None:
                                if hasattr(widget, 'kind'):
                                    return widget.kind
                                widget = getattr(widget, 'parent', None)
                            return None

                        def _get_provider_plugin(self):
                            model_id = self._get_model_id()
                            if not model_id:
                                return None
                            return sql.get_scalar("""
                                SELECT provider_plugin
                                FROM models
                                WHERE id = ?
                            """, (model_id,))

                        def _get_model_id(self):
                            widget = self.parent
                            while widget is not None:
                                if hasattr(widget, 'get_selected_item_id'):
                                    return widget.get_selected_item_id()
                                widget = getattr(widget, 'parent', None)
                            return None

                    class Kind_Model_Params(ConfigFields):
                        def __init__(self, parent):
                            super().__init__(
                                parent=parent,
                                auto_label_width=True,
                            )
                            self.schema = []

            class Tab_Kind_Config(ConfigFields):
                def __init__(self, parent):
                    super().__init__(
                        parent=parent,
                        auto_label_width=True
                    )
                    # self.provider_name = None
                    self.schema = []


class CredentialDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        editor = QLineEdit(parent)
        editor.setEchoMode(QLineEdit.Password)
        return editor

    def setEditorData(self, editor, index):
        value = index.data() or ''
        editor.setText(value)
        editor.selectAll()
        editor.setModified(False)

    def setModelData(self, editor, model, index):
        if editor.isModified():
            model.setData(index, editor.text().replace('••••••••', ''))
