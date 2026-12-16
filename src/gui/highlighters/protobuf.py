from gui.highlighters import RegexHighlighter, code_rules


class ProtobufHighlighter(RegexHighlighter):
    associated_extensions = ['proto']
    rules = code_rules(
        'edition enum extend extensions false import map max message oneof '
        'option optional package public repeated required reserved returns '
        'rpc service stream syntax to true weak',
        'bool bytes double fixed32 fixed64 float int32 int64 sfixed32 '
        'sfixed64 sint32 sint64 string uint32 uint64',
    )
