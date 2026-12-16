from PySide6.QtWidgets import QDialog, QLabel, QHBoxLayout, QWidget

from gui import system
from gui.gui_utils.helpers import (
    find_attribute, find_main, safe_single_shot, set_style_property,
)
from gui.gui_utils.icon_button import IconButton
from gui.gui_utils.new_item_dialog import NewNamedItemDialog
from gui.widgets.config_db_tree import ConfigDBTree
from gui.widgets.config_joined import ConfigJoined
from gui.widgets.config_fields import ConfigFields
from gui.widgets.config_json_tree import ConfigJsonTree
from plugins.workflows.environments.safe_integrated import (
    DEFAULT_IMPORTS, DEFAULT_METHODS)
from utils.helpers import exec_non_modal


class Page_Environments_Settings(ConfigDBTree):
    display_name = 'Envs'
    page_type = 'settings'

    def __init__(self, parent):
        super().__init__(
            parent=parent,
            table_name='environments',
            query="""
                SELECT
                    name,
                    id,
                    folder_id
                FROM environments
                ORDER BY pinned DESC, name COLLATE NOCASE""",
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
            add_item_options={
                'title': 'Add Environment',
                'prompt': 'Enter a name for the environment:',
            },
            del_item_options={
                'title': 'Delete Environment',
                'prompt': 'Are you sure you want to delete this environment?',
            },
            readonly=False,
            layout_type='horizontal',
            folder_key='environments',
            config_widget=self.EnvironmentConfig(parent=self),
        )

    def on_edited(self):
        system.manager.environments.load()

    def get_new_item_values(self):
        dialog = NewNamedItemDialog(
            self, 'New Environment', 'Create a new environment',
            description_placeholder='What is the environment for? An agent '
                                    'will set it up',
        )
        if exec_non_modal(dialog) != QDialog.Accepted:
            return None
        if dialog.description:
            safe_single_shot(0, lambda: find_main().ask_page_editor(
                f'Set up the new environment "{dialog.name}": '
                f'{dialog.description}'))
        return {'name': dialog.name}

    class EnvironmentConfig(ConfigJoined):
        def __init__(self, parent):
            super().__init__(parent=parent, layout_type='vertical')
            self.propagate_config = True
            self.widgets = [
                self.EnvironmentFields(parent=self),
                self.DockerSettings(parent=self),
                self.SafeSettings(parent=self),
            ]

        class EnvironmentFields(ConfigFields):
            def __init__(self, parent):
                super().__init__(
                    parent=parent,
                    add_stretch_to_end=False,
                    schema=[
                        {
                            'text': 'Environment Type',
                            'key': 'environment_type',
                            'type': 'module',
                            'module_type': 'Environments',
                        },
                    ]
                )

            def load_config(self, json_config=None):
                super().load_config(json_config)
                self.show_type_settings()

            def update_config(self):
                super().update_config()
                self.show_type_settings()

            def show_type_settings(self):
                env_type = self.config.get('environment_type', '').lower()
                self.parent.widgets[1].setVisible(env_type == 'docker')
                self.parent.widgets[2].setVisible(
                    env_type == 'safe_integrated')

        class DockerSettings(ConfigJoined):
            """Docker-specific settings, shown when type is Docker."""

            def __init__(self, parent):
                super().__init__(
                    parent=parent, layout_type='vertical'
                )
                self.widgets = [
                    self.ImageFields(parent=self),
                    self.ContainerFields(parent=self),
                    self.PortMappings(parent=self),
                    self.VolumeMounts(parent=self),
                    self.EnvVars(parent=self),
                ]
                self.hide()

            class ImageFields(ConfigFields):
                """Docker image source configuration."""

                def __init__(self, parent):
                    super().__init__(parent=parent)
                    self.add_stretch_to_end = False
                    self.conf_namespace = 'docker'
                    self.schema = [
                        {
                            'text': 'Image source',
                            'key': 'image_source',
                            'type': (
                                'Pull image',
                                'Build from Dockerfile',
                            ),
                            'default': 'Pull image',
                            'width': 180,
                        },
                        {
                            'text': 'Image name',
                            'key': 'image_name',
                            'type': str,
                            'default': 'python:3.12-slim',
                            'width': 250,
                            'tooltip': (
                                'Docker image to pull '
                                '(e.g. python:3.12-slim)'
                            ),
                            'visibility_predicate': lambda s: s.config.get(
                                'docker.image_source', 'Pull image'
                            ) == 'Pull image',
                        },
                        {
                            'text': 'Dockerfile path',
                            'key': 'dockerfile_path',
                            'type': 'file_picker',
                            'default': '',
                            'width': 250,
                            'visibility_predicate': lambda s: s.config.get(
                                'docker.image_source', 'Pull image'
                            ) != 'Pull image',
                        },
                    ]

            class ContainerFields(ConfigFields):
                """Container settings and lifecycle controls."""

                def __init__(self, parent):
                    super().__init__(parent=parent)
                    self.add_stretch_to_end = False
                    self.conf_namespace = 'docker'
                    self.schema = [
                        {
                            'text': 'Working dir',
                            'key': 'working_dir',
                            'type': str,
                            'default': '/app',
                            'width': 200,
                        },
                        {
                            'text': 'Network',
                            'key': 'network_mode',
                            'type': ('bridge', 'host', 'none'),
                            'default': 'bridge',
                            'width': 120,
                        },
                    ]

                def after_init(self):
                    controls = QWidget(self)
                    layout = QHBoxLayout(controls)
                    layout.setContentsMargins(0, 4, 0, 4)

                    self.status_label = QLabel('Stopped')
                    self.status_label.setProperty('class', 'run-status')
                    layout.addWidget(self.status_label)
                    layout.addStretch(1)

                    self.btn_start = IconButton(
                        parent=controls,
                        icon_path=':/resources/icon-run.png',
                        tooltip='Start container',
                        size=18,
                    )
                    self.btn_start.clicked.connect(
                        self._start_container
                    )
                    layout.addWidget(self.btn_start)

                    self.btn_stop = IconButton(
                        parent=controls,
                        icon_path=':/resources/icon-stop.png',
                        tooltip='Stop container',
                        size=18,
                    )
                    self.btn_stop.clicked.connect(
                        self._stop_container
                    )
                    layout.addWidget(self.btn_stop)

                    self.layout.addWidget(controls)

                def _get_docker_env(self):
                    """Get the live Docker environment instance."""
                    if not hasattr(system.manager, 'environments'):
                        return None
                    tree = find_attribute(self, 'tree')
                    if tree is None:
                        return None
                    item_id = tree.get_selected_item_id()
                    if item_id is None:
                        return None
                    tup = system.manager.environments.get(item_id)
                    if tup is None:
                        return None
                    _, env = tup
                    return env

                def _start_container(self):
                    env = self._get_docker_env()
                    if env and hasattr(env, 'start'):
                        try:
                            env.start()
                        except Exception as e:
                            self.status_label.setText(f'Error: {e}')
                            return
                    self._refresh_status()

                def _stop_container(self):
                    env = self._get_docker_env()
                    if env and hasattr(env, 'stop'):
                        try:
                            env.stop()
                        except Exception as e:
                            self.status_label.setText(f'Error: {e}')
                            return
                    self._refresh_status()

                def _refresh_status(self):
                    if not hasattr(self, 'status_label'):
                        return
                    env = self._get_docker_env()
                    if env and hasattr(env, 'is_running'):
                        running = env.is_running()
                        if running:
                            self.status_label.setText('Running')
                        else:
                            self.status_label.setText('Stopped')
                    else:
                        running = False
                        self.status_label.setText('Stopped')
                    set_style_property(
                        self.status_label, 'running', running
                    )

                def load_config(self, json_config=None):
                    super().load_config(json_config)
                    self._refresh_status()

            class PortMappings(ConfigJsonTree):
                """Port mapping configuration."""

                def __init__(self, parent):
                    super().__init__(
                        parent=parent,
                        conf_namespace='docker.ports',
                        schema=[
                            {
                                'text': 'Host port',
                                'key': 'host_port',
                                'type': str,
                                'width': 100,
                                'default': '',
                            },
                            {
                                'text': 'Container port',
                                'key': 'container_port',
                                'type': str,
                                'width': 100,
                                'default': '',
                            },
                        ],
                        add_item_options={
                            'title': 'Add Port',
                            'prompt': 'NA',
                        },
                        del_item_options={
                            'title': 'Remove Port',
                            'prompt': 'Remove this port mapping?',
                        },
                    )

            class VolumeMounts(ConfigJsonTree):
                """Volume mount configuration."""

                def __init__(self, parent):
                    super().__init__(
                        parent=parent,
                        conf_namespace='docker.volumes',
                        schema=[
                            {
                                'text': 'Host path',
                                'key': 'host_path',
                                'type': str,
                                'width': 150,
                                'default': '',
                            },
                            {
                                'text': 'Container path',
                                'key': 'container_path',
                                'type': str,
                                'width': 150,
                                'default': '',
                            },
                            {
                                'text': 'Mode',
                                'key': 'mode',
                                'type': ('rw', 'ro'),
                                'width': 50,
                                'default': 'rw',
                            },
                        ],
                        add_item_options={
                            'title': 'Add Volume',
                            'prompt': 'NA',
                        },
                        del_item_options={
                            'title': 'Remove Volume',
                            'prompt': 'Remove this volume mount?',
                        },
                    )

            class EnvVars(ConfigJsonTree):
                """Container environment variables."""

                def __init__(self, parent):
                    super().__init__(
                        parent=parent,
                        conf_namespace='docker.env_vars',
                        schema=[
                            {
                                'text': 'Variable',
                                'key': 'variable',
                                'type': str,
                                'width': 150,
                                'default': '',
                            },
                            {
                                'text': 'Value',
                                'key': 'value',
                                'type': str,
                                'width': 200,
                                'stretch': True,
                                'default': '',
                            },
                        ],
                        add_item_options={
                            'title': 'Add Env Var',
                            'prompt': 'NA',
                        },
                        del_item_options={
                            'title': 'Remove Env Var',
                            'prompt': 'Remove this environment variable?',
                        },
                    )

        class SafeSettings(ConfigFields):
            """Restricted Python settings, shown when type is
            safe_integrated."""

            def __init__(self, parent):
                super().__init__(parent=parent)
                self.conf_namespace = 'safe'
                self.schema = [
                    {
                        'text': 'Allowed imports',
                        'key': 'imports',
                        'type': 'list',
                        'of_type': 'text',
                        'default': DEFAULT_IMPORTS,
                        'label_position': 'top',
                        'tooltip': (
                            'Modules the code can import. Their own '
                            'imports stay hidden unless allowed too, '
                            'e.g. collections.abc'
                        ),
                    },
                    {
                        'text': 'App methods',
                        'key': 'methods',
                        'type': 'list',
                        'of_type': 'text',
                        'default': DEFAULT_METHODS,
                        'label_position': 'top',
                        'tooltip': (
                            'Methods the code can call, e.g. sql.execute '
                            'or system.manager.blocks.get. They run in '
                            'the app, unrestricted'
                        ),
                    },
                    {
                        'text': 'Timeout (minutes)',
                        'key': 'timeout',
                        'type': int,
                        'minimum': 1,
                        'maximum': 9999,
                        'default': 5,
                        'has_toggle': True,
                    },
                    {
                        'text': 'Memory limit (MB)',
                        'key': 'memory_mb',
                        'type': int,
                        'minimum': 128,
                        'maximum': 65536,
                        'default': 1024,
                        'has_toggle': True,
                        'tooltip': 'Only enforced on Linux',
                    },
                ]
                self.hide()