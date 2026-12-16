from functools import partial

from core.managers.modules import ModulesController
from utils.helpers import convert_to_safe_case


class PagesController(ModulesController):
    def __init__(self, system):
        super().__init__(
            system, 
            module_type='pages', 
            load_to_path='gui.pages',
            class_based=True,
            inherit_from='QWidget',
            description="UI page modules for the application",
            long_description="QWidget modules that are composed of configured Widget definitions"
        )

    def test_all(self, main, only=None):
        """Test every page, or just those named in ``only``, and return
        each one's ``(status, info)`` result by name. A page in ``only``
        that isn't loaded fails."""
        from gui.tests import run_test
        names = {
            name.lower(): name
            for name in self.get_modules(fetch_keys=('name',))
        }
        # Settings' test walks every settings sub-page, which a full run
        # already tests individually, so only run it when asked for.
        if only is None:
            only = [name for name in names.values() if name != 'settings']
        return {
            name: run_test(partial(self.run_page_test, main, name))
            for name in (names.get(n.lower(), n) for n in only)
        }

    def run_page_test(self, main, module_name):
        """Navigate to the page, assert it becomes visible and run its
        test hooks. A page without any passes by opening without an error.

        Pages live either at the top level (``main.main_pages.pages``) or
        nested under the settings page. We use the same click mechanism as
        the demo (``gui.demo.click_widget`` -> pyautogui) so the dispatch
        runs through Qt's normal event loop on the main thread.
        """
        from gui import demo
        from gui.tests import make_ui

        # A single ``findChildren(ConfigWidget)`` from the root finds every
        # testable widget. All ConfigWidgets reachable via the old attribute
        # walk (widgets / pages / config_widget, plus WorkflowSettings members)
        # are layout-added and therefore Qt-parented, and findChildren even
        # returns Qt.Popup widgets (they keep a QObject parent) — so this is a
        # strict superset of the previous double-traversal, with no dedup or
        # recursion needed.

        # --- previous implementation kept for reference --------------------
        # The old walk did a manual recursion over widgets/pages/config_widget
        # AND a per-node findChildren sweep — two overlapping traversals
        # (roughly quadratic, deduped by id()):
        #
        # def _collect_descendants(root, seen):
        #     if id(root) in seen:
        #         return []
        #     seen.add(id(root))
        #     collected = [root] if isinstance(root, ConfigWidget) else []
        #
        #     for attr_name, accessor in (
        #         ('widgets', lambda x: list(x) if x else []),
        #         ('pages', lambda x: list(x.values()) if x else []),
        #         ('config_widget', lambda x: [x] if x is not None else []),
        #     ):
        #         child_container = getattr(root, attr_name, None)
        #         if child_container is None:
        #             continue
        #         for child in accessor(child_container):
        #             collected.extend(_collect_descendants(child, seen))
        #
        #     try:
        #         for child in root.findChildren(ConfigWidget):
        #             if id(child) not in seen:
        #                 seen.add(id(child))
        #                 collected.append(child)
        #     except Exception:
        #         pass
        #
        #     return collected
        # -------------------------------------------------------------------

        # def test_widgets(root, main_arg):
        #     widgets = collect_config_widgets(root)
        #     failures = []
        #     for w in widgets:
        #         hook = getattr(w, 'test_widget', None)
        #         if not callable(hook):
        #             continue
        #         try:
        #             hook(main_arg, ui)
        #         except Exception:
        #             failures.append((type(w).__name__, traceback.format_exc()))
        #     if failures:
        #         blocks = [
        #             f"--- {cls} ---\n{tb.rstrip()}" for cls, tb in failures
        #         ]
        #         raise AssertionError(
        #             f"{len(failures)} widget test(s) failed:\n"
        #             + "\n".join(blocks)
        #         )

        # A page's own ``test_page`` beats the ``test_widget`` it inherits
        # (e.g. from ConfigDBTree); it can call ``self.test_widget`` itself.
        # def get_hook(w):
        #     return getattr(w, 'test_page', None) or getattr(w, 'test_widget', None)
        # Hooks now live in mirrored files under tests/ (see find_test_hook).

        # The walk only visits widgets that opt in by defining a ``test_widget``
        # (or ``test_page``) hook (see gui.tests.owned_hooked_widgets).
        ui = make_ui(main)

        page_load_errors = getattr(main, '_page_load_errors', {}) or {}
        if module_name in page_load_errors:
            raise AssertionError(
                f"Page '{module_name}' failed to construct during init:\n"
                f"{page_load_errors[module_name]}"
            )

        main_pages = main.main_pages
        settings_page = main_pages.pages.get('settings')

        # Every page is visited, even without hooks: opening it is a test of
        # its own, and a page's widgets are only built when it is first shown.
        print(f"TESTING PAGE: {module_name}")
        main._test_overlay.show_status(f'Testing {module_name} page')

        demo.dismiss_modals()  # a modal left by an earlier page would eat the clicks

        container = main_pages
        if module_name not in main_pages.pages and settings_page is not None:
            # The settings page builds its sub-pages when it is first shown.
            container = settings_page
            if demo._run_on_main(lambda: main_pages.content.currentWidget() is not settings_page):
                demo.click_widget(main_pages.settings_sidebar.page_buttons['settings'])
                demo.wait_until(
                    lambda: main_pages.content.currentWidget() is settings_page,
                    message="Settings page did not open",
                )
        if module_name not in container.pages:
            raise AssertionError(
                f"Page '{module_name}' not found in main_pages or settings sub-pages"
            )
        page = container.pages[module_name]

        btn = container.settings_sidebar.page_buttons.get(module_name)
        if btn is None:
            raise AssertionError(
                f"No sidebar button for page '{module_name}' in container"
            )
        if demo._run_on_main(lambda: container.content.currentWidget() is not page):
            demo.click_widget(btn)

        demo.wait_until(
            page.isVisible,
            message=f"Page '{module_name}' is not visible after navigation",
        )

        # XOR: a page that defines ``test_page`` drives its own testing fully
        # (it may call ``ui.test_widgets(self, main)`` itself if it also wants
        # the subtree walked). Pages without ``test_page`` fall back to the
        # automatic widget walk, invoking ``test_widget`` on every widget that
        # defines one.
        #
        # ``ui`` exposes the demo input helpers (click_widget, type_text,
        # hover_widget, click_tree_item_cell, ...).
        # if callable(page_test):
        #     page_test(main, ui)
        # else:
        #     ui.test_widgets(page, main)
        # The XOR above now falls out of subtree ownership: a page's own hook
        # (``test_page``) owns the whole page, otherwise its hooked
        # descendants run.
        ui.test_widgets(page, main)

        # Previously both ran unconditionally (test_page then the walk):
        #     page_test(main, ui)
        #     ui.test_widgets(page, main)

    def initial_content(self, module_name: str):
        safe_name = convert_to_safe_case(module_name).capitalize()
        return f"""
            from gui.gui_utils.layouts import CVBoxLayout, CHBoxLayout
            from gui.widgets.config_db_tree import ConfigDBTree
            from gui.widgets.config_fields import ConfigFields
            from gui.widgets.config_joined import ConfigJoined
            from gui.widgets.config_json_tree import ConfigJsonTree
            from gui.widgets.config_pages import ConfigPages
            from gui.widgets.config_tabs import ConfigTabs

            class Page_{safe_name}_Settings(ConfigPages):
                display_name = \"\"\"{module_name}\"\"\"
                page_type = 'main'
                icon_path = ':/resources/icon-tasks.png'

                def __init__(self, parent):
                    super().__init__(parent=parent)
                    self.pages = {{}}
        """