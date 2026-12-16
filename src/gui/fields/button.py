from gui.gui_utils.icon_button import IconButton


class Button(IconButton):
    option_schema = []

    def __init__(self, parent, **kwargs):
        clicked_method = kwargs.pop('clicked', None)
        if clicked_method:
            if isinstance(clicked_method, str):
                kwargs['target'] = getattr(parent, clicked_method, None)
            elif callable(clicked_method):
                kwargs['target'] = clicked_method
        super().__init__(parent=parent, **kwargs)