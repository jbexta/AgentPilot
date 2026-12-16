from gui.highlighters import (
    COMMENT, DECORATOR, FUNCTION, KEYWORD, SELF, STRING, TYPE,
    RegexHighlighter,
)


class MarkdownHighlighter(RegexHighlighter):
    associated_extensions = ['md', 'markdown']
    sticky_scope = r'^(#{1,6})\s'
    line_comment = None
    quotes = ''
    multiline = (('```', '```', STRING), ('<!--', '-->', COMMENT))
    rules = (
        (r'</?[a-zA-Z][^>]*>', DECORATOR),
        (r'^\s*(?:[-*+]|\d+\.)(?=\s)', KEYWORD),
        (r'^>.*', COMMENT),
        (r'!?\[[^\]]*\]\([^)]*\)', TYPE),
        (r'(?<!\*)\*[^*\s][^*]*\*(?!\*)|\b_[^_]+_\b', SELF),
        (r'\*\*[^*]+\*\*|__[^_]+__', FUNCTION),
        (r'`[^`]+`', STRING),
        (r'^#{1,6}\s.*', KEYWORD),
    )
