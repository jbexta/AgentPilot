from gui.highlighters import DECORATOR, RegexHighlighter, code_rules


class CHighlighter(RegexHighlighter):
    associated_extensions = ['c', 'h']
    rules = code_rules(
        'auto break case const continue default do else enum extern for goto '
        'if inline register restrict return sizeof static struct switch '
        'typedef union volatile while NULL true false',
        'void char short int long float double signed unsigned bool size_t '
        'ssize_t ptrdiff_t int8_t int16_t int32_t int64_t uint8_t uint16_t '
        'uint32_t uint64_t FILE',
        (r'^\s*#\s*\w+', DECORATOR),
    )
