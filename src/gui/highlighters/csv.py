import re

from PySide6.QtGui import QSyntaxHighlighter

from gui.highlighters import (
    DECORATOR, FUNCTION, KEYWORD, NUMBER, SELF, STRING, TYPE, make_format,
)

CELL = re.compile(r'"(?:[^"]|"")*"?|[,\t]|[^,\t"]+')


class CsvHighlighter(QSyntaxHighlighter):
    associated_extensions = ['csv', 'tsv']

    def __init__(self, parent=None, workflow_settings=None):
        super().__init__(parent)
        self.column_formats = [
            make_format(c)
            for c in (TYPE, KEYWORD, STRING, SELF, NUMBER, FUNCTION, DECORATOR)
        ]

    def highlightBlock(self, text):
        column = 0
        for m in CELL.finditer(text):
            if m[0] in (',', '\t'):
                column += 1
                continue
            fmt = self.column_formats[column % len(self.column_formats)]
            self.setFormat(m.start(), m.end() - m.start(), fmt)
