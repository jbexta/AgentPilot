from core.managers.modules import ModulesController

# A line of each syntax the highlighters know, so every one formats some.
SAMPLE_TEXT = '\n'.join((
    '<tag attr="value">{{ block }}</tag>',
    '{"key": [1, true, null]}',
    'def function(arg):  # comment',
    '    return "string" + str(42)',
    'size(items) > 0 && name == "value"',
    'FROM python:3.11',
    'diff --git a/file b/file',
    '@@ -1 +1 @@',
    '-removed',
    '+added',
))


class HighlightersController(ModulesController):
    def __init__(self, system):
        super().__init__(
            system,
            module_type='highlighters',
            load_to_path='gui.highlighters',
            class_based=True,
            inherit_from='QSyntaxHighlighter',
            description="Syntax highlighting modules",
            long_description="Define the syntax highlighting of text areas for different files and languages"
        )

    def test_all(self, main):
        """Test every highlighter and return each one's ``(status, info)``
        result by name."""
        from gui.tests import test_modules
        return test_modules(self, main, self.run_highlighter_test)

    def run_highlighter_test(self, name, cls, main, ui):
        """A highlighter is a ``QSyntaxHighlighter`` built on a document,
        as ``Text`` fields build it. It highlights any text without
        raising, and formats some of the sample text."""
        from PySide6.QtGui import QSyntaxHighlighter, QTextDocument
        from gui.tests import run_own_hook

        assert issubclass(cls, QSyntaxHighlighter), (
            f"{cls.__name__} isn't a QSyntaxHighlighter"
        )

        def highlight():
            document = QTextDocument(main)
            highlighter = cls(document, None)
            document.setPlainText(SAMPLE_TEXT)
            highlighter.rehighlight()
            # Qt swallows what highlightBlock raises when it calls it
            for line in ('', *SAMPLE_TEXT.split('\n')):
                highlighter.highlightBlock(line)
            formatted = sum(
                len(document.findBlockByNumber(number).layout().formats())
                for number in range(document.blockCount())
            )
            return document, highlighter, formatted

        document, highlighter, formatted = ui.run_on_main(highlight)
        try:
            assert formatted, f"{cls.__name__} formatted none of the sample text"
            run_own_hook(highlighter, main, ui)
        finally:
            ui.run_on_main(document.deleteLater)
