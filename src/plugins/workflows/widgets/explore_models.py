import asyncio
import re
import sys

import aiohttp
import qasync
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QFrame, QLabel, QLineEdit, QProgressBar, QPushButton,
    QScrollArea, QWidget,
)

from gui import system
from gui.gui_utils.helpers import colorize_pixmap
from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout
from plugins.workflows.utils import ollama
from utils.helpers import set_module_type

HF_API = 'https://huggingface.co/api/models'
KIND_PIPELINES = {
    'CHAT': ('text-generation',),
    'EMBEDDING': ('feature-extraction', 'sentence-similarity'),
}
QUANT_RE = re.compile(r'[-_.]((?:UD-)?(?:I?Q\d[A-Z0-9_]*|BF16|F16|F32|MXFP4[A-Z0-9_]*))\.gguf$', re.IGNORECASE)
RESULT_LIMIT = 24
FITS = (
    ('gpu', 'Runs on your GPU'),
    ('cpu', 'Runs on CPU, slower'),
    ('none', 'Too large for this machine'),
)
OVERHEAD = 1.2  # context cache and runtime buffers on top of the weights


def fit(size, memory):
    """0 if a model of `size` bytes fits in GPU memory, 1 if it fits with system RAM, else 2."""
    gpu, ram = memory
    need = size * OVERHEAD
    return 0 if need <= gpu else 1 if need <= gpu + ram else 2


def human(n, base=1000):
    for unit in ('', 'K', 'M', 'B'):
        if n < base:
            break
        n /= base
    return f'{n:.3g}{unit}'


def progress_bar():
    bar = QProgressBar()
    bar.setObjectName('newItemProgress')
    bar.setTextVisible(False)
    bar.setFixedHeight(4)
    bar.hide()
    return bar


async def search_repos(session, query, kind):
    async def search(pipeline):
        params = [
            ('filter', 'gguf'), ('pipeline_tag', pipeline), ('search', query),
            ('sort', 'downloads'), ('direction', '-1'), ('limit', str(RESULT_LIMIT)),
            ('expand[]', 'downloads'), ('expand[]', 'gguf'),
        ]
        async with session.get(HF_API, params=params) as resp:
            resp.raise_for_status()
            return await resp.json()

    results = await asyncio.gather(*map(search, KIND_PIPELINES[kind]))
    repos = [repo for result in results for repo in result]
    return sorted(repos, key=lambda r: -r.get('downloads', 0))[:RESULT_LIMIT]


async def repo_quants(session, repo_id):
    """Return the (quant, size) of each single-file GGUF in a repo, smallest first."""
    async with session.get(f'{HF_API}/{repo_id}/tree/main') as resp:
        if resp.status != 200:
            return []
        files = await resp.json()
    quants = {}
    for f in files:
        path = f['path']
        match = QUANT_RE.search(path)
        if f['type'] == 'file' and match and 'mmproj' not in path.lower() and '-of-' not in path:
            quants[match.group(1).upper()] = f['size']
    return sorted(quants.items(), key=lambda q: q[1])


@set_module_type(module_type='Widgets')
class ExploreModels(QWidget):
    """Searches Hugging Face for GGUF models of one kind and pulls them into
    Ollama, installing or launching Ollama first if it needs to."""

    def __init__(self, parent, kind):
        super().__init__(parent=parent)
        self.parent = parent
        self.kind = kind
        self.setObjectName('exploreModels')
        self.installed = set()
        self.searched = False
        self.search_id = 0
        self.memory = None

        title = QLabel('Explore models')
        title.setObjectName('newItemTitle')
        detail = QLabel('Download open-weight models from Hugging Face and run them on this machine with Ollama.')
        detail.setObjectName('dialogDetail')
        detail.setWordWrap(True)
        self.memory_lbl = QLabel()
        self.memory_lbl.setObjectName('dialogDetail')
        self.memory_lbl.setWordWrap(True)
        heading = CVBoxLayout()
        heading.setSpacing(4)
        heading.addWidget(title)
        heading.addWidget(detail)
        heading.addWidget(self.memory_lbl)

        self.banner = QFrame()
        self.banner.setObjectName('exploreBanner')
        self.banner_lbl = QLabel()
        self.banner_lbl.setWordWrap(True)
        self.banner_btn = QPushButton()
        self.banner_btn.setProperty('class', 'dialog-button')
        self.banner_btn.setProperty('primary', True)
        self.banner_btn.clicked.connect(self.on_banner_clicked)
        self.banner_progress = progress_bar()
        banner_row = CHBoxLayout()
        banner_row.setSpacing(12)
        banner_row.addWidget(self.banner_lbl, 1)
        banner_row.addWidget(self.banner_btn)
        banner_layout = CVBoxLayout(self.banner)
        banner_layout.setContentsMargins(14, 12, 14, 12)
        banner_layout.setSpacing(8)
        banner_layout.addLayout(banner_row)
        banner_layout.addWidget(self.banner_progress)
        self.banner.hide()

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText('Search models, e.g. qwen, gemma, embed')
        self.search_edit.addAction(
            QIcon(colorize_pixmap(QPixmap(':/resources/icon-search.png'))),
            QLineEdit.LeadingPosition,
        )
        self.search_edit.returnPressed.connect(self.search)

        self.status_lbl = QLabel()
        self.status_lbl.setObjectName('newItemStatus')

        self.cards = QWidget()
        self.cards_layout = CVBoxLayout(self.cards)
        self.cards_layout.setSpacing(8)
        self.cards_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(self.cards)

        self.layout = CVBoxLayout(self)
        self.layout.setContentsMargins(24, 20, 24, 20)
        self.layout.setSpacing(12)
        self.layout.addLayout(heading)
        self.layout.addWidget(self.banner)
        self.layout.addWidget(self.search_edit)
        self.layout.addWidget(self.status_lbl)
        self.layout.addWidget(scroll, 1)

    @qasync.asyncSlot()
    async def refresh(self):
        running = await ollama.is_running()
        if running:
            self.installed = {name.removeprefix('hf.co/').lower() for name, _ in await ollama.list_models()}
        elif ollama.find_binary():
            self.show_banner("Ollama isn't running.", 'Launch Ollama')
        else:
            self.show_banner('Ollama is needed to run local models.', 'Install Ollama')
        self.banner.setVisible(not running)
        self.cards.setEnabled(running)
        for card in self.cards.findChildren(ModelCard):
            card.refresh()
        if not self.searched:
            await self.search()

    async def load_memory(self):
        self.memory = await ollama.memory()
        gpu, ram = self.memory
        gpu_max, total_max = gpu / OVERHEAD / 1e9, (gpu + ram) / OVERHEAD / 1e9
        if not gpu:
            text = f'No supported GPU found, so models run on CPU. Models up to {total_max:.1f} GB fit in memory.'
        elif not ram:
            text = f'Models up to {gpu_max:.1f} GB fit in memory.'
        else:
            text = f'Models up to {gpu_max:.1f} GB run on your GPU, and up to {total_max:.1f} GB on CPU.'
        self.memory_lbl.setText(text)

    def show_banner(self, text, button_text):
        self.banner_lbl.setText(text)
        self.banner_btn.setText(button_text)

    @qasync.asyncSlot()
    async def on_banner_clicked(self):
        self.banner_btn.setEnabled(False)
        try:
            if ollama.find_binary():
                self.banner_lbl.setText('Starting Ollama…')
                ollama.launch()
                await ollama.wait_until(ollama.is_running, timeout=30)
            else:
                await self.install()
        except (aiohttp.ClientError, RuntimeError, OSError) as e:
            self.banner_lbl.setText(str(e))
            return
        finally:
            self.banner_btn.setEnabled(True)
            self.banner_progress.hide()
        await self.refresh()

    async def install(self):
        self.banner_lbl.setText('Downloading Ollama…')
        self.banner_progress.setValue(0)
        self.banner_progress.show()
        async for fraction in ollama.install():
            self.banner_progress.setValue(int(fraction * 100))
        if sys.platform == 'linux':
            return

        async def is_installed():
            return ollama.find_binary() is not None

        self.banner_progress.hide()
        self.banner_lbl.setText('Finish the Ollama installer, then come back here.')
        await ollama.wait_until(is_installed, timeout=600, interval=2)

    @qasync.asyncSlot()
    async def search(self):
        self.searched = True
        self.search_id += 1
        search_id = self.search_id
        self.status_lbl.setText('Searching…')
        if self.memory is None:
            await self.load_memory()
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
                repos = await search_repos(session, self.search_edit.text().strip(), self.kind)
                quants = await asyncio.gather(*(repo_quants(session, repo['id']) for repo in repos))
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            if search_id == self.search_id:
                self.status_lbl.setText(f"Couldn't reach Hugging Face: {e}")
            return
        if search_id != self.search_id:
            return

        for card in self.cards.findChildren(ModelCard):
            card.deleteLater()
        results = [(repo, repo_quants_) for repo, repo_quants_ in zip(repos, quants) if repo_quants_]
        results.sort(key=lambda r: fit(r[1][0][1], self.memory))
        for repo, repo_quants_ in results:
            self.cards_layout.insertWidget(self.cards_layout.count() - 1, ModelCard(self, repo, repo_quants_))
        self.status_lbl.setText(f'{len(results)} models' if results else 'No models found')

    async def on_model_pulled(self, tag):
        self.installed.add(tag.lower())
        await system.manager.providers['local'].sync_models()
        system.manager.models.load()
        self.parent.on_edited()
        self.parent.load()
        self.parent.explore_action.setChecked(True)


class ModelCard(QFrame):
    def __init__(self, explore, repo, quants):
        super().__init__()
        self.explore = explore
        self.repo_id = repo['id']
        self.pulling = False
        self.setObjectName('exploreModelCard')
        self.setAttribute(Qt.WA_Hover)

        owner, name = self.repo_id.split('/', 1)
        name_lbl = QLabel(name)
        name_lbl.setObjectName('exploreModelName')

        gguf = repo.get('gguf', {})
        facts = [f'by {owner}']
        if gguf.get('total'):
            facts.append(f"{human(gguf['total'])} params")
        if gguf.get('context_length'):
            facts.append(f"{human(gguf['context_length'], 1024)} context")
        facts.append(f"{human(repo.get('downloads', 0))} downloads")
        facts_lbl = QLabel('  ·  '.join(facts))
        facts_lbl.setObjectName('dialogDetail')

        self.fits = [fit(size, explore.memory) for _, size in quants]
        self.quant_combo = QComboBox()
        for quant, size in quants:
            self.quant_combo.addItem(f'{quant}  ·  {size / 1e9:.1f} GB', quant)
        best = min(self.fits)
        candidates = [i for i, f in enumerate(self.fits) if f == best]
        q4 = self.quant_combo.findData('Q4_K_M')
        self.quant_combo.setCurrentIndex(q4 if q4 in candidates else candidates[-1] if best < 2 else 0)
        self.quant_combo.currentIndexChanged.connect(self.refresh)
        self.fit_lbl = QLabel()
        self.fit_lbl.setObjectName('exploreFit')

        self.download_btn = QPushButton()
        self.download_btn.setProperty('class', 'dialog-button')
        self.download_btn.setProperty('primary', True)
        self.download_btn.clicked.connect(self.download)

        self.progress = progress_bar()
        self.status_lbl = QLabel()
        self.status_lbl.setObjectName('newItemStatus')
        self.status_lbl.hide()

        top_row = CHBoxLayout()
        top_row.setSpacing(8)
        top_row.addWidget(name_lbl, 1)
        top_row.addWidget(self.quant_combo)
        top_row.addWidget(self.download_btn)
        self.layout = CVBoxLayout(self)
        self.layout.setContentsMargins(14, 12, 14, 12)
        self.layout.setSpacing(6)
        facts_row = CHBoxLayout()
        facts_row.setSpacing(8)
        facts_row.addWidget(facts_lbl, 1)
        facts_row.addWidget(self.fit_lbl)
        self.layout.addLayout(top_row)
        self.layout.addLayout(facts_row)
        self.layout.addWidget(self.progress)
        self.layout.addWidget(self.status_lbl)
        self.refresh()

    def tag(self):
        return f'{self.repo_id}:{self.quant_combo.currentData()}'

    def refresh(self):
        installed = self.tag().lower() in self.explore.installed
        self.download_btn.setText('Installed' if installed else 'Downloading…' if self.pulling else 'Download')
        self.download_btn.setEnabled(not installed and not self.pulling)
        self.quant_combo.setEnabled(not self.pulling)
        fit_key, fit_text = FITS[self.fits[self.quant_combo.currentIndex()]]
        self.fit_lbl.setText(fit_text)
        self.fit_lbl.setProperty('fit', fit_key)
        self.fit_lbl.style().unpolish(self.fit_lbl)
        self.fit_lbl.style().polish(self.fit_lbl)

    @qasync.asyncSlot()
    async def download(self):
        self.pulling = True
        self.refresh()
        self.progress.setValue(0)
        self.progress.show()
        self.status_lbl.show()
        try:
            async for status, fraction in ollama.pull(f'hf.co/{self.tag()}'):
                self.status_lbl.setText(status.capitalize())
                if fraction is not None:
                    self.progress.setValue(int(fraction * 100))
        except (aiohttp.ClientError, RuntimeError) as e:
            self.status_lbl.setText(str(e))
            return
        else:
            self.status_lbl.hide()
            await self.explore.on_model_pulled(self.tag())
        finally:
            self.pulling = False
            self.progress.hide()
            self.refresh()
