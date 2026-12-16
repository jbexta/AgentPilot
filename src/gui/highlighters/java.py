from gui.highlighters import (
    COMMENT, DECORATOR, SELF, STRING, RegexHighlighter, code_rules, words,
)


class JavaHighlighter(RegexHighlighter):
    associated_extensions = ['java']
    multiline = ((r'/\*', r'\*/', COMMENT), ('"""', '"""', STRING))
    rules = code_rules(
        'abstract assert break case catch class const continue default do '
        'else enum extends final finally for goto if implements import '
        'instanceof interface native new package permits private protected '
        'public record return sealed static strictfp switch synchronized '
        'throw throws transient try var volatile while yield true false null',
        'boolean byte char double float int long short void',
        (words('this super'), SELF),
        (r'@\w+', DECORATOR),
    )
