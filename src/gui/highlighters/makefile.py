from gui.highlighters import (
    DECORATOR, FUNCTION, KEYWORD, SELF, TYPE, RegexHighlighter, words,
)


class MakefileHighlighter(RegexHighlighter):
    associated_extensions = ['mk', 'makefile', 'gnumakefile']
    line_comment = '#'
    multiline = ()
    rules = (
        (r'^[\w.%/ -]+?(?=\s*::?(?!=))', FUNCTION),
        (r'^\s*(?:export\s+)?[\w.]+(?=\s*[:?+!]?=)', TYPE),
        (r'^-?' + words(
            'define endef else endif export ifdef ifeq ifndef ifneq include '
            'override sinclude unexport vpath'), KEYWORD),
        (r'^\.[A-Z_]+', DECORATOR),
        (r'\$\([^)]*\)|\$\{[^}]*\}|\$[@<^?*%+|]', SELF),
    )
