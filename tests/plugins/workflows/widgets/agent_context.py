import json
import shutil
import tempfile
from pathlib import Path
from unittest import SkipTest

from PySide6.QtWidgets import QMessageBox

from gui import system
from gui.demo import post_to_main
from gui.tests import _load_mirror, scratch_window
from utils import sql

_wf = _load_mirror('plugins.workflows.widgets.workflow_settings')
FEATURE = 'Plugins/workflows/Member settings/Agent context'
PROMPT_BLOCK = 'zz_ctx_prompt'


def _context_widget(main, directory):
    """A scratch window holding an AgentContext of ``directory()``."""
    from plugins.workflows.widgets.agent_context import AgentContext

    def build(window):
        widget = AgentContext(window, directory, 'context')
        widget.load_config({})
        widget.build_schema()
        widget.load()
        return widget
    return scratch_window(main, build)


def _checked(widget):
    return [key for key in widget.files if getattr(widget, f'{key}_wgt').get_value()]


def test_agent_context(main, ui):
    folder = Path(tempfile.mkdtemp())
    state = {'dir': str(folder)}
    try:
        with _context_widget(main, lambda: state['dir']) as widget:
            if not widget.files:
                raise SkipTest("No coding agent with context files is loaded")
            first_key = next(iter(widget.files))

            def path(key):
                return folder / widget.files[key]

            with ui.feature(f'{FEATURE}/defaults'):
                assert ui.run_on_main(lambda: _checked(widget)) == widget.default_keys
                hidden = ui.run_on_main(lambda: [
                    k for k in widget.files
                    if not getattr(widget, f'open_{k}_wgt').isVisible()])
                assert hidden == list(widget.files), "Open buttons show without files"
                assert not ui.run_on_main(widget.write_btn_wgt.isVisible), (
                    "Write shows while auto-write is on")

            with ui.feature(f'{FEATURE}/auto-write'):
                _wf._type(ui, widget.text_wgt.widget, 'zz context')
                ui.wait_until(lambda: path(first_key).is_file()
                              and path(first_key).read_text() == 'zz context',
                              timeout=5, message="Typing didn't write the context file")
                ui.wait_until(getattr(widget, f'open_{first_key}_wgt').isVisible,
                              message="The written file has no open button")

            with ui.feature(f'{FEATURE}/uncheck deletes'):
                box = getattr(widget, f'{first_key}_wgt')
                ui.click_widget(box)
                ui.confirm(QMessageBox.No)
                assert path(first_key).is_file(), "No deleted the file"
                ui.click_widget(box)
                ui.wait_until(lambda: box.get_value(), message="Re-checking didn't check it")
                ui.click_widget(box)
                ui.confirm(QMessageBox.Yes)
                ui.wait_until(lambda: not path(first_key).exists(),
                              message="Yes didn't delete the file")
                ui.click_widget(box)
                ui.wait_until(lambda: path(first_key).is_file(), timeout=5,
                              message="Checking the file again didn't write it")

            with ui.feature(f'{FEATURE}/write'):
                ui.click_widget(widget.auto_write_wgt)
                ui.wait_until(widget.write_btn_wgt.isVisible,
                              message="Turning auto-write off didn't show Write")
                _wf._type(ui, widget.text_wgt.widget, 'zz written')
                ui.click_widget(widget.write_btn_wgt)
                ui.wait_until(lambda: path(first_key).read_text() == 'zz written', timeout=5,
                              message="Write didn't write the text")
                ui.wait_until(lambda: _wf._notified(main, 'Wrote'),
                              message="Write didn't say where it wrote")
                _wf._type(ui, widget.text_wgt.widget, '{% if %}')
                ui.click_widget(widget.write_btn_wgt)
                ui.wait_until(lambda: _wf._notified(main, 'Nothing was written'),
                              message="A broken template didn't say nothing was written")
                assert path(first_key).read_text() == 'zz written'
                ui.click_widget(widget.auto_write_wgt)

            with ui.feature(f'{FEATURE}/expensive template'):
                sql.execute("INSERT INTO blocks (name, config) VALUES (?, ?)",
                            (PROMPT_BLOCK, json.dumps({'_TYPE': 'prompt', 'data': 'hi'})))
                ui.run_on_main(system.manager.blocks.load)
                _wf._type(ui, widget.text_wgt.widget, '{{ ' + PROMPT_BLOCK + ' }}')
                ui.wait_until(lambda: _wf._notified(main, 'Auto-write is off'), timeout=5,
                              message="A template using a prompt block didn't pause auto-write")
                assert ui.run_on_main(lambda: not widget.auto_write_wgt.isEnabled()
                                      and widget.write_btn_wgt.isVisible())
                assert path(first_key).read_text() != '{{ ' + PROMPT_BLOCK + ' }}'

            with ui.feature(f'{FEATURE}/conflicts'):
                key = next((k for k in widget.files if widget.subdirs[k]), None)
                if key is None:
                    raise AssertionError("No context file is also read from a subdir")
                conflict = Path(tempfile.mkdtemp())
                (conflict / widget.files[key]).write_text('first copy')
                (conflict / widget.subdirs[key][0]).mkdir()
                (conflict / widget.subdirs[key][0] / widget.files[key]).write_text('second copy')
                state['dir'] = str(conflict)
                try:
                    post_to_main(widget.load)
                    box = ui.wait_for_modal(QMessageBox)
                    text = ui.run_on_main(box.text)
                    assert 'Multiple copies' in text, f"The conflict warning says {text!r}"
                    ui.confirm(QMessageBox.Ok)
                    ui.wait_until(widget.write_btn_wgt.isVisible,
                                  message="A conflict didn't pause auto-write")
                    _wf._type(ui, widget.text_wgt.widget, 'zz resolved')
                    assert (conflict / widget.files[key]).read_text() == 'first copy', (
                        "Auto-write wrote while paused by a conflict")
                    ui.click_widget(widget.write_btn_wgt)
                    ui.wait_until(lambda: (conflict / widget.files[key]).read_text() == 'zz resolved',
                                  timeout=5, message="Write didn't overwrite the first copy")
                finally:
                    state['dir'] = str(folder)
                    shutil.rmtree(conflict, ignore_errors=True)
    finally:
        sql.execute("DELETE FROM blocks WHERE name = ?", (PROMPT_BLOCK,))
        ui.run_on_main(system.manager.blocks.load)
        shutil.rmtree(folder, ignore_errors=True)


def test_agent_context_without_directory(main, ui):
    with _context_widget(main, lambda: '') as widget:
        with ui.feature(f'{FEATURE}/no directory'):
            assert not ui.run_on_main(widget.isEnabled), (
                "The context editor is enabled without a directory")
