from contextlib import contextmanager

from gui import system
from gui.gui_utils.new_item_dialog import NewNamedItemDialog
from gui.tests import _load_mirror
from utils import module_cipher, sql

h = _load_mirror('plugins.workflows.pages.__init__')
ENV = 'ZZ_env'
RENAMED = 'ZZ_env_renamed'


def Scaffolded_Test(self, main, ui):
    """The generic tree test, with Docker faked so selecting a new Docker
    environment doesn't query a real Docker daemon."""
    with fake_docker():
        _load_mirror('gui.widgets.config_db_tree').Scaffolded_Test(
            self, main, ui)


@contextmanager
def fake_docker():
    """Fake the container methods of the Docker environment class. Yields
    its state: ``running``, and ``error``, raised by ``start`` when set."""
    cls = next((c for name, c in system.manager.modules.get_modules_in_folder(
        'Environments', fetch_keys=('name', 'class'))
        if name.lower() == 'docker' and isinstance(c, type)), None)
    state = {'running': False, 'error': None}
    if cls is None:
        yield state
        return

    def start(_):
        if state['error']:
            raise RuntimeError(state['error'])
        state['running'] = True

    def stop(_):
        state['running'] = False

    originals = {name: vars(cls)[name]
                 for name in ('start', 'stop', 'is_running')}
    cls.start, cls.stop = start, stop
    cls.is_running = lambda _: state['running']
    try:
        yield state
    finally:
        for name, fn in originals.items():
            setattr(cls, name, fn)


def test_environment_settings(main, ui):
    page = h.open_page(main, ui, 'environments')
    fields, docker = page.config_widget.widgets
    image, container, ports, volumes, env_vars = docker.widgets
    with fake_docker() as state:
        try:
            _clean_up(ui, page)
            with ui.feature('Plugins/workflows/Pages/Environments'):
                ui.click_widget(page.tree_buttons.inner_widget.btn_add)
                dialog = ui.wait_for_modal(NewNamedItemDialog)
                assert not ui.run_on_main(dialog.create_btn.isEnabled), (
                    "Create was enabled without a name")
                ui.type_text(ENV)
                ui.press('enter')
                ui.wait_until(
                    lambda: page.get_selected_item_id() == _id(ENV),
                    message="Add didn't add and select the environment")
                ui.wait_until(fields.environment_type_wgt.isVisible,
                              message="The environment's type isn't shown")
            types = ui.run_on_main(lambda: [
                fields.environment_type_wgt.itemText(i)
                for i in range(fields.environment_type_wgt.count())
                if fields.environment_type_wgt.itemData(i) != '<NEW>'])
            docker_type = next((t for t in types if t.lower() == 'docker'), None)
            other = next((t for t in types if t.lower() != 'docker'), None)
            assert docker_type and other, f"The environment types are {types}"

            with ui.feature('Plugins/workflows/Pages/Environments/environment type/other types'):
                h.pick_combo(ui, fields.environment_type_wgt, other)
                ui.wait_until(lambda: _config()['environment_type'] == other,
                              message="The type didn't save")
                ui.wait_until(lambda: not docker.isVisible(),
                              message=f"{other} shows the Docker settings")

            with ui.feature('Plugins/workflows/Pages/Environments/environment type/docker'):
                h.pick_combo(ui, fields.environment_type_wgt, docker_type)
                ui.wait_until(lambda: _config()['environment_type'] == docker_type,
                              message="The Docker type didn't save")
                ui.wait_until(docker.isVisible,
                              message="Docker doesn't show its settings")

            with ui.feature('Plugins/workflows/Pages/Environments/image source'):
                assert _shown(ui, image, 'image_name', 'dockerfile_path') == (
                    True, False), "Pull image doesn't show only the image name"
                h.pick_combo(ui, image.image_source_wgt, 'Build from Dockerfile')
                ui.wait_until(lambda: _config().get('docker.image_source')
                              == 'Build from Dockerfile',
                              message="The image source didn't save")
                ui.wait_until(lambda: _shown(ui, image, 'image_name',
                                             'dockerfile_path') == (False, True),
                              message="Build from Dockerfile doesn't show "
                                      "only the Dockerfile picker")

            with ui.feature('Plugins/workflows/Pages/Environments/container settings'):
                h.type_into(ui, container.working_dir_wgt, '/zz')
                h.pick_combo(ui, container.network_mode_wgt, 'host')
                ui.wait_until(lambda: (_config().get('docker.working_dir'),
                                       _config().get('docker.network_mode'))
                              == ('/zz', 'host'), timeout=5,
                              message="The container settings didn't save")

            with ui.feature('Plugins/workflows/Pages/Environments/container controls/start'):
                assert ui.run_on_main(container.status_label.text) == 'Stopped'
                ui.click_widget(container.btn_start)
                ui.wait_until(lambda: container.status_label.text() == 'Running',
                              message="Start didn't start the container")

            with ui.feature('Plugins/workflows/Pages/Environments/container controls/stop'):
                ui.click_widget(container.btn_stop)
                ui.wait_until(lambda: container.status_label.text() == 'Stopped',
                              message="Stop didn't stop the container")
                assert not state['running']

            with ui.feature('Plugins/workflows/Pages/Environments/container controls/error'):
                state['error'] = 'no daemon'
                ui.click_widget(container.btn_start)
                ui.wait_until(
                    lambda: container.status_label.text() == 'Error: no daemon',
                    message="A failed start didn't show its error")

            with ui.feature('Plugins/workflows/Pages/Environments/port mappings'):
                _add_row(ui, ports)
                _edit_cell(ui, ports, 0, '8080')
                ui.wait_until(lambda: _config().get('docker.ports.data') == [
                    {'host_port': '8080', 'container_port': ''}],
                    message="The port mapping didn't save")
                _remove_row(ui, ports)
                ui.wait_until(lambda: _config().get('docker.ports.data') == [],
                              message="Removing the port mapping didn't save")

            with ui.feature('Plugins/workflows/Pages/Environments/volume mounts'):
                _add_row(ui, volumes)
                _edit_cell(ui, volumes, 0, '/tmp/zz')
                ui.wait_until(lambda: _config().get('docker.volumes.data') == [
                    {'host_path': '/tmp/zz', 'container_path': '', 'mode': 'rw'}],
                    message="The volume mount didn't save")
                _remove_row(ui, volumes)
                ui.wait_until(lambda: _config().get('docker.volumes.data') == [],
                              message="Removing the volume mount didn't save")

            with ui.feature('Plugins/workflows/Pages/Environments/environment variables'):
                _add_row(ui, env_vars)
                _edit_cell(ui, env_vars, 0, 'ZZ_VAR')
                ui.wait_until(lambda: _config().get('docker.env_vars.data') == [
                    {'variable': 'ZZ_VAR', 'value': ''}],
                    message="The environment variable didn't save")
                _remove_row(ui, env_vars)
                ui.wait_until(lambda: _config().get('docker.env_vars.data') == [],
                              message="Removing the variable didn't save")

            with ui.feature('Plugins/workflows/Pages/Environments/reloads environments'):
                ui.click_tree_item_cell(page.tree, ENV, 0, double=True)
                ui.hotkey('ctrl', 'a')
                ui.type_text(RENAMED)
                ui.press('enter')
                ui.wait_until(lambda: _id(RENAMED), message="Rename didn't save")
                ui.wait_until(
                    lambda: system.manager.environments.get_env_from_name(RENAMED),
                    message="The environments weren't reloaded")
        finally:
            _clean_up(ui, page)


def _add_row(ui, json_tree):
    ui.click_widget(json_tree.tree_buttons.inner_widget.btn_add)
    ui.wait_until(lambda: json_tree.tree.topLevelItemCount() == 1,
                  message="Add didn't add a row")


def _edit_cell(ui, json_tree, column, text):
    ui.click_tree_item_cell(json_tree.tree, 0, column, double=True)
    ui.type_text(text)
    ui.press('enter')


def _remove_row(ui, json_tree):
    ui.click_tree_item_cell(json_tree.tree, 0, 1)
    ui.click_widget(json_tree.tree_buttons.inner_widget.btn_delete)
    ui.wait_until(lambda: json_tree.tree.topLevelItemCount() == 0,
                  message="Delete didn't remove the row")


def _shown(ui, fields, *keys):
    return ui.run_on_main(lambda: tuple(
        getattr(fields, f'{key}_wgt').isVisible() for key in keys))


def _id(name):
    return sql.get_scalar("SELECT id FROM environments WHERE name = ?", (name,))


def _config():
    row = sql.get_results(
        "SELECT id, config FROM environments WHERE name LIKE 'ZZ_env%'",
        return_type='tuple')
    return module_cipher.load_row_config('environments', *row) if row else {}


def _clean_up(ui, page):
    ui.dismiss_modals()
    sql.execute("DELETE FROM environments WHERE name LIKE 'ZZ_env%'")
    ui.run_on_main(page.load)
    ui.run_on_main(system.manager.environments.load)
