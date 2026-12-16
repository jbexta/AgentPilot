from gui.gui_utils.icon_button import IconButton


class MemberPopupButton(IconButton):
    option_schema = []

    def __init__(self, parent, **kwargs):
        super().__init__(
            parent=parent,
            icon_path=':/resources/icon-agent-group.png',
            size=24,
        )
        self.setProperty('class', 'plain-button')
        self.member_type = kwargs.get('member_type', 'member')
        self.use_namespace = kwargs.get('use_namespace', None)
        self.propagate_config = getattr(parent, 'propagate_config', False)
        self.config = {}
        self.config_widget = None
        self.clicked.connect(self.show_popup)

    def load_config(self, config):
        self.config = config
        if self.config_widget:
            self.config_widget.load_config(config)
            self.config_widget.load()

    def get_value(self):
        """Get the value from the config widget"""
        if self.config_widget:
            return self.config_widget.get_config()
        return {k: v for k, v in self.config.items() if k.startswith(f'{self.use_namespace}.')}

    def update_config(self):
        """Implements same method as ConfigWidget, as a workaround to avoid inheriting from it"""
        if hasattr(self.parent, 'update_config'):
            self.parent.update_config()

        if hasattr(self, 'save_config'):
            self.save_config()

    def show_popup(self):
        if self.config_widget is None:
            from gui.popup import PopupMember
            self.config_widget = PopupMember(self, use_namespace=self.use_namespace, member_type=self.member_type)
            self.load_config(self.config)
        if self.config_widget.isVisible():
            self.config_widget.hide()
        else:
            self.config_widget.show()
