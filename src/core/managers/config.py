import json

from typing_extensions import override

from utils import sql
from utils.helpers import BaseManager


class ConfigManager(BaseManager):
    @override
    def load(self):
        sys_config = sql.get_scalar("SELECT `value` FROM `settings` WHERE `field` = 'app_config'")
        previous_zone = getattr(self, '_loaded_zone', 'Local')
        self.clear()
        self.update(json.loads(sys_config))
        self._loaded_zone = self.get('system.timezone', 'Local')
        if self._loaded_zone != previous_zone:
            self.signals.changed.emit()

    @override
    def save(self):
        sql.execute("UPDATE `settings` SET `value` = ? WHERE `field` = 'app_config'", (json.dumps(dict(self)),))
        self.load()

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        self.save()

    def __delitem__(self, key):
        super().__delitem__(key)
        self.save()