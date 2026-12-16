from gui.highlighters import (
    COMMENT, DECORATOR, SELF, STRING, RegexHighlighter, code_rules, words,
)


class SwiftHighlighter(RegexHighlighter):
    associated_extensions = ['swift']
    multiline = ((r'/\*', r'\*/', COMMENT), ('"""', '"""', STRING))
    rules = code_rules(
        'actor any as associatedtype async await break case catch class '
        'continue default defer deinit do else enum extension fallthrough '
        'false fileprivate for func guard if import in init inout internal '
        'is let nil open operator private protocol public repeat rethrows '
        'return some static struct subscript switch throw throws true try '
        'typealias var where while',
        '',
        (words('self Self super'), SELF),
        (r'[@#]\w+', DECORATOR),
    )
