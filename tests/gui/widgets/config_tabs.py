from unittest import SkipTest


def Scaffolded_Test(self, main, ui):
    # Visit every tab, verify it becomes current, and run its own hooks
    # while it is visible (this widget owns its tabs' subtrees).
    if not self.pages or not ui.run_on_main(self.isVisible):
        raise SkipTest(f"{type(self).__name__}: no visible tabs")
    original = ui.run_on_main(self.content.currentWidget)
    with ui.feature('GUI/Widgets/ConfigTabs'):
        for page_name, page in self.pages.items():
            if ui.run_on_main(lambda: self.content.indexOf(page)) == -1:
                continue  # not added as a tab (e.g. filtered out)
            ui.click_tab(self.content, ui.run_on_main(
                lambda: self.content.tabText(self.content.indexOf(page))))
            ui.wait_until(lambda: self.content.currentWidget() is page,
                          message=f"Clicking the {page_name!r} tab did not make it current")
            ui.test_widgets(page, main)
    original_name = next((n for n, p in self.pages.items() if p is original), None)
    if original_name:
        ui.run_on_main(lambda: self.goto_page(original_name))
