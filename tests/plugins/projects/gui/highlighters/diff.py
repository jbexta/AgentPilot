"""The diff highlighter, on the document the highlighters' scaffold
builds it on."""
from PySide6.QtGui import QFont

BOLD = 'bold'
LINES = (
    ('diff --git a/x.py b/x.py', BOLD),
    ('commit 0123abc', BOLD),
    ('--- a/x.py', BOLD),
    ('+++ b/x.py', BOLD),
    ('@@ -1,2 +1,2 @@ def f():', '#6897bb'),
    (' unchanged', None),
    ('-old line', '#e5737a'),
    ('+new line', '#73c991'),
)


def _style(fmt):
    weight = fmt.fontWeight()
    if getattr(weight, 'value', weight) >= QFont.Weight.Bold.value:
        return BOLD
    return fmt.foreground().color().name()


def Scaffolded_Test(self, main, ui):
    with ui.feature('Plugins/projects/Diff highlighter'):
        assert type(self).associated_extensions == ['diff', 'patch']

        def styles():
            document = self.document()
            document.setPlainText('\n'.join(line for line, _ in LINES))
            self.rehighlight()
            result = []
            for number in range(document.blockCount()):
                ranges = document.findBlockByNumber(number).layout().formats()
                result.append(
                    (_style(ranges[0].format), ranges[0].length)
                    if ranges else None)
            return result

        got = ui.run_on_main(styles)
        expected = [(style, len(line)) if style else None
                    for line, style in LINES]
        assert got == expected, f"{got} != {expected}"
