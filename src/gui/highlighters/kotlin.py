from gui.highlighters import (
    COMMENT, DECORATOR, SELF, STRING, RegexHighlighter, code_rules, words,
)


class KotlinHighlighter(RegexHighlighter):
    associated_extensions = ['kt', 'kts']
    multiline = ((r'/\*', r'\*/', COMMENT), ('"""', '"""', STRING))
    rules = code_rules(
        'abstract actual annotation as break by catch class companion const '
        'constructor continue crossinline data do else enum expect external '
        'false final finally for fun get if import in infix init inline '
        'inner interface internal is lateinit noinline null object open '
        'operator out override package private protected public reified '
        'return sealed set suspend tailrec throw true try typealias val '
        'var vararg when where while',
        '',
        (words('this super it'), SELF),
        (r'@\w+', DECORATOR),
    )
