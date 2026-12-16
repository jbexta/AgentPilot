from gui.highlighters import (
    CALL, FUNCTION, KEYWORD, NUMBER, NUMERIC, TYPE, RegexHighlighter, words,
)


class SqlHighlighter(RegexHighlighter):
    associated_extensions = ['sql']
    line_comment = '--'
    quotes = '\'"`'
    rules = (
        (CALL, FUNCTION),
        ('(?i)' + words(
            'bigint blob boolean char date datetime decimal double float '
            'integer int json numeric real text timestamp varchar'), TYPE),
        ('(?i)' + words(
            'add all alter and as asc autoincrement begin between by cascade '
            'case check commit constraint create cross default delete desc '
            'distinct drop else end except exists foreign from full glob '
            'group having if in index inner insert intersect into is join '
            'key left like limit not null offset on or order outer over '
            'partition pragma primary recursive references rename replace '
            'returning right rollback select set table then transaction '
            'trigger union unique update using values view when where with '
            'without'), KEYWORD),
        (NUMERIC, NUMBER),
    )
