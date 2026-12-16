from gui.highlighters import (
    COMMENT, FUNCTION, KEYWORD, NUMBER, NUMERIC, SELF, STRING, TYPE,
    RegexHighlighter, words,
)


class PowershellHighlighter(RegexHighlighter):
    associated_extensions = ['ps1', 'psm1', 'psd1']
    line_comment = '#'
    multiline = (('<#', '#>', COMMENT), ('@"', '^"@', STRING))
    rules = (
        (r'\b[A-Za-z]+-[A-Za-z]\w*', FUNCTION),
        (r'\[[\w.]+\]', TYPE),
        ('(?i)' + words(
            'begin break catch class continue data do dynamicparam else '
            'elseif end enum exit filter finally for foreach function if in '
            'param process return switch throw trap try until using while'
        ), KEYWORD),
        (r'(?i)-(?:eq|ne|gt|ge|lt|le|like|notlike|match|notmatch|contains|'
         r'notcontains|in|notin|and|or|not|xor|replace|split|join|is|isnot|'
         r'as|f)\b', KEYWORD),
        (NUMERIC, NUMBER),
        (r'\$\{[^}]*\}|\$[\w:]+', SELF),
    )
