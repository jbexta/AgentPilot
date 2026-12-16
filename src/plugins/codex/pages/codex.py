import asyncio
import tomllib
from pathlib import Path

import qasync
from PySide6.QtWidgets import QCheckBox

from gui.widgets.config_tabs import ConfigTabs
from plugins.workflows.widgets.memory_files import MemoryFiles
from utils.helpers import block_signals, display_message, set_module_type

CODEX_HOME = Path.home() / '.codex'


@set_module_type(module_type='Pages')
class Page_Codex_Settings(ConfigTabs):
    display_name = 'Codex'
    page_type = 'settings'

    def __init__(self, parent):
        super().__init__(parent=parent)
        self.pages = {
            'Memory': self.Page_Memory(parent=self),
        }

    class Page_Memory(MemoryFiles):
        """Codex's memory folder, shared by every project."""

        def __init__(self, parent):
            super().__init__(parent=parent, show_tree_buttons=False)
            self.enabled_chk = QCheckBox('Enable Codex memories')
            self.enabled_chk.toggled.connect(self.set_enabled)
            self.layout.insertWidget(0, self.enabled_chk)

        def directory(self):
            return CODEX_HOME / 'memories'

        def notice_text(self):
            return ('Codex writes these files from your past sessions and '
                    'rewrites them when it consolidates, so your edits can '
                    'be changed or dropped. They are shared by every project.')

        def load(self, select=None):
            config = CODEX_HOME / 'config.toml'
            features = tomllib.loads(config.read_text()).get(
                'features', {}) if config.exists() else {}
            with block_signals(self.enabled_chk):
                self.enabled_chk.setChecked(features.get('memories', False))
            super().load(select)

        @qasync.asyncSlot(bool)
        async def set_enabled(self, enabled):
            proc = await asyncio.create_subprocess_exec(
                'codex', 'features', 'enable' if enabled else 'disable',
                'memories',
                stderr=asyncio.subprocess.PIPE,
            )
            _, err = await proc.communicate()
            if proc.returncode:
                display_message(err.decode(), 'Codex memories', icon='Critical')
            self.load()
