from gui.highlighters import (
    FUNCTION, KEYWORD, STRING, TYPE, RegexHighlighter,
)


class LatexHighlighter(RegexHighlighter):
    associated_extensions = ['tex', 'sty', 'cls', 'bib']
    line_comment = r'(?<!\\)%'
    quotes = ''
    multiline = ()
    rules = (
        (r'[{}\[\]]', TYPE),
        (r'\\[a-zA-Z@]+\*?|\\.', KEYWORD),
        (r'\\(?:begin|end)\{[^}]*\}', FUNCTION),
        (r'\$\$[^$]*\$\$|(?<![\\$])\$[^$]+\$', STRING),
    )
