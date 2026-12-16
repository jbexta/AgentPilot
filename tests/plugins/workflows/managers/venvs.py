import os
import shutil
import tempfile

from gui import system
from plugins.workflows.managers import venvs as venvs_module

PIP_LIST = ("Package    Version\n---------- -------\n"
            "requests   2.32.0\nzz-lib     1.0\n")


def test_venvs(main, ui):
    venvs = system.manager.venvs
    tmp = tempfile.mkdtemp()
    old_app_path = venvs_module.get_application_path
    old_run = venvs_module.run_command
    before = dict(venvs)
    commands = []

    def fake_run(command, shell=False, env=None):
        commands.append(command)
        if command[:3] == ['python3', '-m', 'venv']:
            os.makedirs(os.path.join(command[3], 'bin'))
        return PIP_LIST

    try:
        venvs_module.get_application_path = lambda: tmp

        with ui.feature('Plugins/workflows/Managers/venvs/load()'):
            ui.run_on_main(venvs.load)
            assert dict(venvs) == before, "Loading without a folder changed it"
            os.makedirs(os.path.join(tmp, 'venvs', 'zz_one'))
            os.makedirs(os.path.join(tmp, 'venvs', 'zz_two'))
            ui.run_on_main(venvs.load)
            assert {'zz_one', 'zz_two'} <= set(venvs), list(venvs)
            assert venvs['zz_one'].python_path == os.path.join(
                tmp, 'venvs', 'zz_one', 'bin', 'python')
            shutil.rmtree(os.path.join(tmp, 'venvs', 'zz_two'))
            ui.run_on_main(venvs.load)
            assert 'zz_two' not in venvs, "A removed venv is still listed"

        with ui.feature('Plugins/workflows/Managers/venvs/add()'):
            venvs_module.run_command = fake_run
            ui.run_on_main(lambda: venvs.add('zz_new'))
            path = os.path.join(tmp, 'venvs', 'zz_new')
            assert commands == [['python3', '-m', 'venv', path]], commands
            assert 'zz_new' in venvs, "The new venv wasn't loaded"
            try:
                ui.run_on_main(lambda: venvs.add('zz_new'))
            except ValueError as e:
                assert 'already exists' in str(e), str(e)
            else:
                raise AssertionError("Adding an existing venv didn't raise")

        with ui.feature('Plugins/workflows/Managers/venvs/packages'):
            venv = venvs['zz_new']
            assert venv.list_packages() == [], "Listed without pip"
            for exe in (venv.python_path, venv.pip_path):
                open(exe, 'w').close()
            commands.clear()
            assert venv.list_packages() == [
                ['requests', '2.32.0'], ['zz-lib', '1.0']]
            assert commands == [[venv.python_path, venv.pip_path, 'list']]
            assert venv.has_package('zz-lib')
            assert not venv.has_package('numpy')

        with ui.feature('Plugins/workflows/Managers/venvs/delete()'):
            venvs_module.run_command = old_run
            ui.run_on_main(lambda: venvs.delete('zz_no_such_venv'))
            ui.run_on_main(lambda: venvs.delete('zz_new'))
            assert not os.path.exists(path), "Deleting kept the venv folder"
            assert 'zz_new' not in venvs

        with ui.feature('Plugins/workflows/Managers/venvs'):
            folder = os.path.join(tmp, 'venvs')
            os.makedirs(os.path.join(folder, 'zz_three'))
            ui.run_on_main(venvs.load)
            assert set(venvs) == set(os.listdir(folder)), (
                f"Venvs held: {sorted(venvs)}")
            for name, venv in venvs.items():
                assert venv.python_path.startswith(
                    os.path.join(folder, name)), venv.python_path
    finally:
        venvs_module.get_application_path = old_app_path
        venvs_module.run_command = old_run
        ui.run_on_main(venvs.load)
        shutil.rmtree(tmp, ignore_errors=True)
