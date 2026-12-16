from gui.highlighters import KEYWORD, RegexHighlighter, code_rules


class RHighlighter(RegexHighlighter):
    associated_extensions = ['r']
    line_comment = '#'
    multiline = ()
    rules = code_rules(
        'break else for function if in library next repeat require return '
        'while TRUE FALSE NULL Inf NaN NA NA_integer_ NA_real_ '
        'NA_character_',
        '',
        (r'<<?-|->>?', KEYWORD),
    )
