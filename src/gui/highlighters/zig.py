from gui.highlighters import (
    FUNCTION, STRING, RegexHighlighter, code_rules,
)


class ZigHighlighter(RegexHighlighter):
    associated_extensions = ['zig']
    multiline = ()
    rules = code_rules(
        'addrspace align allowzero and anyframe anytype asm async await '
        'break callconv catch comptime const continue defer else enum '
        'errdefer error export extern false fn for if inline linksection '
        'noalias noinline nosuspend null opaque or orelse packed pub resume '
        'return struct suspend switch test threadlocal true try undefined '
        'union unreachable usingnamespace var volatile while',
        r'[iu]\d+ isize usize f16 f32 f64 f80 f128 bool void noreturn type '
        'anyerror anyopaque comptime_int comptime_float',
        (r'@\w+', FUNCTION),
        (r'\\\\.*', STRING),
    )
