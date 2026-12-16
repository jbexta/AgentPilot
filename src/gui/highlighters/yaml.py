from gui.highlighters import (
    COMMENT, DECORATOR, KEYWORD, NUMBER, NUMERIC, SELF, RegexHighlighter,
    words,
)


class YamlHighlighter(RegexHighlighter):
    associated_extensions = ['yaml', 'yml']
    sticky_scope = r'^\s*(?:- )?[^\s#][^#]*:\s*(?:#.*)?$'
    line_comment = r'(?:^|(?<=\s))#'
    multiline = ()
    rules = (
        (NUMERIC, NUMBER),
        (words('true false null yes no on off') + '|~', SELF),
        (r'[&*][\w-]+|!\S+', DECORATOR),
        (r'^\s*-(?=\s)', KEYWORD),
        (r'^\s*(?:-\s+)?[^\s#:][^#:]*?(?=\s*:(?:\s|$))', KEYWORD),
        (r'^(?:---|\.\.\.)', COMMENT),
    )
