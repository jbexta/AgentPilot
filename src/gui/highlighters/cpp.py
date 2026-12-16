from gui.highlighters import (
    DECORATOR, SELF, RegexHighlighter, code_rules, words,
)


class CppHighlighter(RegexHighlighter):
    associated_extensions = ['cpp', 'cc', 'cxx', 'hpp', 'hh', 'hxx']
    rules = code_rules(
        'alignas alignof auto break case catch class concept const consteval '
        'constexpr const_cast continue co_await co_return co_yield decltype '
        'default delete do dynamic_cast else enum explicit export extern '
        'false final for friend goto if inline mutable namespace new noexcept '
        'nullptr operator override private protected public register '
        'reinterpret_cast requires return sizeof static static_assert '
        'static_cast struct switch template throw true try typedef typeid '
        'typename union using virtual volatile while',
        'void char char8_t char16_t char32_t wchar_t short int long float '
        'double signed unsigned bool size_t int8_t int16_t int32_t int64_t '
        'uint8_t uint16_t uint32_t uint64_t std string vector map set '
        'unique_ptr shared_ptr',
        (words('this'), SELF),
        (r'^\s*#\s*\w+', DECORATOR),
    )
