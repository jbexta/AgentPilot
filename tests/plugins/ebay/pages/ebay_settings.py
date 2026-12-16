"""The eBay settings page, saved to the app config through its fields."""
from gui import system
from gui.tests import _load_mirror

api = _load_mirror('plugins.ebay.managers.ebay')
pages = _load_mirror('plugins.ebay.pages.ebay')


def test_ebay_settings(main, ui):
    mgr = system.manager.ebay
    config = system.manager.config
    page = pages.open_page(main, ui, 'ebay_settings')
    marketplace, seconds = page.marketplace_wgt, page.snipe_seconds_wgt
    spin = seconds.inner_widget

    with ui.feature('Plugins/ebay/Settings'):
        assert ui.run_on_main(lambda: [
            marketplace.itemText(i) for i in range(marketplace.count())
        ]) == list(api._module().MARKETPLACES)
        assert ui.run_on_main(lambda: (
            marketplace.currentText(), seconds.get_value(),
        )) == (mgr.marketplace, mgr.setting('snipe_seconds', 6))
        if 'ebay.snipe_seconds' not in config:
            assert ui.run_on_main(seconds.get_value) == 6, "Default isn't 6"

    original = ui.run_on_main(marketplace.currentText)
    other = 'EBAY_DE' if original != 'EBAY_DE' else 'EBAY_US'
    with ui.feature('Plugins/ebay/Settings/marketplace'):
        try:
            pages.pick(ui, marketplace, other)
            ui.wait_until(lambda: config.get('ebay.marketplace') == other,
                          message=f"Picking {other} wasn't saved")
            assert mgr.marketplace == other
        finally:
            pages.pick(ui, marketplace, original)
            ui.wait_until(lambda: mgr.marketplace == original,
                          message="The marketplace wasn't put back")

    original = ui.run_on_main(seconds.get_value)
    with ui.feature('Plugins/ebay/Settings/snipe seconds'):
        assert ui.run_on_main(lambda: (spin.minimum(), spin.maximum())) == (
            1, 60)
        try:
            _type_number(ui, spin, '12')
            ui.wait_until(lambda: mgr.setting('snipe_seconds') == 12,
                          message="Snipe seconds wasn't saved")
        finally:
            _type_number(ui, spin, str(original))
            ui.wait_until(lambda: mgr.setting('snipe_seconds') == original,
                          message="Snipe seconds wasn't put back")


def _type_number(ui, spin, text):
    ui.click_widget(spin)
    ui.hotkey('ctrl', 'a')
    ui.type_text(text)
