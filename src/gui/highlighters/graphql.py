from gui.highlighters import (
    DECORATOR, SELF, STRING, RegexHighlighter, code_rules,
)


class GraphqlHighlighter(RegexHighlighter):
    associated_extensions = ['graphql', 'gql']
    line_comment = '#'
    quotes = '"'
    multiline = (('"""', '"""', STRING),)
    rules = code_rules(
        'directive enum extend false fragment implements input interface '
        'mutation null on query repeatable scalar schema subscription true '
        'type union',
        '',
        (r'\$\w+', SELF),
        (r'@\w+', DECORATOR),
    )
