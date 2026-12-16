from gui.highlighters import (
    KEYWORD, NUMBER, NUMERIC, SELF, STRING, TYPE, RegexHighlighter, words,
)


class TomlHighlighter(RegexHighlighter):
    associated_extensions = ['toml']
    line_comment = '#'
    multiline = (('"""', '"""', STRING), ("'''", "'''", STRING))
    rules = (
        (NUMERIC, NUMBER),
        (words('true false inf nan'), SELF),
        (r'^\s*[\w.\-"\' ]+?(?=\s*=)', KEYWORD),
        (r'^\s*\[\[?[^\]]+\]\]?', TYPE),
    )
