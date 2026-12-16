import re

from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat

KEYWORD = '#c78953'
TYPE = '#438BB9'
SELF = '#9B859D'
FUNCTION = '#FF6B81'
DECORATOR = '#AA6D91'
NUMBER = '#6897BB'
STRING = '#6aab73'
COMMENT = '#808080'

CALL = r'\b\w+(?=\s*\()'
CAPITALISED = r'\b[A-Z]\w*\b'
NUMERIC = (r'\b(?:0x[\da-fA-F_]+|0b[01_]+|0o[0-7_]+|\d[\d_]*(?:\.\d[\d_]*)?'
           r'(?:[eE][+-]?\d+)?)\w*')


def words(text):
    return r'\b(?:' + '|'.join(text.split()) + r')\b'


def code_rules(keywords, types='', *extra):
    """Rules for a C-like language, later rules winning."""
    return (
        (CALL, FUNCTION),
        (CAPITALISED, TYPE),
        (words(types), TYPE),
        (words(keywords), KEYWORD),
        *extra,
        (NUMERIC, NUMBER),
    )


def make_format(color):
    fmt = QTextCharFormat()
    fmt.setForeground(QColor(color))
    return fmt


class RegexHighlighter(QSyntaxHighlighter):
    """Colours each of `rules` in order, later ones winning, then comments
    and strings over them. A `multiline` (opener, closer, color) span can
    continue over lines. `sticky_scope` matches the lines that open a scope,
    frozen at the top of the editor while scrolled inside it: by indentation,
    or by the length of its first group, like a markdown heading level."""
    associated_extensions = []
    sticky_scope = r'\{\s*(?://.*)?$'
    rules = ()
    line_comment = '//'
    quotes = '"\''
    multiline = ((r'/\*', r'\*/', COMMENT),)

    def __init__(self, parent=None, workflow_settings=None):
        super().__init__(parent)
        self.compiled_rules = [
            (re.compile(p), make_format(c)) for p, c in self.rules
        ]
        tokens = [
            f'(?P<m{i}>{opener})'
            for i, (opener, _, _) in enumerate(self.multiline, 1)
        ]
        if self.line_comment:
            tokens.append(f'(?P<comment>(?:{self.line_comment}).*)')
        if self.quotes:
            tokens.append('(?P<string>' + '|'.join(
                rf'{q}(?:[^{q}\\]|\\.)*{q}?' for q in self.quotes) + ')')
        self.token = re.compile('|'.join(tokens) or '(?!)')
        self.closers = {
            i: (re.compile(r'(?:\\.|.)*?' + closer),
                make_format(color))
            for i, (_, closer, color) in enumerate(self.multiline, 1)
        }
        self.formats = {
            'comment': make_format(COMMENT), 'string': make_format(STRING),
        }

    def highlightBlock(self, text):
        for pattern, fmt in self.compiled_rules:
            for m in pattern.finditer(text):
                self.setFormat(m.start(), m.end() - m.start(), fmt)

        # state n > 0: inside the nth multiline span
        self.setCurrentBlockState(0)
        state, start, pos = self.previousBlockState(), 0, 0
        while True:
            if state <= 0:
                m = self.token.search(text, pos)
                if not m:
                    return
                start, pos = m.start(), m.end()
                if m.lastgroup in self.formats:
                    self.setFormat(
                        start, pos - start, self.formats[m.lastgroup])
                else:
                    state = int(m.lastgroup[1:])
                continue
            closer, fmt = self.closers[state]
            end = closer.match(text, pos)
            if not end:
                self.setFormat(start, len(text) - start, fmt)
                self.setCurrentBlockState(state)
                return
            self.setFormat(start, end.end() - start, fmt)
            state, pos = 0, end.end()
