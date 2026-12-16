from gui.highlighters import (
    FUNCTION, KEYWORD, NUMBER, NUMERIC, SELF, RegexHighlighter, words,
)


class BatchHighlighter(RegexHighlighter):
    associated_extensions = ['bat', 'cmd']
    line_comment = r'(?:^|(?<=[\s&]))(?:(?i:@?rem)\b|::)'
    quotes = '"'
    multiline = ()
    rules = (
        ('(?i)' + words(
            'call cd chdir cls copy defined del dir do echo else endlocal '
            'enabledelayedexpansion equ errorlevel exist exit for geq goto '
            'gtr if in leq lss md mkdir move neq not nul off on pause popd '
            'pushd rd ren rmdir set setlocal shift start title type'
        ), KEYWORD),
        (NUMERIC, NUMBER),
        (r'^\s*:\w+', FUNCTION),
        (r'%~?\w+%?|%%~?\w|!\w+!', SELF),
    )
