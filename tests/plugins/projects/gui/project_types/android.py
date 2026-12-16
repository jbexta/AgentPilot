"""An Android project, with a fake adb, emulator and Gradle wrapper so no
real device or SDK is touched."""
import os
import shlex
import sys
import tempfile
import time
from pathlib import Path

import pyautogui
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QPushButton, QRadioButton

from gui.tests import _load_mirror

pg = _load_mirror('plugins.projects.gui.pages.projects')
fx = _load_mirror('plugins.projects.utils.vcs')

PACKAGE = 'com.zz.app'
DUMP = (
    '<?xml version="1.0"?><hierarchy>'
    '<node text="OK" class="android.widget.Button" resource-id="com.zz:id/ok" '
    'clickable="true" bounds="[0,0][100,50]"/>'
    '<node text="" content-desc="" class="android.view.View" clickable="false" '
    'bounds="[0,0][1,1]"/>'
    '<node text="" content-desc="Menu" class="android.widget.ImageView" '
    'clickable="false" bounds="[10,10][30,30]"/>'
    '</hierarchy>UI hierchary dumped to: /dev/tty'
)


class _FakeAdb:
    """adb's answers for the given serials, recording each call."""

    def __init__(self, png, serials=('emulator-5554', 'R58M123')):
        self.png = png
        self.serials = list(serials)
        self.calls = []
        self.running = True
        self.dump = DUMP

    async def __call__(self, serial, *args):
        self.calls.append((serial, *args))
        if args == ('devices',):
            return ('List of devices attached\n' + ''.join(
                f'{s}\tdevice\n' for s in self.serials)).encode()
        if args[:2] == ('exec-out', 'screencap'):
            return self.png
        if args[:2] == ('exec-out', 'uiautomator'):
            return self.dump.encode()
        if args[:2] == ('shell', 'pidof'):
            if not self.running:
                raise RuntimeError('')
            return b'4321\n'
        return b''

    def inputs(self):
        return [call[2:] for call in self.calls if call[1:3] == ('shell', 'input')]


def _png():
    def make():
        image = QImage(100, 200, QImage.Format_RGB32)
        image.fill(Qt.green)
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.WriteOnly)
        image.save(buffer, 'PNG')
        return bytes(data)
    return make


def _script(folder, name, body):
    path = Path(folder, name)
    path.write_text(f'#!/bin/sh\n{body}\n')
    path.chmod(0o755)
    return str(path)


def _android_app(path, gradle_body):
    (path / 'app').mkdir(exist_ok=True)
    (path / 'app' / 'build.gradle.kts').write_text(
        f'android {{\n  defaultConfig {{\n    applicationId = "{PACKAGE}"\n  }}\n}}\n')
    _script(path, 'gradlew', gradle_body)


def test_android_project(main, ui):
    bin_dir = tempfile.mkdtemp(prefix='zz_sdk_')
    tools = {
        'adb': _script(bin_dir, 'adb', 'echo "ZZ log $*"'),
        'emulator': _script(bin_dir, 'emulator', 'exit 0'),
    }
    fake = _FakeAdb(ui.run_on_main(_png()))

    async def run_tool(program, *args):
        return b'Pixel_7\n' if args == ('-list-avds',) else b''

    try:
        with pg._temp_project(main, ui, 'android') as (page, project_id, path):
            android = sys.modules[type(page.config_widget).__module__]
            with fx._patched(android, adb=fake, run_tool=run_tool,
                             sdk_tool=lambda subdir, name: tools.get(name)):
                _android_steps(main, ui, page, path, fake, tools, android)
    finally:
        fx._remove(bin_dir)


def _android_steps(main, ui, page, path, fake, tools, android):
    view = page.config_widget
    fields, side, bottom = view.widgets
    preview = side.pages['Preview']
    output = bottom.pages['Output'].view
    logcat = bottom.pages['Logcat']

    with ui.feature('Plugins/projects/Project types/Android/view'):
        keys = ui.run_on_main(lambda: [f['key'] for f in fields.schema])
        assert keys == ['working_dir', '_PROJECT_TYPE', 'android_run', 'android_stop'], keys
        tabs = ui.run_on_main(lambda: (
            [side.content.tabText(i) for i in range(side.content.count())],
            [bottom.content.tabText(i) for i in range(bottom.content.count())][-2:]))
        assert tabs == (['Files', 'Preview', 'Context'], ['Logcat', 'Output']), tabs

    def combo_items():
        return [preview.device_combo.itemText(i)
                for i in range(preview.device_combo.count())]

    with ui.feature('Plugins/projects/Project types/Android/devices'):
        ui.click_tab(side.content, 'Preview')
        ui.wait_until(lambda: combo_items() == ['emulator-5554', 'Start emulator: Pixel_7'],
                      message="The emulators weren't listed")
        device_radio = ui.run_on_main(lambda: next(
            r for r in preview.findChildren(QRadioButton) if r.text() == 'Device'))
        ui.click_widget(device_radio)
        ui.wait_until(lambda: combo_items() == ['R58M123'],
                      message="The devices weren't listed")
        ui.click_widget(preview.emulator_radio)
        ui.wait_until(lambda: combo_items()[0] == 'emulator-5554',
                      message="The emulators weren't listed again")
        fake.serials.append('emulator-5560')
        ui.click_widget(ui.run_on_main(lambda: preview.findChildren(
            type(preview.screen).__mro__[0].__mro__[1])[0]) if False else
            _icon_button(ui, preview, 'Refresh devices'))
        ui.wait_until(lambda: 'emulator-5560' in combo_items(),
                      message="Refresh didn't list the new emulator")
        fake.serials.remove('emulator-5560')

    with ui.feature('Plugins/projects/Project types/Android/screen'):
        ui.wait_until(lambda: not preview.screen.frame.isNull(), timeout=10,
                      message="The device's screen wasn't shown")
        expected = ui.run_on_main(lambda: preview.screen.to_device(
            preview.screen.rect().center()))
        assert expected and abs(expected[0] - 50) <= 2 and abs(expected[1] - 100) <= 2
        fake.calls.clear()
        ui.click_widget(preview.screen)
        ui.wait_until(lambda: any(c[0] == 'tap' for c in fake.inputs()),
                      message="A click didn't tap")
        x, y = ui.get_widget_coords(preview.screen)
        height = ui.run_on_main(preview.screen.height)
        ui.move_mouse(x, y - height // 4)
        pyautogui.mouseDown()
        ui.move_mouse(x, y + height // 4, speed=300)
        pyautogui.mouseUp()
        ui.wait_until(lambda: any(c[0] == 'swipe' for c in fake.inputs()),
                      message="A drag didn't swipe")
        ui.press('enter')
        ui.type_text('a')
        ui.wait_until(lambda: ('keyevent', 'KEYCODE_ENTER') in fake.inputs()
                      and ('text', 'a') in fake.inputs(),
                      message="Keys weren't sent to the device")

    with ui.feature('Plugins/projects/Project types/Android/nav buttons'):
        fake.calls.clear()
        for text in ('◁', '○', '□'):
            ui.click_widget(ui.run_on_main(lambda: next(
                b for b in preview.findChildren(QPushButton) if b.text() == text)))
        ui.wait_until(lambda: [c[1] for c in fake.inputs()] == [
            'KEYCODE_BACK', 'KEYCODE_HOME', 'KEYCODE_APP_SWITCH'],
            message=f"The nav buttons sent {fake.inputs()}")

    with ui.feature('Plugins/projects/Project types/Android/tap()'):
        fake.calls.clear()
        _call(ui, preview.tap, 12, 34)
        assert fake.calls == [('emulator-5554', 'shell', 'input', 'tap', '12', '34')]

    with ui.feature('Plugins/projects/Project types/Android/swipe()'):
        fake.calls.clear()
        _call(ui, preview.swipe, 1, 2, 3, 4)
        _call(ui, preview.swipe, 1, 2, 3, 4, 900)
        assert fake.inputs() == [('swipe', '1', '2', '3', '4', '300'),
                                 ('swipe', '1', '2', '3', '4', '900')]

    with ui.feature('Plugins/projects/Project types/Android/type_text()'):
        fake.calls.clear()
        _call(ui, preview.type_text, "it's here")
        assert fake.inputs() == [('text', shlex.quote("it's%shere"))]

    with ui.feature('Plugins/projects/Project types/Android/press_key()'):
        fake.calls.clear()
        for key in ('back', 'home', 'recents', 'enter', 'delete', 'KEYCODE_VOLUME_UP'):
            _call(ui, preview.press_key, key)
        assert [c[1] for c in fake.inputs()] == [
            'KEYCODE_BACK', 'KEYCODE_HOME', 'KEYCODE_APP_SWITCH', 'KEYCODE_ENTER',
            'KEYCODE_DEL', 'KEYCODE_VOLUME_UP']

    with ui.feature('Plugins/projects/Project types/Android/dump_ui()'):
        assert _call(ui, preview.dump_ui) == (
            '"OK" Button #ok at (50, 25) clickable\n"Menu" ImageView at (20, 20)')
        fake.dump = '<hierarchy><node text="" clickable="false" bounds="[0,0][1,1]"/></hierarchy>'
        assert _call(ui, preview.dump_ui) == 'No elements on screen'

    with ui.feature('Plugins/projects/Project types/Android/start emulator'):
        pg._choose_combo_row(ui, preview.device_combo, 'Start emulator: Pixel_7')
        ui.wait_until(lambda: preview.status == 'Starting Pixel_7...',
                      message="Choosing the emulator didn't start it")
        fake.serials.append('emulator-5556')
        ui.wait_until(lambda: preview.serial() == 'emulator-5556', timeout=10,
                      message="The started emulator wasn't selected")

    with ui.feature('Plugins/projects/Project types/Android/run'):
        _android_app(path, 'echo "ZZ building on $ANDROID_SERIAL"\nexit 1')
        ui.click_tab(bottom.content, 'Chat')
        fake.calls.clear()
        ui.click_widget(fields.android_run_wgt)
        ui.wait_until(lambda: output.toPlainText().endswith('Exited with 1'), timeout=10,
                      message="Gradle's exit wasn't printed")
        text = ui.run_on_main(output.toPlainText)
        assert f'$ {path}/gradlew installDebug' in text, text
        assert 'ZZ building on emulator-5556' in text, text
        assert ui.run_on_main(lambda: bottom.content.currentWidget()) is bottom.pages['Output']
        assert not any('monkey' in c for c in fake.calls), "A failed build launched the app"

    with ui.feature('Plugins/projects/Project types/Android/gradle already running'):
        _android_app(path, 'sleep 2\nexit 1')
        ui.click_widget(fields.android_run_wgt)
        ui.wait_until(lambda: bottom.pages['Output'].busy, message="Gradle didn't start")
        ui.click_widget(fields.android_run_wgt)
        ui.wait_until(lambda: 'Gradle is already running' in output.toPlainText(),
                      message="A second run didn't say Gradle is running")
        ui.wait_until(lambda: not bottom.pages['Output'].busy, timeout=10,
                      message="Gradle didn't finish")

    with ui.feature('Plugins/projects/Project types/Android/run launches the app'):
        _android_app(path, 'echo built\nexit 0')
        ui.click_tab(side.content, 'Files')
        fake.calls.clear()
        ui.click_widget(fields.android_run_wgt)
        ui.wait_until(lambda: any('monkey' in c for c in fake.calls), timeout=10,
                      message="The app wasn't launched")
        assert ('emulator-5556', 'shell', 'monkey', '-p', PACKAGE, '-c',
                'android.intent.category.LAUNCHER', '1') in fake.calls
        ui.wait_until(lambda: side.content.currentWidget() is preview,
                      message="The Preview wasn't shown")
        ui.wait_until(lambda: f'ZZ log -s emulator-5556 logcat -v time --pid 4321'
                      in logcat.view.toPlainText(), timeout=10,
                      message="Logcat didn't follow the app")

    with ui.feature('Plugins/projects/Project types/Android/stop'):
        fake.calls.clear()
        ui.click_widget(fields.android_stop_wgt)
        ui.wait_until(lambda: ('emulator-5556', 'shell', 'am', 'force-stop', PACKAGE)
                      in fake.calls, message="Stop didn't force-stop the app")

    with ui.feature('Plugins/projects/Project types/Android/logcat'):
        ui.click_tab(bottom.content, 'Logcat')
        ui.click_widget(logcat.app_only)
        ui.wait_until(lambda: 'ZZ log -s emulator-5556 logcat -v time' in
                      logcat.view.toPlainText().splitlines()[-1],
                      message="Logcat didn't follow the whole log")
        assert '--pid' not in ui.run_on_main(logcat.view.toPlainText).splitlines()[-1]
        fake.running = False
        ui.click_widget(logcat.app_only)
        ui.wait_until(lambda: logcat.view.toPlainText().endswith('The app is not running'),
                      message="Logcat didn't say the app isn't running")
        fake.running = True

    with ui.feature('Plugins/projects/Project types/Android/clear logcat'):
        fake.calls.clear()
        ui.click_widget(_icon_button(ui, logcat, 'Clear the log'))
        ui.wait_until(lambda: ('emulator-5556', 'logcat', '-c') in fake.calls,
                      message="Clear didn't clear the device's log")
        assert ui.run_on_main(logcat.view.toPlainText) == ''

    with ui.feature('Plugins/projects/Project types/Android/no device'):
        ui.click_tab(side.content, 'Preview')
        fake.serials.clear()
        tools.pop('emulator')
        ui.click_widget(_icon_button(ui, preview, 'Refresh devices'))
        ui.wait_until(lambda: preview.screen.text().startswith('emulator not found'),
                      timeout=5, message="No emulator wasn't explained")
        try:
            fx._run(preview.adb('shell', 'ls'))
            raise AssertionError("A device action ran without a device")
        except RuntimeError as e:
            assert str(e) == 'No Android device connected'
        ui.click_tab(bottom.content, 'Logcat')
        ui.click_widget(logcat.app_only)
        ui.wait_until(lambda: logcat.view.toPlainText().endswith('No Android device connected'),
                      message="Logcat didn't say there's no device")
        with fx._patched(android, adb=_real_adb(android)):
            tools.pop('adb')
            ui.click_widget(_icon_button(ui, preview, 'Refresh devices'))
            ui.wait_until(lambda: preview.screen.text().startswith('adb not found'),
                          timeout=5, message="No adb wasn't explained")
        ui.click_tab(side.content, 'Files')

    with ui.feature('Plugins/projects/Project types/Android/run without a path'):
        with pg._temp_project(main, ui, 'android', path=path / 'missing',
                              name='ZZ_temp_project_2') as (page2, _, _):
            view2 = page2.config_widget
            ui.click_widget(view2.widgets[0].android_run_wgt)
            ui.wait_until(lambda: view2.widgets[2].pages['Output'].view.toPlainText()
                          .endswith('Set a project path first'),
                          message="Running without a folder didn't say so")


def _real_adb(android):
    """``adb`` as the module defines it, before the patch."""
    async def adb(serial, *args):
        program = android.sdk_tool('platform-tools', 'adb')
        if not program:
            raise RuntimeError(
                'adb not found, install the Android SDK platform-tools '
                'or set ANDROID_HOME')
        raise AssertionError('adb was found')
    return adb


def _icon_button(ui, widget, tooltip):
    from gui.gui_utils.icon_button import IconButton
    return ui.run_on_main(lambda: next(
        b for b in widget.findChildren(IconButton) if b.toolTip() == tooltip))


def _call(ui, slot, *args):
    """Call an async slot on the app's loop and return its result."""
    async def call():
        return await slot(*args)
    return fx._run(call())


def test_android_helpers(main, ui):
    from plugins.projects.gui.project_types import android
    folder = Path(tempfile.mkdtemp())
    try:
        with ui.feature('Plugins/projects/Project types/Android/app_package()'):
            assert android.app_package(str(folder)) is None
            (folder / 'app' / 'src' / 'main').mkdir(parents=True)
            (folder / 'app' / 'src' / 'main' / 'AndroidManifest.xml').write_text(
                '<manifest package="com.zz.manifest"/>')
            assert android.app_package(str(folder)) == 'com.zz.manifest'
            (folder / 'app' / 'build.gradle').write_text(
                "android { defaultConfig { applicationId 'com.zz.groovy' } }")
            assert android.app_package(str(folder)) == 'com.zz.groovy'
            (folder / 'app' / 'build.gradle').write_text('android {}')
            (folder / 'app' / 'build.gradle.kts').write_text(
                'applicationId = "com.zz.kts"')
            assert android.app_package(str(folder)) == 'com.zz.kts'

        with ui.feature('Plugins/projects/Project types/Android/sdk_tool()'):
            sdk = folder / 'sdk'
            _script(sdk / 'platform-tools' if (sdk / 'platform-tools').mkdir(
                parents=True) is None else sdk, 'zz_tool', 'exit 0')
            saved = {key: os.environ.get(key) for key in ('ANDROID_HOME', 'ANDROID_SDK_ROOT')}
            try:
                for key in saved:
                    os.environ.pop(key, None)
                os.environ['ANDROID_SDK_ROOT'] = str(sdk)
                assert android.sdk_tool('platform-tools', 'zz_tool') == str(
                    sdk / 'platform-tools' / 'zz_tool')
                assert android.sdk_tool('platform-tools', 'zz_missing_tool') is None
                os.environ['ANDROID_HOME'] = str(folder)
                assert android.sdk_tool('platform-tools', 'zz_tool') == str(
                    sdk / 'platform-tools' / 'zz_tool'), "ANDROID_SDK_ROOT wasn't tried"
                assert android.sdk_tool('zz', 'sh') == '/bin/sh' or \
                    android.sdk_tool('zz', 'sh').endswith('/sh'), "The PATH wasn't tried"
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
    finally:
        fx._remove(folder)
        time.sleep(0)
