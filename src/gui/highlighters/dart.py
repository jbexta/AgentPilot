from gui.highlighters import (
    COMMENT, DECORATOR, SELF, STRING, RegexHighlighter, code_rules, words,
)


class DartHighlighter(RegexHighlighter):
    associated_extensions = ['dart']
    multiline = (
        (r'/\*', r'\*/', COMMENT),
        ('"""', '"""', STRING),
        ("'''", "'''", STRING),
    )
    rules = code_rules(
        'abstract as assert async await base break case catch class const '
        'continue covariant default deferred do else enum export extends '
        'extension external factory false final finally for get hide if '
        'implements import in interface is late library mixin new null on '
        'operator part required rethrow return sealed set show static '
        'switch sync throw true try typedef var when while with yield',
        'bool double dynamic int num void',
        (words('this super'), SELF),
        (r'@\w+', DECORATOR),
    )
