from gui.highlighters import (
    COMMENT, STRING, RegexHighlighter, code_rules,
)


class HaskellHighlighter(RegexHighlighter):
    associated_extensions = ['hs', 'lhs']
    line_comment = '--'
    quotes = '"'
    multiline = ((r'\{-', '-}', COMMENT),)
    rules = code_rules(
        'as case class data default deriving do else forall foreign hiding '
        'if import in infix infixl infixr instance let mdo module newtype of '
        'qualified then type where',
        '',
        (r"'(?:\\.|[^'\\])'", STRING),
    )
