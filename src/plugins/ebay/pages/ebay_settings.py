from gui.widgets.config_fields import ConfigFields
from plugins.ebay.managers.ebay import MARKETPLACES


class Page_Ebay_Settings(ConfigFields):
    display_name = 'eBay'
    icon_path = ':/resources/icon-search.png'
    page_type = 'settings'

    def __init__(self, parent):
        super().__init__(parent=parent)
        self.conf_namespace = 'ebay'
        self.propagate_config = True
        self.auto_label_width = True
        self.margin_left = 20
        self.schema = [
            {
                'text': 'Marketplace',
                'type': tuple(MARKETPLACES),
                'default': 'EBAY_GB',
            },
            {
                'text': 'Snipe seconds',
                'type': int,
                'minimum': 1,
                'maximum': 60,
                'default': 6,
                'tooltip': 'How long before the end a snipe bids.',
            },
        ]
