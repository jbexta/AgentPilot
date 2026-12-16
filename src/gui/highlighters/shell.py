from gui.highlighters import (
    FUNCTION, KEYWORD, NUMBER, NUMERIC, SELF, RegexHighlighter, words,
)


class ShellHighlighter(RegexHighlighter):
    associated_extensions = ['sh', 'bash', 'zsh']
    line_comment = r'(?<![\w$#{])#'
    multiline = ()
    rules = (
        (words(
            'alias cd echo eval exec exit printf read set shift source test '
            'trap unset'), FUNCTION),
        (words(
            'case do done elif else esac export fi for function if in local '
            'return select then time until while'), KEYWORD),
        (NUMERIC, NUMBER),
        (r'\$\{[^}]*\}|\$\w+|\$[@#?$!*-]', SELF),
    )
