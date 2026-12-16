from gui.highlighters import (
    COMMENT, DECORATOR, SELF, RegexHighlighter, code_rules, words,
)


class RubyHighlighter(RegexHighlighter):
    associated_extensions = ['rb', 'rake', 'gemspec']
    line_comment = '#'
    sticky_scope = r'^\s*(?:class|module|def)\b'
    multiline = (('^=begin', '^=end', COMMENT),)
    rules = code_rules(
        'BEGIN END alias and attr_accessor attr_reader attr_writer begin '
        'break case class def do else elsif end ensure false for if in '
        'lambda module next nil not or proc puts raise redo require rescue '
        'retry return then true undef unless until when while yield',
        '',
        (r'@{1,2}\w+|' + words('self super'), SELF),
        (r'(?<!:):\w+', DECORATOR),
    )
