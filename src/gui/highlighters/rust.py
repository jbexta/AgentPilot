import re

from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat

KEYWORDS = (
    'as async await break const continue crate dyn else enum extern false fn '
    'for if impl in let loop match mod move mut pub ref return static struct '
    'super trait true type union unsafe use where while yield'
).split()
INT_TYPES = r'[iu](?:8|16|32|64|128|size)'
RULES = (
    (rf'\b(?:[A-Z]\w*|{INT_TYPES}|f32|f64|bool|char|str)\b', '#438BB9'),
    (r'\b(?:' + '|'.join(KEYWORDS) + r')\b', '#c78953'),
    (r'\b(?:self|Self)\b', '#9B859D'),
    (r'\b\w+!', '#FF6B81'),
    (r'#!?\[[^\]]*\]', '#AA6D91'),
    (r"'[a-zA-Z_]\w*\b(?!')", '#B94343'),
    (r'\b(?:0x[\da-fA-F_]+|0b[01_]+|0o[0-7_]+|\d[\d_]*(?:\.\d[\d_]*)?'
     rf'(?:[eE][+-]?\d+)?)(?:{INT_TYPES}|f32|f64)?\b', '#6897BB'),
    (r"b?'(?:\\.|[^'\\])'", '#6aab73'),
)


def make_format(color):
    fmt = QTextCharFormat()
    fmt.setForeground(QColor(color))
    return fmt


class RustHighlighter(QSyntaxHighlighter):
    associated_extensions = ['rs']
    sticky_scope = r'\{\s*(?://.*)?$'

    def __init__(self, parent=None, workflow_settings=None):
        super().__init__(parent)
        self.rules = [(re.compile(p), make_format(c)) for p, c in RULES]
        self.comment_format = make_format('#808080')
        self.string_format = make_format('#6aab73')
        self.opener = re.compile(r'//|/\*|b?r(#*)"|b?"')

    def highlightBlock(self, text):
        for pattern, fmt in self.rules:
            for m in pattern.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), fmt)

        # state 1: block comment, 2: string, 3+n: raw string with n hashes
        self.setCurrentBlockState(0)
        state, start, pos = self.previousBlockState(), 0, 0
        while True:
            if state > 0:
                closer = (r'.*?\*/' if state == 1
                          else r'(?:[^"\\]|\\.)*"' if state == 2
                          else '.*?"' + '#' * (state - 3))
                fmt = self.comment_format if state == 1 else self.string_format
                end = re.compile(closer).match(text, pos)
                if not end:
                    self.setFormat(start, len(text) - start, fmt)
                    self.setCurrentBlockState(state)
                    return
                self.setFormat(start, end.end() - start, fmt)
                pos = end.end()

            m = self.opener.search(text, pos)
            if not m:
                return
            if m[0] == '//':
                self.setFormat(
                    m.start(), len(text) - m.start(), self.comment_format)
                return
            state = 1 if m[0] == '/*' else 2 if m[1] is None else 3 + len(m[1])
            start, pos = m.start(), m.end()
