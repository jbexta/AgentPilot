import asyncio
import math
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

import qasync
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QFrame, QLabel, QProgressBar, QScrollArea, QToolTip, QWidget

from gui.gui_utils import style
from gui.gui_utils.helpers import clear_layout
from gui.gui_utils.icon_button import IconButton
from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout
from gui.widgets.config_widget import ConfigWidget
from plugins.workflows.members.base import USAGE_DAYS, acp_agents
from utils import sql
from utils.helpers import set_module_type

SERIES_COLORS = ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181']
OTHER_COLOR = '#6b6b68'
CACHE_SECS = 60


def fmt_tokens(n):
    for size, suffix in ((1e9, 'B'), (1e6, 'M'), (1e3, 'K')):
        if n >= size:
            return f'{n / size:.1f}{suffix}'
    return str(n)


def fmt_until(unix):
    hours, secs = divmod(max(int(unix - time.time()), 0), 3600)
    if hours >= 24:
        return f'resets in {hours // 24}d {hours % 24}h'
    return f'resets in {hours}h {secs // 60}m' if hours else f'resets in {secs // 60}m'


def muted(text):
    label = QLabel(text)
    label.setProperty('class', 'usage-muted')
    return label


def api_model_usage():
    """The usage of API models logged in chats over the last ``USAGE_DAYS``
    days, as a UsageCard's usage dict and token rows."""
    results = sql.get_results("""
        SELECT
            unix,
            COALESCE(json_extract(log, '$.model._model_name'), json_extract(log, '$.model.model_name')),
            context_id,
            json_extract(log, '$.usage.total_tokens'),
            json_extract(log, '$.usage.cost_usd')
        FROM contexts_messages
        WHERE unix >= ?
            AND json_extract(log, '$.model') IS NOT NULL
            AND json_extract(log, '$.usage.total_tokens') IS NOT NULL""",
        (time.time() - USAGE_DAYS * 86400,))
    cost = sum(row[4] or 0 for row in results)
    return {'note': f'${cost:,.2f} in the last {USAGE_DAYS} days'}, [row[:4] for row in results]


def limit_row(limit):
    """A plan limit, as a bar of the percent used and when it resets."""
    used = limit['used']
    detail = f'{used:.0f}% used'
    if limit['resets_at']:
        detail += f" · {fmt_until(limit['resets_at'])}"
    bar = QProgressBar()
    bar.setObjectName('usageBar')
    bar.setTextVisible(False)
    bar.setFixedHeight(8)
    bar.setValue(min(round(used), 100))
    bar.setProperty('level', 'high' if used >= 90 else 'warn' if used >= 70 else 'ok')
    row = QWidget()
    top = CHBoxLayout()
    top.addWidget(QLabel(limit['name']))
    top.addStretch(1)
    top.addWidget(muted(detail))
    layout = CVBoxLayout(row)
    layout.setSpacing(4)
    layout.addLayout(top)
    layout.addWidget(bar)
    return row


class UsageChart(QWidget):
    """Stacked bar chart of the tokens per day, a segment per model."""

    def __init__(self, days, colors, totals):
        super().__init__()
        self.setMouseTracking(True)
        self.setFixedHeight(200)
        self.days, self.colors, self.totals = days, colors, totals

    def _plot_rect(self):
        return QRectF(self.rect()).adjusted(52, 8, -8, -24)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self._plot_rect()
        peak = max(sum(t.values()) for t in self.totals) or 1
        mag = 10 ** math.floor(math.log10(peak / 4))
        step = next(m * mag for m in (1, 2, 5, 10) if m * mag >= peak / 4)
        top = math.ceil(peak / step) * step
        text, grid = QColor(style.TEXT_COLOR), QColor(style.TEXT_COLOR)
        text.setAlphaF(0.6)
        grid.setAlphaF(0.1)

        for i in range(round(top / step) + 1):
            y = rect.bottom() - i * step / top * rect.height()
            painter.setPen(grid)
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            painter.setPen(text)
            painter.drawText(QRectF(0, y - 8, rect.left() - 6, 16),
                             Qt.AlignRight | Qt.AlignVCenter, fmt_tokens(i * step))

        slot = rect.width() / len(self.days)
        for i, (day, totals) in enumerate(zip(self.days, self.totals)):
            if (len(self.days) - 1 - i) % 5 == 0:
                painter.setPen(text)
                painter.drawText(QRectF(rect.left() + i * slot - 30, rect.bottom() + 4, slot + 60, 18),
                                 Qt.AlignHCenter | Qt.AlignTop, f'{day:%d %b}')
            painter.setPen(Qt.NoPen)
            y = rect.bottom()
            for name, color in self.colors.items():
                h = totals[name] / top * rect.height()
                if h > 0:
                    painter.setBrush(QColor(color))
                    painter.drawRoundedRect(
                        QRectF(rect.left() + (i + 0.15) * slot, y - h, slot * 0.7, max(h - 1, 1)), 2, 2)
                    y -= h

    def mouseMoveEvent(self, event):
        rect, pos = self._plot_rect(), event.position()
        if not rect.contains(pos):
            QToolTip.hideText()
            return
        i = min(int((pos.x() - rect.left()) / rect.width() * len(self.days)), len(self.days) - 1)
        totals = self.totals[i]
        QToolTip.showText(event.globalPosition().toPoint(), '\n'.join(
            [f'{self.days[i]:%a %d %b}: {fmt_tokens(sum(totals.values()))}']
            + [f'  {name}: {fmt_tokens(n)}' for name, n in totals.items() if n]), self)


class UsageCard(QFrame):
    """An agent's plan limits and its tokens over the last days."""

    def __init__(self, agent_name, usage, rows):
        super().__init__()
        self.setObjectName('usageCard')
        self.layout = CVBoxLayout(self)
        self.layout.setContentsMargins(18, 14, 18, 16)
        self.layout.setSpacing(12)

        header = CHBoxLayout()
        header.setSpacing(10)
        name = QLabel(agent_name)
        name.setObjectName('usageAgentName')
        header.addWidget(name)
        if usage.get('plan'):
            badge = QLabel(usage['plan'])
            badge.setObjectName('usagePlanBadge')
            header.addWidget(badge)
        header.addStretch(1)
        self.layout.addLayout(header)

        if usage.get('error'):
            error = QLabel(usage['error'])
            error.setObjectName('usageError')
            error.setWordWrap(True)
            error.setTextFormat(Qt.MarkdownText)
            self.layout.addWidget(error)
        if usage.get('note'):
            self.layout.addWidget(muted(usage['note']))
        for limit in usage.get('limits', []):
            self.layout.addWidget(limit_row(limit))
        if rows or not usage.get('error'):
            self._add_tokens(rows)

    def _add_tokens(self, rows):
        since = time.time() - USAGE_DAYS * 86400
        by_day, models, sessions = defaultdict(Counter), Counter(), set()
        for unix, model, session_id, tokens in rows:
            if unix and unix >= since:
                by_day[date.fromtimestamp(unix)][model] += tokens
                models[model] += tokens
                sessions.add(session_id)
        if not models:
            self.layout.addWidget(muted(f'No sessions in the last {USAGE_DAYS} days.'))
            return

        tiles = CHBoxLayout()
        tiles.setSpacing(10)
        for caption, value in (('Tokens', fmt_tokens(models.total())),
                               ('Sessions', f'{len(sessions):,}'),
                               ('Active days', str(len(by_day)))):
            tile = QFrame()
            tile.setObjectName('usageTile')
            value_lbl = QLabel(value)
            value_lbl.setObjectName('usageTileValue')
            layout = CVBoxLayout(tile)
            layout.setContentsMargins(12, 8, 12, 8)
            layout.addWidget(value_lbl)
            layout.addWidget(muted(caption))
            tiles.addWidget(tile, 1)
        self.layout.addLayout(tiles)

        series = [m for m, _ in models.most_common(len(SERIES_COLORS))]
        colors = dict(zip(series, SERIES_COLORS))
        if len(models) > len(series):
            colors['Other'] = OTHER_COLOR
        today = date.today()
        days = [today - timedelta(days=i) for i in reversed(range(USAGE_DAYS))]
        totals = [Counter(dict.fromkeys(colors, 0)) for _ in days]
        for day, day_totals in zip(days, totals):
            for model, tokens in by_day[day].items():
                day_totals[model if model in colors else 'Other'] += tokens

        legend = CHBoxLayout()
        legend.setSpacing(16)
        legend.addWidget(muted(f'Tokens per day, last {USAGE_DAYS} days'))
        legend.addStretch(1)
        for name, color in colors.items():
            tokens = models[name] if name in models else models.total() - sum(models[m] for m in series)
            legend.addWidget(QLabel(f'<span style="color:{color}">●</span> {name} {fmt_tokens(tokens)}'))
        self.layout.addLayout(legend)
        self.layout.addWidget(UsageChart(days, colors, totals))


@set_module_type('Pages')
class Page_Usage(ConfigWidget):
    """The plan limits and token usage of each coding agent."""

    display_name = 'Usage'
    icon_path = ':/resources/icon-lightning.png'
    page_type = 'any'

    def __init__(self, parent):
        super().__init__(parent=parent)
        self.loaded_at = 0

        title = QLabel('Usage')
        title.setObjectName('usageTitle')
        self.status_lbl = muted('')
        self.refresh_btn = IconButton(parent=self, icon_path=':/resources/icon-refresh.png',
                                      tooltip='Refresh', size=24)
        self.refresh_btn.clicked.connect(self.refresh)
        header = CHBoxLayout()
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.status_lbl)
        header.addWidget(self.refresh_btn)

        body = QWidget()
        self.cards_layout = CVBoxLayout(body)
        self.cards_layout.setSpacing(14)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(body)

        self.layout = CVBoxLayout(self)
        self.layout.setContentsMargins(12, 8, 12, 0)
        self.layout.setSpacing(10)
        self.layout.addLayout(header)
        self.layout.addWidget(scroll)

    def load(self):
        if time.time() - self.loaded_at > CACHE_SECS:
            self.refresh()

    @qasync.asyncSlot()
    async def refresh(self):
        if not self.refresh_btn.isEnabled():
            return
        self.refresh_btn.setEnabled(False)
        self.status_lbl.setText('Loading…')
        try:
            agents = acp_agents()
            results = await asyncio.gather(
                *(asyncio.gather(cls.get_usage(), asyncio.to_thread(cls.read_tokens))
                  for cls in agents.values()),
                return_exceptions=True)
            clear_layout(self.cards_layout)
            for name, result in zip(agents, results):
                if isinstance(result, Exception):  # one agent failing mustn't hide the others
                    result = {'error': f"Couldn't get the usage: {result}"}, []
                usage, rows = result
                if usage is not None:
                    self.cards_layout.addWidget(UsageCard(name, usage, rows))
            usage, rows = api_model_usage()
            if rows:
                self.cards_layout.addWidget(UsageCard('API models', usage, rows))
            self.cards_layout.addStretch(1)
            self.loaded_at = time.time()
            self.status_lbl.setText(f'Updated {datetime.now():%H:%M:%S}')
        finally:
            self.refresh_btn.setEnabled(True)
