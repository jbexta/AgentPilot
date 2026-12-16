"""The eBay page, driven by clicks against canned eBay answers."""
import sys
from contextlib import contextmanager

from PySide6.QtWidgets import QMessageBox, QPushButton

from gui import system
from gui.tests import _load_mirror
from utils import sql

api = _load_mirror('plugins.ebay.managers.ebay')
chs = _load_mirror('plugins.companies_house.pages.company_search')
browser, open_page, pick, type_into = (
    chs.browser, chs.open_page, chs.pick, chs.type_into)
PAGE_STATUS = '120 listings. Page {}: {}'


def test_search_tab(main, ui):
    page = main.main_pages.pages['ebay']
    tab = page.pages['Search']
    with api.ebay() as ebay, api.fh.kept_config('ebay.marketplace'), \
            browser(page) as opened, messages(page) as shown:
        api.fh.unset_config(ui, 'ebay.marketplace')
        try:
            open_page(main, ui, 'ebay')
            ui.click_tab(page.content, 'Search')
            _search_tab_steps(ui, tab, ebay, opened, shown)
        finally:
            api.unwatch_all()


def _search_tab_steps(ui, tab, ebay, opened, shown):
    mgr = system.manager.ebay
    results = tab.results

    def wait_status(text):
        ui.wait_until(lambda: tab.status.text() == text,
                      message=f"Status isn't {text!r}: "
                              f"{ui.run_on_main(tab.status.text)!r}")

    def params():
        return [c for c in ebay.calls if c.path.endswith('/search')][-1] \
            .kwargs['params']

    def cells(row):
        return ui.run_on_main(lambda: [
            results.item(row, col).text() for col in range(1, 7)])

    with ui.feature('Plugins/ebay/Search tab'):
        controls = (tab.search_box, tab.max_price, tab.auctions_only,
                    tab.sort, results, tab.previous_button, tab.next_button)
        assert ui.run_on_main(lambda: all(w.isVisible() for w in controls))
        assert ui.run_on_main(lambda: (
            tab.auctions_only.isChecked(), tab.sort.currentText())) == (
            True, 'Ending soonest')
        type_into(ui, tab.search_box, 'camera')
        type_into(ui, tab.max_price, '50')
        ui.click_widget(button(ui, tab, 'Search'))
        wait_status(PAGE_STATUS.format(1, '1-50'))
        assert {k: params()[k] for k in ('q', 'filter', 'sort')} == {
            'q': 'camera', 'sort': 'endingSoonest',
            'filter': 'buyingOptions:{AUCTION},price:[..50],'
                      'priceCurrency:GBP'}, params()
        assert ui.run_on_main(results.rowCount) == 50
        assert cells(0)[0] == 'Camera 0', cells(0)
        assert _paging(ui, tab) == (False, True)
        type_into(ui, tab.max_price, '')

    with ui.feature('Plugins/ebay/Search tab/run a search'):
        type_into(ui, tab.search_box, 'camera', enter=True)
        wait_status(PAGE_STATUS.format(1, '1-50'))
        assert {k: params()[k] for k in ('q', 'filter', 'sort', 'offset')} \
            == {'q': 'camera', 'filter': 'buyingOptions:{AUCTION}',
                'sort': 'endingSoonest', 'offset': 0}, params()
        assert ui.run_on_main(results.rowCount) == 50

    with ui.feature('Plugins/ebay/Search tab/results table'):
        first = cells(0)
        assert first[:3] + first[4:] == [
            'Camera 0', '12.50 GBP', '3', 'Used', 'seller0'], first
        ends = [ui.run_on_main(lambda r=r: results.item(r, 4).text())
                for r in range(5)]
        assert ends[0].startswith('1d 2h'), ends
        assert ends[1].startswith('3h 10m') or ends[1].startswith('3h 9m')
        assert ends[2].startswith('5m ') and ends[2].endswith('s'), ends
        assert ends[3:] == ['ended', ''], ends
        assert cells(4)[1:3] == ['1,234.00 GBP', 'Buy it now'], cells(4)

    with ui.feature('Plugins/ebay/Search tab/paging'):
        assert _paging(ui, tab) == (False, True)
        ui.click_widget(tab.next_button)
        wait_status(PAGE_STATUS.format(2, '51-100'))
        assert params()['offset'] == 50
        ui.click_widget(tab.next_button)
        wait_status(PAGE_STATUS.format(3, '101-120'))
        assert _paging(ui, tab) == (True, False)
        ui.click_widget(tab.previous_button)
        wait_status(PAGE_STATUS.format(2, '51-100'))

    with ui.feature('Plugins/ebay/Search tab/sort'):
        labels = ui.run_on_main(lambda: [
            tab.sort.itemText(i) for i in range(tab.sort.count())])
        assert labels == ['Ending soonest', 'Newly listed', 'Lowest price',
                          'Highest price', 'Best match'], labels
        for label, sort in (('Highest price', '-price'),
                            ('Newly listed', 'newlyListed'),
                            ('Best match', None)):
            pick(ui, tab.sort, label)
            count = len(ebay.calls)
            ui.click_widget(button(ui, tab, 'Search'))
            ui.wait_until(lambda: len(ebay.calls) > count,
                          message=f"Search didn't search by {label}")
            wait_status(PAGE_STATUS.format(1, '1-50'))
            assert params().get('sort') == sort, params()

    with ui.feature('Plugins/ebay/Search tab/watch'):
        assert _item_buttons(ui, tab) == (False, False)
        click_cell(ui, results, 0)
        ui.wait_until(lambda: tab.watch_button.isEnabled(),
                      message="Selecting a listing didn't enable Watch")
        assert ui.run_on_main(tab.watch_button.text) == 'Watch'
        ui.click_widget(tab.watch_button)
        ui.wait_until(lambda: results.item(0, 0).text() == '★'
                      and tab.watch_button.text() == 'Unwatch',
                      message="Watch didn't star the listing")
        row_id = sql.get_scalar(
            f"SELECT id FROM {api._module().TABLE} "
            "WHERE json_extract(metadata, '$.id') = 'v1|0|0'")
        item, config = mgr.watched_row(row_id)
        assert (item['title'], item['status']) == ('Camera 0', 'watching')
        assert config == {'max_bid': 0.0, 'snipe': False, 'notes': ''}
        ui.click_widget(tab.watch_button)
        ui.wait_until(lambda: results.item(0, 0).text() == ''
                      and tab.watch_button.text() == 'Watch',
                      message="Unwatch didn't unstar the listing")
        assert 'v1|0|0' not in mgr.watched_ids()

    with ui.feature('Plugins/ebay/Search tab/open listing'):
        ui.click_widget(tab.open_button)
        ui.wait_until(lambda: opened == ['https://ebay.invalid/itm/0'],
                      message=f"Open listing opened {opened}")
        click_cell(ui, results, 1, double=True)
        ui.wait_until(lambda: opened[-1] == 'https://ebay.invalid/itm/1',
                      message=f"Double-click opened {opened}")

    with ui.feature('Plugins/ebay/Search tab/auctions only'):
        ui.click_widget(tab.auctions_only)
        ui.wait_until(lambda: not tab.auctions_only.isChecked())
        type_into(ui, tab.search_box, 'camera', enter=True)
        ui.wait_until(lambda: 'filter' not in params(),
                      message="Unticked Auctions only still filtered")

    with ui.feature('Plugins/ebay/Search tab/max price'):
        type_into(ui, tab.max_price, '25', enter=True)
        ui.wait_until(
            lambda: params().get('filter') == 'price:[..25],priceCurrency:GBP',
            message=f"Max price wasn't sent: {params()}")
        ui.click_widget(tab.auctions_only)
        type_into(ui, tab.max_price, '', enter=True)
        ui.wait_until(lambda: params().get('filter')
                      == 'buyingOptions:{AUCTION}',
                      message=f"Blank max price still sent: {params()}")

    with ui.feature('Plugins/ebay/Search tab/no results'):
        type_into(ui, tab.search_box, 'nothing', enter=True)
        wait_status('No results')
        assert ui.run_on_main(results.rowCount) == 0
        assert _paging(ui, tab) == (False, False)
        assert _item_buttons(ui, tab) == (False, False)

    with ui.feature('Plugins/ebay/Search tab/failed search'):
        type_into(ui, tab.search_box, 'camera', enter=True)
        wait_status(PAGE_STATUS.format(1, '1-50'))
        ebay.fail = 'broken'
        try:
            type_into(ui, tab.search_box, 'broken', enter=True)
            wait_status('Search failed.')
        finally:
            ebay.fail = None
        assert shown[-1] == 'eBay error 500: Search broke', shown
        assert ui.run_on_main(results.rowCount) == 50, "Lost the listings"
        assert _paging(ui, tab) == (False, True)


def test_watching_tab(main, ui):
    mgr = system.manager.ebay
    page = main.main_pages.pages['ebay']
    tab = page.pages['Watching']
    config = tab.config_widget
    soon, later = 'Camera 1', 'Camera 0'
    with api.ebay() as ebay, browser(page) as opened, \
            messages(page) as shown:
        try:
            normalize = api._module().normalize
            soon_id = api.watch(normalize(api.item_json(1)))
            api.watch(normalize(api.item_json(0)))
            open_page(main, ui, 'ebay')
            _reload_watching(ui, page)

            with ui.feature('Plugins/ebay/Watching tab'):
                ui.wait_until(lambda: soon in ui.tree_names(tab.tree),
                              message="The watched items aren't listed")
                names = [n for n in ui.tree_names(tab.tree)
                         if n in (soon, later)]
                assert names == [soon, later], "Not ending soonest first"
                row = ui.tree_names(tab.tree).index(soon)
                assert [ui.tree_names(tab.tree, col)[row]
                        for col in (2, 4, 5)] == ['12.50 GBP', '', 'watching']
                assert ui.tree_names(tab.tree, 3)[row], "No end time shown"
                assert not ui.run_on_main(
                    tab.tree_buttons.inner_widget.btn_add.isVisible)

            with ui.feature('Plugins/ebay/Watching tab/details'):
                ui.click_tree_item_cell(tab.tree, soon, 0)
                lines = _details(ui, config, 'Camera 1')
                assert lines[1].startswith('12.50 GBP · 3 bids · ends in 3h ')
                assert lines[2:] == ['Used · seller seller1',
                                     'Status: watching'], lines
                mgr.update_item(soon_id, status='failed', error='Rejected')
                ui.click_tree_item_cell(tab.tree, later, 0)
                ui.click_tree_item_cell(tab.tree, soon, 0)
                ui.wait_until(
                    lambda: config.details_wgt.get_value().endswith(
                        'Status: failed\nRejected'),
                    message="The snipe error isn't shown")

            with ui.feature('Plugins/ebay/Watching tab/max bid and snipe'):
                ui.click_widget(config.max_bid_wgt.inner_widget)
                ui.hotkey('ctrl', 'a')
                ui.type_text('20.5')
                ui.click_widget(config.snipe_wgt)
                ui.wait_until(
                    lambda: [mgr.watched_row(soon_id)[1].get(key)
                             for key in ('max_bid', 'snipe')] == [20.5, True],
                    message="The max bid and snipe weren't saved")
                _reload_watching(ui, page)
                ui.wait_until(lambda: soon in ui.tree_names(tab.tree))
                row = ui.tree_names(tab.tree).index(soon)
                assert ui.tree_names(tab.tree, 4)[row] == '20.50'

            with ui.feature('Plugins/ebay/Watching tab/notes'):
                ui.click_tree_item_cell(tab.tree, soon, 0)
                _details(ui, config, 'Camera 1')
                ui.click_widget(config.notes_wgt)
                ui.type_text('Spare lens')
                ui.wait_until(
                    lambda: mgr.watched_row(soon_id)[1]['notes']
                    == 'Spare lens', message="The notes weren't saved")
                assert 'details' not in mgr.watched_row(soon_id)[1]

            with ui.feature('Plugins/ebay/Watching tab/refresh'):
                ebay.price = 30
                ui.click_widget(config.refresh_wgt)
                ui.wait_until(lambda: mgr.watched_row(soon_id)[0]['price']
                              == 30.0, message="Refresh didn't save")
                ui.wait_until(
                    lambda: '30.00 GBP' in config.details_wgt.get_value(),
                    message="Refresh didn't show the new price")
                ebay.fail = (500, {'errors': [{'message': 'Down'}]}, '/item/')
                try:
                    ui.click_widget(config.refresh_wgt)
                    ui.wait_until(lambda: shown[-1:] == ['eBay error 500: Down'],
                                  message=f"No refresh error shown: {shown}")
                finally:
                    ebay.fail = None

            with ui.feature('Plugins/ebay/Watching tab/open listing'):
                ui.click_widget(config.open_listing_wgt)
                ui.wait_until(
                    lambda: opened[-1:] == ['https://ebay.invalid/itm/1'],
                    message=f"Open listing opened {opened}")

            with ui.feature('Plugins/ebay/Watching tab/stop watching'):
                ui.click_tree_item_cell(tab.tree, soon, 0)
                ui.click_widget(tab.tree_buttons.inner_widget.btn_delete)
                ui.confirm(QMessageBox.No)
                assert 'v1|1|0' in mgr.watched_ids(), "No unwatched it"
                ui.click_widget(tab.tree_buttons.inner_widget.btn_delete)
                ui.confirm(QMessageBox.Yes)
                ui.wait_until(lambda: soon not in ui.tree_names(tab.tree),
                              message="Delete didn't remove the item")
                assert 'v1|1|0' not in mgr.watched_ids()
        finally:
            api.unwatch_all()


def _details(ui, config, title):
    ui.wait_until(
        lambda: config.details_wgt.get_value().startswith(title + '\n'),
        message=f"{title!r} wasn't loaded")
    return ui.run_on_main(config.details_wgt.get_value).split('\n')


def _reload_watching(ui, page):
    """Show the Watching tab afresh, which reloads its tree."""
    ui.click_tab(page.content, 'Search')
    ui.click_tab(page.content, 'Watching')


def _paging(ui, tab):
    return ui.run_on_main(lambda: (
        tab.previous_button.isEnabled(), tab.next_button.isEnabled()))


def _item_buttons(ui, tab):
    return ui.run_on_main(lambda: (
        tab.open_button.isEnabled(), tab.watch_button.isEnabled()))


@contextmanager
def messages(page):
    """Record the messages the page shows."""
    mod = sys.modules[type(page).__module__]
    shown = []
    real = mod.display_message
    mod.display_message = lambda message, **_: shown.append(message)
    try:
        yield shown
    finally:
        mod.display_message = real


def button(ui, widget, text):
    return ui.run_on_main(lambda: next(
        b for b in widget.findChildren(QPushButton) if b.text() == text))


def click_cell(ui, table, row, column=1, double=False):
    ui.click_coords(*ui.run_on_main(
        lambda: chs._cell_coords(table, row, column)), double=double)
