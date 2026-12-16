from gui.highlighters import (
    COMMENT, FUNCTION, KEYWORD, NUMBER, NUMERIC, STRING, TYPE,
    RegexHighlighter, words,
)


class LogHighlighter(RegexHighlighter):
    associated_extensions = ['log']
    line_comment = None
    quotes = '"'
    multiline = ()
    rules = (
        (NUMERIC, NUMBER),
        (r'\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?'
         r'|\b\d{2}:\d{2}:\d{2}(?:[.,]\d+)?', TYPE),
        ('(?i)' + words('debug trace'), COMMENT),
        ('(?i)' + words('info notice'), STRING),
        ('(?i)' + words('warn warning'), KEYWORD),
        ('(?i)' + words('error critical fatal exception')
         + r'|^Traceback.*|^\w*(?:Error|Exception)\b.*', FUNCTION),
    )
