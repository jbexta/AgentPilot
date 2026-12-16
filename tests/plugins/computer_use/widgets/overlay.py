from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

import plugins.computer_use.widgets.overlay as overlay_mod
from plugins.computer_use.widgets.overlay import ComputerUseOverlay

F = 'Plugins/computer_use/Overlay'


def test_overlay(main, ui):
    overlay = ui.run_on_main(lambda: ComputerUseOverlay(main))
    try:
        with ui.feature(F):
            assert ComputerUseOverlay.STRIP_WIDTH == 40
            assert not ui.run_on_main(overlay.isVisible), (
                "The overlay showed before show_overlay()")

        with ui.feature(f'{F}/show and hide'):
            def flags():
                return overlay.windowFlags()
            for flag in (Qt.FramelessWindowHint, Qt.WindowStaysOnTopHint,
                         Qt.WindowTransparentForInput):
                assert ui.run_on_main(flags) & flag, f"{flag} isn't set"
            assert ui.run_on_main(
                lambda: overlay.testAttribute(Qt.WA_TranslucentBackground))
            ui.run_on_main(overlay.show_overlay)
            ui.wait_until(overlay.isVisible, message="The overlay didn't show")
            ui.wait_until(
                lambda: overlay.geometry()
                == QApplication.primaryScreen().geometry(),
                message="The overlay doesn't cover the primary screen")
            ui.run_on_main(overlay.hide_overlay)
            ui.wait_until(lambda: not overlay.isVisible(),
                          message="The overlay didn't hide")

        with ui.feature(f'{F}/edge glow'):
            def paint():
                overlay.resize(200, 100)
                image = QImage(200, 100, QImage.Format_ARGB32)
                image.fill(Qt.transparent)
                overlay.render(image)
                return {x: image.pixelColor(x, 50)
                        for x in (0, 39, 45, 100, 150, 160, 199)}
            pixels = ui.run_on_main(paint)
            accent = QColor(overlay_mod.ACCENT_COLOR_1)
            for x in (0, 199):
                pixel = pixels[x]
                assert pixel.alpha() > 150, (
                    f"The edge at x={x} isn't lit: alpha {pixel.alpha()}")
                for got, want in ((pixel.red(), accent.red()),
                                  (pixel.green(), accent.green()),
                                  (pixel.blue(), accent.blue())):
                    assert abs(got - want) <= 8, (
                        f"The glow at x={x} isn't the accent colour: "
                        f"{pixel.name()} vs {accent.name()}")
            for x in (39, 160):
                assert pixels[x].alpha() < 20, (
                    f"The glow doesn't fade towards the centre at x={x}")
            for x in (45, 100, 150):
                assert pixels[x].alpha() == 0, f"x={x} isn't clear"
    finally:
        ui.run_on_main(overlay.hide)
        ui.run_on_main(overlay.deleteLater)
