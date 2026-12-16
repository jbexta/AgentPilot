from gui.highlighters import (
    DECORATOR, SELF, RegexHighlighter, code_rules, words,
)


class CsharpHighlighter(RegexHighlighter):
    associated_extensions = ['cs']
    rules = code_rules(
        'abstract as async await break case catch checked class const '
        'continue default delegate do else enum event explicit extern false '
        'finally fixed for foreach get goto if implicit in init interface '
        'internal is lock namespace nameof new null operator out override '
        'params private protected public readonly record ref return sealed '
        'set sizeof stackalloc static struct switch throw true try typeof '
        'unchecked unsafe using var virtual volatile when where while yield',
        'bool byte char decimal double dynamic float int long object sbyte '
        'short string uint ulong ushort void',
        (words('this base'), SELF),
        (r'^\s*\[[^\]]*\]', DECORATOR),
        (r'^\s*#\s*\w+', DECORATOR),
    )
