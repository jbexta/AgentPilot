import os
import tempfile

from PySide6.QtGui import QImage


def Scaffolded_Test(self, main, ui):
    with ui.feature('GUI/Media previews/Image'):
        path = os.path.join(tempfile.mkdtemp(), 'test.png')
        ui.run_on_main(lambda: QImage(40, 20, QImage.Format_RGB32).save(path))
        ui.run_on_main(lambda: self.set_filepath(path))
        assert ui.run_on_main(lambda: not self.label.pixmap().isNull()), (
            "The image isn't shown"
        )
        ui.run_on_main(lambda: self.set_filepath(path + '.missing'))
        assert 'Error loading image' in self.label.text()
