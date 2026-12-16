from gui.highlighters import (
    COMMENT, DECORATOR, SELF, STRING, RegexHighlighter, code_rules, words,
)


class JavascriptHighlighter(RegexHighlighter):
    associated_extensions = ['js', 'mjs', 'cjs', 'jsx', 'ts', 'tsx']
    multiline = ((r'/\*', r'\*/', COMMENT), ('`', '`', STRING))
    rules = code_rules(
        'async await break case catch class const continue debugger default '
        'delete do else export extends false finally for from function get '
        'if import in instanceof let new null of return set static switch '
        'throw true try typeof undefined var void while with yield',
        'console document globalThis module require window',
        (words('this super'), SELF),
        (r'@\w+', DECORATOR),
    )
