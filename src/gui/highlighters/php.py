from gui.highlighters import (
    DECORATOR, SELF, RegexHighlighter, code_rules, words,
)


class PhpHighlighter(RegexHighlighter):
    associated_extensions = ['php']
    line_comment = r'//|#(?!\[)'
    rules = code_rules(
        'abstract and array as break callable case catch class clone const '
        'continue declare default do echo else elseif empty enddeclare '
        'endfor endforeach endif endswitch endwhile enum extends false final '
        'finally fn for foreach function global goto if implements include '
        'include_once instanceof insteadof interface isset list match '
        'namespace new null or print private protected public readonly '
        'require require_once return static switch throw trait true try '
        'unset use var while xor yield',
        'bool float int iterable mixed never object string void',
        (r'\$\w+|' + words('self parent'), SELF),
        (r'<\?php|\?>|#\[[^\]]*\]', DECORATOR),
    )
