import qasync
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPushButton, QTableWidget, QTableWidgetItem)

from gui import system
from gui.gui_utils.helpers import find_ancestor_tree_item_id
from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout
from gui.widgets.config_db_tree import ConfigDBTree
from gui.widgets.config_fields import ConfigFields
from gui.widgets.config_tabs import ConfigTabs
from gui.widgets.config_widget import ConfigWidget
from plugins.ebay.managers.ebay import PAGE_SIZE, SORTS, TABLE, seconds_left
from utils.helpers import display_message, set_module_type

# heading: item field, '' for the watched star
COLUMNS = {
    '': '',
    'Title': 'title',
    'Price': 'price',
    'Bids': 'bids',
    'Ends in': 'ends',
    'Condition': 'condition',
    'Seller': 'seller',
}


def time_left_text(item):
    left = seconds_left(item)
    if left is None:
        return ''
    if left <= 0:
        return 'ended'
    days, rest = divmod(int(left), 86400)
    hours, rest = divmod(rest, 3600)
    minutes, seconds = divmod(rest, 60)
    if days:
        return f'{days}d {hours}h'
    if hours:
        return f'{hours}h {minutes}m'
    return f'{minutes}m {seconds}s'


def cell_text(item, field):
    if field == 'price':
        return f"{item['price']:,.2f} {item['currency']}"
    if field == 'ends':
        return time_left_text(item)
    if field == 'bids':
        return str(item['bids']) if item['auction'] else 'Buy it now'
    return str(item[field])


@set_module_type('Pages')
class Page_Ebay(ConfigTabs):
    """Search eBay and snipe the auctions worth winning."""

    display_name = 'eBay'
    icon_path = ':/resources/icon-search.png'
    page_type = 'main'

    def __init__(self, parent):
        super().__init__(parent=parent)
        self.pages = {
            'Search': self.Search_Tab(parent=self),
            'Watching': self.Watching_Tab(parent=self),
        }

    class Search_Tab(ConfigWidget):
        def __init__(self, parent):
            super().__init__(parent=parent)

            self.search_box = QLineEdit()
            self.search_box.setPlaceholderText('Search eBay')
            self.search_box.returnPressed.connect(self.run_search)
            self.max_price = QLineEdit()
            self.max_price.setPlaceholderText('Max price')
            self.max_price.setFixedWidth(90)
            self.max_price.returnPressed.connect(self.run_search)
            self.auctions_only = QCheckBox('Auctions only')
            self.auctions_only.setChecked(True)
            self.sort = QComboBox()
            for label, sort in SORTS.items():
                self.sort.addItem(label, sort)
            search_button = QPushButton('Search')
            search_button.clicked.connect(self.run_search)

            self.items = []  # the page shown
            self.watched_ids = set()

            self.results = QTableWidget(0, len(COLUMNS))
            self.results.setHorizontalHeaderLabels(list(COLUMNS))
            self.results.setEditTriggers(QAbstractItemView.NoEditTriggers)
            self.results.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.results.verticalHeader().setVisible(False)
            header = self.results.horizontalHeader()
            header.setSectionResizeMode(QHeaderView.Interactive)
            header.setSectionResizeMode(1, QHeaderView.Stretch)
            self.results.setColumnWidth(0, 24)
            self.results.setToolTip('Double-click to open the listing')
            self.results.cellDoubleClicked.connect(
                lambda row, _column: self.open_listing(row))
            self.results.currentCellChanged.connect(self.update_buttons)

            self.open_button = QPushButton('Open listing')
            self.open_button.clicked.connect(
                lambda: self.open_listing(self.results.currentRow()))
            self.watch_button = QPushButton('Watch')
            self.watch_button.clicked.connect(self.toggle_watched)

            self.status = QLabel('Press Enter to search.')
            self.previous_button = QPushButton('Previous')
            self.previous_button.clicked.connect(
                lambda: self.go_to_page(self.page - 1))
            self.next_button = QPushButton('Next')
            self.next_button.clicked.connect(
                lambda: self.go_to_page(self.page + 1))
            self.page = 0
            self.request = 0  # to drop a page that a newer one overtook
            self.update_buttons(-1)
            self.previous_button.setEnabled(False)
            self.next_button.setEnabled(False)

            search_row = CHBoxLayout()
            search_row.addWidget(self.search_box)
            search_row.addWidget(self.max_price)
            search_row.addWidget(self.auctions_only)
            search_row.addWidget(self.sort)
            search_row.addWidget(search_button)
            item_buttons = CHBoxLayout()
            item_buttons.addWidget(self.open_button)
            item_buttons.addWidget(self.watch_button)
            item_buttons.addStretch(1)
            footer = CHBoxLayout()
            footer.addWidget(self.status)
            footer.addStretch(1)
            footer.addWidget(self.previous_button)
            footer.addWidget(self.next_button)
            self.layout = CVBoxLayout(self)
            self.layout.addLayout(search_row)
            self.layout.addLayout(item_buttons)
            self.layout.addWidget(self.results, stretch=1)
            self.layout.addLayout(footer)

        def load(self):
            self.refresh_watched()

        def run_search(self):
            self.go_to_page(0)

        @qasync.asyncSlot(int)
        async def go_to_page(self, page):
            self.request += 1
            request = self.request
            self.previous_button.setEnabled(False)
            self.next_button.setEnabled(False)
            self.status.setText('Searching...')
            try:
                result = await system.manager.ebay.search(
                    self.search_box.text().strip(),
                    auctions_only=self.auctions_only.isChecked(),
                    max_price=self.max_price.text().strip(),
                    sort=self.sort.currentData(), page=page)
            except RuntimeError as e:
                if request == self.request:
                    self.status.setText('Search failed.')
                    self.previous_button.setEnabled(self.page > 0)
                    self.next_button.setEnabled(bool(self.items))
                display_message(str(e), icon=QMessageBox.Warning)
                return
            if request != self.request:
                return  # superseded by a newer search or page
            self.page = page
            self.show_items(result['items'])
            total = result['total']
            first = page * PAGE_SIZE
            self.previous_button.setEnabled(page > 0)
            self.next_button.setEnabled(first + len(self.items) < total)
            self.status.setText(
                f'{total:,} listings. Page {page + 1}: '
                f'{first + 1:,}-{first + len(self.items):,}'
                if self.items else 'No results')

        def show_items(self, items):
            self.results.setUpdatesEnabled(False)
            self.results.setRowCount(0)
            self.results.setRowCount(len(items))
            self.items = items
            for row, item in enumerate(items):
                for col, field in enumerate(COLUMNS.values()):
                    if field:
                        self.results.setItem(row, col, QTableWidgetItem(
                            cell_text(item, field)))
            self.refresh_watched()
            self.results.scrollToTop()
            self.results.setUpdatesEnabled(True)

        def refresh_watched(self):
            self.watched_ids = system.manager.ebay.watched_ids()
            for row, item in enumerate(self.items):
                self.results.setItem(row, 0, QTableWidgetItem(
                    '★' if item['id'] in self.watched_ids else ''))
            self.update_buttons(self.results.currentRow())

        def update_buttons(self, row, *_):
            has_item = 0 <= row < len(self.items)
            self.open_button.setEnabled(has_item)
            self.watch_button.setEnabled(has_item)
            if has_item:
                self.watch_button.setText(
                    'Unwatch' if self.items[row]['id'] in self.watched_ids
                    else 'Watch')

        def toggle_watched(self):
            item = self.items[self.results.currentRow()]
            if item['id'] in self.watched_ids:
                system.manager.ebay.unwatch(item['id'])
            else:
                system.manager.ebay.watch(item)
            self.refresh_watched()

        def open_listing(self, row):
            QDesktopServices.openUrl(QUrl(self.items[row]['url']))

    class Watching_Tab(ConfigDBTree):
        def __init__(self, parent):
            super().__init__(
                parent=parent,
                table_name=TABLE,
                query=f"""
                    SELECT
                        name,
                        id,
                        printf('%.2f %s',
                            json_extract(metadata, '$.price'),
                            json_extract(metadata, '$.currency')),
                        strftime('%d %b %H:%M',
                            json_extract(metadata, '$.ends'), 'localtime'),
                        CASE WHEN json_extract(config, '$.snipe')
                            THEN printf('%.2f',
                                json_extract(config, '$.max_bid'))
                            ELSE '' END,
                        json_extract(metadata, '$.status'),
                        folder_id
                    FROM {TABLE}
                    ORDER BY json_extract(metadata, '$.ends')""",
                schema=[
                    {
                        'text': 'Title',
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
                    {
                        'text': 'Price',
                        'key': 'price',
                        'type': str,
                        'width': 100,
                    },
                    {
                        'text': 'Ends',
                        'key': 'ends',
                        'type': str,
                        'width': 100,
                    },
                    {
                        'text': 'Snipe',
                        'key': 'snipe',
                        'type': str,
                        'width': 70,
                    },
                    {
                        'text': 'Status',
                        'key': 'status',
                        'type': str,
                        'width': 80,
                    },
                ],
                folder_key='ebay',
                readonly=True,
                searchable=True,
                layout_type='horizontal',
                config_widget=self.Watching_Config(parent=self),
                del_item_options={
                    'title': 'Stop watching',
                    'prompt': 'Stop watching this item?',
                },
            )
            # Items are only added from the search results
            self.tree_buttons.inner_widget.btn_add.setVisible(False)

        class Watching_Config(ConfigFields):
            def __init__(self, parent):
                super().__init__(parent=parent)
                self.propagate_config = True
                self.label_width = 80
                self.schema = [
                    {
                        'text': 'Max bid',
                        'type': float,
                        'minimum': 0.0,
                        'maximum': 1000000.0,
                        'default': 0.0,
                        'tooltip': 'The most you will pay. eBay bids for '
                                   'you up to this, so bid your true '
                                   'maximum.',
                    },
                    {
                        'text': 'Snipe',
                        'type': bool,
                        'default': False,
                        'tooltip': 'Bid the max bid just before the end. '
                                   'The app must be running.',
                    },
                    {
                        'text': 'Notes',
                        'type': str,
                        'num_lines': 4,
                        'stretch_x': True,
                        'default': '',
                    },
                    {
                        'text': 'Open listing',
                        'type': 'button',
                        'target': self.open_listing,
                        'label_position': None,
                    },
                    {
                        'text': 'Refresh',
                        'type': 'button',
                        'target': self.refresh,
                        'label_position': None,
                        'tooltip': 'Fetch the latest price and bids.',
                    },
                    {
                        'text': 'Details',
                        'type': str,
                        'num_lines': 6,
                        'readonly': True,
                        'stretch_x': True,
                        'stretch_y': True,
                        'default': '',
                    },
                ]

            def item(self):
                return system.manager.ebay.watched_row(
                    find_ancestor_tree_item_id(self))[0]

            def load(self):
                super().load()
                item = self.item()
                bids = (f"{item['bids']} bids" if item['auction']
                        else 'Buy it now')
                lines = [
                    item['title'],
                    f"{cell_text(item, 'price')} · {bids} · "
                    f"ends in {time_left_text(item)}",
                    f"{item['condition']} · seller {item['seller']}",
                    f"Status: {item.get('status', 'watching')}",
                ]
                if item.get('error'):
                    lines.append(item['error'])
                self.details_wgt.set_value('\n'.join(lines))

            def get_config(self):
                """Details show the item's latest snapshot."""
                config = super().get_config()
                config.pop('details', None)
                return config

            def open_listing(self):
                QDesktopServices.openUrl(QUrl(self.item()['url']))

            @qasync.asyncSlot()
            async def refresh(self):
                try:
                    await system.manager.ebay.refresh(
                        find_ancestor_tree_item_id(self))
                except RuntimeError as e:
                    display_message(str(e), icon=QMessageBox.Warning)
                    return
                self.parent.reload_current_row()
                self.load()
