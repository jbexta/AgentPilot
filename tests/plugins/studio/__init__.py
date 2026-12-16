"""Helpers shared by the studio plugin's tests. Load them with
``gui.tests._load_mirror('plugins.studio.__init__')``."""
import json
import math
import os
import shutil
import struct
import subprocess
import time
import wave
from contextlib import contextmanager
from unittest import SkipTest

import pyautogui
from PIL import Image
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication, QMenu

from gui.tests import scratch_window
from utils import sql

RECENT_FIELD = 'video_studio_recent_files'


# ---------- media fixtures ----------
def ffmpeg():
    try:
        from utils.media import get_ffmpeg_exe
        exe = get_ffmpeg_exe()
    except Exception:
        exe = shutil.which('ffmpeg')
    if not exe:
        raise SkipTest("ffmpeg isn't available")
    return exe


def make_video(directory, name='clip.mp4', seconds=2, size='160x90',
               audio=False):
    """A test-pattern video at 30fps, with a sine tone when ``audio``."""
    path = os.path.join(directory, name)
    cmd = [ffmpeg(), '-y', '-loglevel', 'error', '-f', 'lavfi',
           '-i', f'testsrc=size={size}:rate=30:duration={seconds}']
    if audio:
        cmd += ['-f', 'lavfi', '-i',
                f'sine=frequency=440:duration={seconds}', '-shortest']
    cmd += ['-pix_fmt', 'yuv420p', path]
    subprocess.run(cmd, check=True, capture_output=True)
    return path


def make_cut_video(directory, name='cut.mp4'):
    """Two seconds of red then two of blue, a single hard cut at 2s."""
    path = os.path.join(directory, name)
    subprocess.run([
        ffmpeg(), '-y', '-loglevel', 'error',
        '-f', 'lavfi', '-i', 'color=c=red:size=160x90:rate=30:duration=2',
        '-f', 'lavfi', '-i', 'color=c=blue:size=160x90:rate=30:duration=2',
        '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0',
        '-pix_fmt', 'yuv420p', path,
    ], check=True, capture_output=True)
    return path


def make_image(directory, name='image.png', size=(64, 48),
               color=(255, 0, 0, 255)):
    path = os.path.join(directory, name)
    Image.new('RGBA', size, color).save(path)
    return path


def make_wav(directory, name='tone.wav', seconds=1.0, rate=8000):
    """A mono 16-bit sine tone, made without ffmpeg."""
    path = os.path.join(directory, name)
    with wave.open(path, 'wb') as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(b''.join(
            struct.pack('<h', int(8000 * math.sin(i / 10)))
            for i in range(int(seconds * rate))))
    return path


# ---------- stand-ins for OS dialogs ----------
class FileDialogs:
    """Stands in for ``QFileDialog`` in a module: each open/save prompt
    answers with the next queued path, ``''`` (cancelled) once they run
    out."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = 0

    def _answer(self, *args, **kwargs):
        self.asked += 1
        return (self.answers.pop(0) if self.answers else ''), ''

    getOpenFileName = getSaveFileName = _answer


@contextmanager
def patched(owner, name, value):
    """Set ``owner.name`` to ``value``, restoring it afterwards."""
    old = getattr(owner, name)
    setattr(owner, name, value)
    try:
        yield value
    finally:
        setattr(owner, name, old)


@contextmanager
def recent_files_kept():
    """Restore the video studio's recent files setting afterwards."""
    old = sql.get_scalar("SELECT value FROM settings WHERE field = ?",
                         (RECENT_FIELD,))
    try:
        yield
    finally:
        if old is None:
            sql.execute("DELETE FROM settings WHERE field = ?", (RECENT_FIELD,))
        else:
            sql.execute("UPDATE settings SET value = ? WHERE field = ?",
                        (old, RECENT_FIELD))


class ColorPicker:
    """Stands in for ``QColorDialog``: each prompt answers with the next
    queued colour, an invalid one (cancelled) once they run out."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = 0

    def getColor(self, *args, **kwargs):
        from PySide6.QtGui import QColor
        self.asked += 1
        return self.answers.pop(0) if self.answers else QColor()


def clear_notifications(main, ui):
    manager = main.notification_manager
    ui.run_on_main(lambda: [manager.remove_notification(n)
                            for n in list(manager.notifications)])


def wait_notified(main, ui, text, timeout=5):
    """Wait for a notification containing ``text``."""
    manager = main.notification_manager
    ui.wait_until(lambda: any(text in n.label.text()
                              for n in manager.notifications),
                  timeout=timeout, message=f"No {text!r} notification")


def set_recent_files(paths):
    sql.execute("DELETE FROM settings WHERE field = ?", (RECENT_FIELD,))
    sql.execute("INSERT INTO settings (field, value) VALUES (?, ?)",
                (RECENT_FIELD, json.dumps(paths)))


def recent_files():
    value = sql.get_scalar("SELECT value FROM settings WHERE field = ?",
                           (RECENT_FIELD,), load_json=True)
    return value or []


# ---------- windows and pages ----------
@contextmanager
def studio_window(main, ui, build):
    """``scratch_window``, grown to most of the screen."""
    with scratch_window(main, build) as widget:
        def grow():
            window = widget.window()
            screen = window.screen().availableGeometry()
            window.resize(int(screen.width() * 0.8),
                          int(screen.height() * 0.8))
            window.move(screen.center() - window.rect().center())
            window.raise_()
            window.activateWindow()
        ui.run_on_main(grow)
        time.sleep(0.5)
        yield widget


def videos_page(main, ui):
    """Open the Videos page (a settings sub-page unless pinned)."""
    pages = main.main_pages
    container = pages
    if 'videos' not in pages.pages:
        container = pages.pages['settings']
        if ui.run_on_main(
                lambda: pages.content.currentWidget() is not container):
            ui.click_widget(pages.settings_sidebar.page_buttons['settings'])
            ui.wait_until(
                lambda: pages.content.currentWidget() is container,
                message="The Settings page didn't open")
    page = container.pages['videos']
    if ui.run_on_main(lambda: container.content.currentWidget() is not page):
        ui.click_widget(container.settings_sidebar.page_buttons['videos'])
    ui.wait_until(page.isVisible, message="The Videos page didn't open")
    return page


# ---------- menus ----------
def open_menubar(ui, custom_menu, title):
    """Click ``title`` in a CustomMenu's menu bar."""
    bar = custom_menu.inner_widget

    def coords():
        action = next(a for a in bar.actions() if a.text() == title)
        point = bar.mapToGlobal(bar.actionGeometry(action).center())
        return point.x(), point.y()
    ui.click_coords(*ui.run_on_main(coords))


def _popup_action_coords(text):
    popup = QApplication.activePopupWidget()
    if not isinstance(popup, QMenu):
        return None
    action = next((a for a in popup.actions()
                   if a.text() == text and a.isVisible()), None)
    if action is None:
        return None
    point = popup.mapToGlobal(popup.actionGeometry(action).center())
    return point.x(), point.y()


def choose(ui, *texts):
    """Click through ``texts`` in the open popup menu and its submenus."""
    for text in texts:
        ui.click_coords(*ui.wait_until(
            lambda: _popup_action_coords(text),
            message=f"No menu action {text!r} opened"))


def hover(ui, text):
    """Hover ``text`` in the open popup menu, opening its submenu."""
    ui.move_mouse(*ui.wait_until(
        lambda: _popup_action_coords(text),
        message=f"No menu action {text!r} opened"))
    time.sleep(0.5)


def menu(ui, custom_menu, *path):
    open_menubar(ui, custom_menu, path[0])
    choose(ui, *path[1:])


def popup_actions(ui, with_text=None):
    """``{text: enabled}`` of the open popup menu, waiting for one that
    has ``with_text`` if given."""
    def actions():
        popup = QApplication.activePopupWidget()
        if not isinstance(popup, QMenu):
            return None
        found = {a.text(): a.isEnabled() for a in popup.actions()
                 if a.text() and a.isVisible()}
        if with_text is not None and with_text not in found:
            return None
        return found or None
    return ui.wait_until(actions, message="No popup menu opened")


# ---------- mouse ----------
def drag(ui, start, end, keys=(), steps=12):
    """Press at ``start``, move to ``end`` in steps and release, holding
    ``keys``."""
    ui.move_mouse(*start)
    for key in keys:
        pyautogui.keyDown(key)
    try:
        pyautogui.mouseDown(*start)
        time.sleep(0.15)
        (x0, y0), (x1, y1) = start, end
        for i in range(1, steps + 1):
            pyautogui.moveTo(x0 + (x1 - x0) * i / steps,
                             y0 + (y1 - y0) * i / steps)
            time.sleep(0.03)
        time.sleep(0.1)
        pyautogui.mouseUp(*end)
    finally:
        for key in reversed(keys):
            pyautogui.keyUp(key)
    time.sleep(0.4)


def ctrl_click(ui, x, y):
    ui.move_mouse(x, y)
    pyautogui.keyDown('ctrl')
    try:
        pyautogui.click(x, y)
    finally:
        pyautogui.keyUp('ctrl')
    time.sleep(0.3)


def ctrl_wheel(ui, x, y, clicks):
    ui.move_mouse(x, y)
    pyautogui.keyDown('ctrl')
    try:
        pyautogui.scroll(clicks, x=x, y=y)
    finally:
        pyautogui.keyUp('ctrl')
    time.sleep(0.3)


def right_click(ui, x, y):
    ui.move_mouse(x, y)
    pyautogui.rightClick(x, y)
    time.sleep(0.3)


def view_coords(view, x, y):
    """Global coordinates of scene point ``(x, y)`` in a QGraphicsView.
    Call on the main thread."""
    point = view.viewport().mapToGlobal(view.mapFromScene(QPointF(x, y)))
    return point.x(), point.y()


def pick_combo(ui, combo, text):
    """Pick ``text`` from a plain QComboBox's popup list."""
    ui.click_widget(combo)
    view = ui.run_on_main(combo.view)
    ui.wait_until(view.isVisible, message="The combo's list didn't open")

    def coords():
        row = combo.findText(text)
        assert row >= 0, f"{text!r} isn't in the combo"
        center = view.visualRect(view.model().index(row, 0)).center()
        point = view.viewport().mapToGlobal(center)
        return point.x(), point.y()
    ui.click_coords(*ui.run_on_main(coords))
    ui.wait_until(lambda: combo.currentText() == text,
                  message=f"Picking {text!r} didn't select it")


def pick_field_combo(ui, combo, text):
    """Pick ``text`` from a Combo field (its filter popup)."""
    ui.click_widget(combo)
    ui.wait_until(lambda: combo._filter_popup.isVisible(),
                  message="Clicking the combo didn't open its popup")

    def coords():
        view = combo._filter_popup.list_view
        model = view.model()
        row = next(r for r in range(model.rowCount())
                   if model.index(r, 0).data() == text)
        center = view.visualRect(model.index(row, 0)).center()
        point = view.viewport().mapToGlobal(center)
        return point.x(), point.y()
    ui.click_coords(*ui.run_on_main(coords))


def replace_text(ui, widget, text):
    """Select all of ``widget``'s text and type ``text`` over it."""
    ui.click_widget(widget)
    ui.hotkey('ctrl', 'a')
    if text:
        ui.type_text(text)
    else:
        ui.press('delete')
    time.sleep(0.2)
