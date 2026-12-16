from gui.highlighters import COMMENT, STRING, RegexHighlighter, code_rules


class GoHighlighter(RegexHighlighter):
    associated_extensions = ['go']
    multiline = ((r'/\*', r'\*/', COMMENT), ('`', '`', STRING))
    rules = code_rules(
        'break case chan const continue default defer else fallthrough for '
        'func go goto if import interface map package range return select '
        'struct switch type var true false nil iota',
        'any bool byte complex64 complex128 error float32 float64 int int8 '
        'int16 int32 int64 rune string uint uint8 uint16 uint32 uint64 '
        'uintptr',
    )
