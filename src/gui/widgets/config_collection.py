from PySide6.QtWidgets import QMessageBox
from typing_extensions import override

from gui import system


from gui.gui_utils.helpers import Attention, find_main
from gui.widgets.config_widget import ConfigWidget
from utils import sql
from utils.helpers import display_message_box, format_llm_tools, llm_tool, readable_class_name, set_module_type


@set_module_type('Widgets')
class ConfigCollection(ConfigWidget):
    agent_list_label = 'Pages'

    def __init__(self, parent):
        super().__init__(parent=parent)
        self.content = None
        self.pages = {}

    @override
    def load(self):
        current_page = self.content.currentWidget()
        if current_page and hasattr(current_page, 'load'):
            current_page.load()

    @override
    def attention(self):
        return max(
            (p.attention() for p in self.pages.values() if hasattr(p, 'attention')),
            default=Attention.NONE,
        )

    @override
    def update_attention(self):
        """Dot every page needing attention, except the current one."""
        try:  # TEMP-DIAG
            current = self.content.currentWidget()
        except RuntimeError:
            import inspect, shiboken6
            for fi in inspect.stack()[:6]:
                s = fi.frame.f_locals.get('self')
                if s is None:
                    continue
                valid = shiboken6.isValid(s)
                qp = s.parentWidget() if valid else None
                print('TEMP-DIAG', fi.function, type(s).__qualname__, hex(id(s)), 'valid', valid,
                      'qt_parent', type(qp).__qualname__ if qp is not None else None,
                      'qt_parent_is_py_parent', qp is getattr(s, 'parent', None),
                      'py_parent', type(getattr(s, 'parent', None)).__qualname__,
                      'window', type(s.window()).__qualname__ if valid else None,
                      'visible', s.isVisible() if valid else None, flush=True)
            raise
        for page_name, page in self.pages.items():
            show = page is not current and hasattr(page, 'attention')
            self.set_page_attention(page_name, page.attention() if show else Attention.NONE)
        super().update_attention()

    def set_page_attention(self, page_name, state):
        pass

    @llm_tool(name='switch_page', description='Switch to the page with the given name')
    def switch_page(self, page_name: str):
        if page_name not in self.pages:
            raise ValueError(f'No page named {page_name!r}, the pages are: {", ".join(self.pages)}')
        self.goto_page(page_name)

    @override
    def get_agent_visualisation(self, refs):
        from textwrap import indent
        parts = [f'{readable_class_name(self)}:']
        tools = format_llm_tools(self, refs)
        if tools:
            parts.append(indent(tools, '    '))
        own = self.agent_visualisation()
        if own:
            parts.append(indent(own, '    '))
        parts.append(f'    {self.agent_list_label}:')
        current = self.content.currentWidget()
        current_name = None
        for page_name, page in self.pages.items():
            if page is current:
                current_name = page_name
                continue
            parts.append(f'        - {page_name}')
        if current_name is not None:
            parts.append(f'        - {current_name} (current)')
            sub = current.get_agent_visualisation(refs) if hasattr(current, 'get_agent_visualisation') else ''
            if sub:
                parts.append(indent(sub, ' ' * 12))
        return '\n'.join(parts)

    @override
    def get_config(self):
        config = {}
        format_block_keys = []
        unbuilt_config = {}
        for page_name, page in self.pages.items():
            if hasattr(self.content, 'tabBar'):
                is_vis = self.content.tabBar().isTabVisible(self.content.indexOf(page))
            else:
                page_button = self.settings_sidebar.page_buttons.get(page_name, None)
                # isVisibleTo, not isVisible: the latter is False whenever an
                # ancestor is hidden, so saving while this collection isn't the
                # displayed page would drop every page's config.
                is_vis = (page_button.isVisibleTo(self.settings_sidebar)
                          if page_button else False)

            if (not getattr(page, 'propagate_config', True) or
                    not hasattr(page, 'get_config') or
                    # not getattr(page, 'conf_namespace', None) or
                    not is_vis
            ):
                continue

            # An unbuilt page has no fields to read, so it keeps the config it
            # loaded, without overriding pages that have fields
            unbuilt = page in getattr(self, 'unbuilt_pages', ())
            page_config = dict(page.config) if unbuilt else page.get_config()
            format_block_keys.extend(page_config.pop('_format_block_keys', []))
            (unbuilt_config if unbuilt else config).update(page_config)

        config = {**unbuilt_config, **config}

        if format_block_keys:
            # Entries can be lists, so dedupe by equality rather than a set
            config['_format_block_keys'] = [
                key for i, key in enumerate(format_block_keys)
                if key not in format_block_keys[:i]
            ]
        return config

    def add_page(self):  # todo dedupe
        pass

    def delete_page(self, page_name):
        retval = display_message_box(
            icon=QMessageBox.Warning,
            title="Delete page",
            text=f"Are you sure you want to permenantly delete the page '{page_name}'?",
            buttons=QMessageBox.Yes | QMessageBox.No,
        )
        if retval != QMessageBox.Yes:
            return

        module_id = sql.get_scalar(
            "SELECT id FROM modules WHERE name = ?", (page_name,)
        )
        if not module_id:
            return
        system.manager.modules.delete(module_id)
        self.pages.pop(page_name, None)
        self.build_schema()

    def edit_page(self, page_name):
        # from gui.pages.modules import PageEditor
        #
        # page_widget = self.pages[page_name]
        # if hasattr(page_widget, 'toggle_widget_edit'):
        #     page_widget.toggle_widget_edit(True)
        #
        # main = find_main()
        # if getattr(main, 'module_popup', None):
        #     main.module_popup.close()
        #     main.module_popup = None
        # main.module_popup = PageEditor(main, page_name)
        # main.module_popup.load()
        # main.module_popup.show()
        find_main().open_page_editor()