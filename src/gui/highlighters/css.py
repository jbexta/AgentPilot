from gui.highlighters import (
    CALL, DECORATOR, FUNCTION, KEYWORD, NUMBER, SELF, TYPE, RegexHighlighter,
)


class CssHighlighter(RegexHighlighter):
    associated_extensions = ['css', 'scss', 'less', 'qss']
    line_comment = r'(?<![:\w])//'
    rules = (
        (r'[.#][a-zA-Z_][\w-]*', TYPE),
        (r'(?<![\w-])[a-z-]+(?=\s*:(?!:)[^{]*(?:;|$))', KEYWORD),
        (CALL, FUNCTION),
        (r'\b\d+(?:\.\d+)?(?:[a-z]+|%)?|#[\da-fA-F]{3,8}\b', NUMBER),
        (r'@[\w-]+|\$[\w-]+', DECORATOR),
        (r'!important', SELF),
    )
