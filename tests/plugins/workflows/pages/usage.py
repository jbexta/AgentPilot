import re
import time

from gui.tests import _load_mirror

h = _load_mirror('plugins.workflows.pages.__init__')


def test_usage_refresh(main, ui):
    page = h.open_page(main, ui, 'usage')
    with ui.feature('Plugins/workflows/Pages/Usage/refresh'):
        ui.wait_until(page.refresh_btn.isEnabled, timeout=30, message="Refresh stays disabled")
        before = ui.run_on_main(page.status_lbl.text)
        time.sleep(1.1)
        ui.click_widget(page.refresh_btn)
        status = ui.wait_until(
            lambda: page.status_lbl.text() != before and page.refresh_btn.isEnabled()
            and page.status_lbl.text(),
            timeout=30, message="Refresh didn't update the status")
        assert re.fullmatch(r'Updated \d\d:\d\d:\d\d', status), status
