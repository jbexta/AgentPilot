from gui.highlighters import (
    KEYWORD, NUMBER, NUMERIC, SELF, TYPE, RegexHighlighter, words,
)


class IniHighlighter(RegexHighlighter):
    associated_extensions = ['ini', 'cfg', 'conf', 'env', 'properties']
    line_comment = r'^\s*[;#]'
    quotes = '"'
    multiline = ()
    rules = (
        (NUMERIC, NUMBER),
        ('(?i)' + words('true false yes no on off none null'), SELF),
        (r'^\s*(?:export\s+)?[^=:\s;#[][^=:]*?(?=\s*[=:])', KEYWORD),
        (r'^\s*\[[^\]]*\]', TYPE),
    )
