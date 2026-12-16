from gui.highlighters import (
    COMMENT, SELF, STRING, RegexHighlighter, code_rules, words,
)


class LuaHighlighter(RegexHighlighter):
    associated_extensions = ['lua']
    line_comment = '--'
    sticky_scope = r'\bfunction\b'
    multiline = (
        (r'--\[=*\[', r'\]=*\]', COMMENT),
        (r'\[=*\[', r'\]=*\]', STRING),
    )
    rules = code_rules(
        'and break do else elseif end false for function goto if in local '
        'nil not or repeat return then true until while',
        '',
        (words('self'), SELF),
    )
