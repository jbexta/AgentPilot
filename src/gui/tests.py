"""Background test runner that walks every controller's ``test_all``."""

import faulthandler
import importlib.util
import inspect
import json
import pkgutil
import shutil
import sys
import time
import traceback
from collections import Counter
from contextlib import contextmanager
from functools import cache, partial
from pathlib import Path
from types import SimpleNamespace
from unittest import SkipTest

import pyautogui
from PySide6.QtCore import QRunnable, Qt
from PySide6.QtWidgets import QWidget

from gui import demo, system
from gui.gui_utils.layouts import CVBoxLayout

TESTS_DIR = Path(__file__).resolve().parents[2] / 'tests'
TEST_INPUT_SPEED = 6
TEST_HANG_DUMP_SECONDS = 300
SCAFFOLDED_TEST = 'Scaffolded_Test'
UI_HELPERS = (
    'click_widget', 'hover_widget', 'type_text', 'get_widget_coords',
    'click_coords', 'click_tree_item_cell', 'move_mouse', 'resolve_widget',
    'wait_until', 'wait_for_modal', 'confirm', 'press', 'hotkey',
    'click_tab', 'dismiss_modals', 'tree_names', 'choose_menu_action',
)
# The step failures of each hook being run, innermost last; see run_hook.
_hook_failures = []
# Tracebacks of the exceptions nothing caught (raised in a Qt slot or an
# async slot), which only get printed; see run_test.
_uncaught_errors = []


def record_uncaught_errors():
    """Record every exception that reaches ``sys.excepthook``, so the test
    it was raised in fails."""
    printing_hook = sys.excepthook

    def hook(exc_type, exc, tb):
        _uncaught_errors.append(
            ''.join(traceback.format_exception(exc_type, exc, tb)))
        printing_hook(exc_type, exc, tb)

    sys.excepthook = hook


@cache
def _load_mirror(module_name):
    """Load ``tests/<module path>.py`` for a dotted source module name."""
    path = TESTS_DIR.joinpath(*module_name.split('.')).with_suffix('.py')
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location(
        f'_test_mirror.{module_name}', path
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def module_class(module_name):
    """The class a module is registered by: the one marked with
    ``set_module_type``, else the first one it defines."""
    classes = [
        obj for obj in vars(sys.modules[module_name]).values()
        if inspect.isclass(obj) and obj.__module__ == module_name
    ]
    marked = [cls for cls in classes if '_ap_module_type' in vars(cls)]
    return next(iter(marked or classes), None)


def find_test_hook(obj):
    """Return the ``Scaffolded_Test(self, main, ui)`` hook for ``obj``.

    It lives in the file under ``tests/`` mirroring the source path of a
    module, and tests that module's class. The MRO is walked so a
    subclass's own hook beats an inherited one.
    """
    for cls in type(obj).__mro__:
        hook = getattr(_load_mirror(cls.__module__), SCAFFOLDED_TEST, None)
        if callable(hook) and cls is module_class(cls.__module__):
            return lambda main, ui: run_hook(partial(hook, obj, main, ui))
    return None


def raise_failures(failures, what):
    """Raise the ``(label, traceback)`` failures together, if any."""
    if failures:
        blocks = "\n".join(
            f"--- {label} ---\n{tb.rstrip()}" for label, tb in failures
        )
        raise AssertionError(f"{len(failures)} {what} failed:\n{blocks}")


def run_test(test):
    """Run ``test()`` and return its ``(status, info)`` result.

    The status is ``'skip'`` when it returns ``'skip'`` or raises
    ``SkipTest``, ``'fail'`` when it raises or the app raised an exception
    that nothing caught while it ran, else ``'pass'``.
    """
    # Dumps every thread's stack if a test hangs.
    faulthandler.dump_traceback_later(TEST_HANG_DUMP_SECONDS)
    _uncaught_errors.clear()
    try:
        status = 'skip' if test() == 'skip' else 'pass'
    except InterruptedError:  # user stopped the run
        raise
    except SkipTest:
        status = 'skip'
    except Exception as exc:
        name = type(exc).__name__
        message = str(exc).partition('\n')[0]
        frame = traceback.extract_tb(exc.__traceback__)[-1]
        ref = f"{Path(frame.filename).name}:{frame.lineno}"
        return 'fail', {
            'type': name,
            'summary': f"{name}: {message} ({ref})",
            'traceback': traceback.format_exc(),
        }
    finally:
        faulthandler.cancel_dump_traceback_later()
    if _uncaught_errors:
        message = _uncaught_errors[-1].strip().rpartition('\n')[2]
        return 'fail', {
            'type': 'UncaughtError',
            'summary': f"{len(_uncaught_errors)} uncaught: {message}",
            'traceback': '\n'.join(_uncaught_errors),
        }
    return status, None


def run_hook(call):
    """Run the hook ``call()``. Its ``with ui.feature()`` steps record
    their failures instead of raising, so the steps after them still run,
    and the failures are raised together at the end.
    """
    failures = []
    _hook_failures.append(failures)
    try:
        call()
    except InterruptedError:  # user stopped the run
        raise
    except SkipTest:
        if not failures:
            raise
    except Exception:
        if not failures:
            raise
        failures.append(('setup', traceback.format_exc()))
    finally:
        _hook_failures.pop()
    raise_failures(failures, 'step(s)')


def run_own_hook(obj, main, ui):
    """Run the ``Scaffolded_Test`` of ``obj``'s module, if it has one."""
    hook = find_test_hook(obj)
    if hook is not None:
        hook(main, ui)


def test_modules(controller, main, test):
    """Run the scaffold ``test(name, cls, main, ui)`` on each of ``controller``'s
    modules and return each one's ``(status, info)`` result by name."""
    ui = make_ui(main)
    results = {}
    for name, cls in controller.get_modules(fetch_keys=('name', 'class')):
        label = f"{controller.module_type}: {name}"
        print(f"TESTING {label}")
        main._test_overlay.show_status(f"Testing {label}")
        results[name] = run_test(partial(test, name, cls, main, ui))
        demo.dismiss_modals()
    return results


@contextmanager
def scratch_window(main, build):
    """Show the widget ``build(window)`` makes in a window over the main
    one, for a test of a widget that isn't on any page."""
    def open_window():
        window = QWidget(main, Qt.Window | Qt.WindowStaysOnTopHint)
        window.setWindowTitle('AgentPilot Tests')
        widget = build(window)
        CVBoxLayout(window).addWidget(widget)
        window.resize(420, 320)
        window.move(main.geometry().center() - window.rect().center())
        window.show()
        return window, widget

    window, widget = demo._run_on_main(open_window)
    try:
        demo.wait_until(window.isVisible,
                        message="The test window didn't open")
        time.sleep(0.3)  # let the window manager place it
        yield widget
    finally:
        demo.dismiss_modals()
        demo._run_on_main(window.close)
        demo._run_on_main(window.deleteLater)


def run_media_preview_test(main, ui, name):
    """A media preview is the class ``get_media_preview_class`` gives for
    the media type its module is named after, and is shown from a file
    with ``set_filepath``."""
    from utils.media import get_media_preview_class
    cls = module_class(
        importlib.import_module(f'gui.media_previews.{name}').__name__)
    assert get_media_preview_class(media_type=name) is cls, (
        f"get_media_preview_class({name!r}) isn't {cls.__name__}"
    )
    assert callable(getattr(cls, 'set_filepath', None)), (
        f"{cls.__name__} has no set_filepath()"
    )
    with scratch_window(main, lambda window: cls(parent=window)) as preview:
        demo.wait_until(preview.isVisible,
                        message=f"{cls.__name__} isn't visible when shown")
        run_own_hook(preview, main, ui)


def test_media_previews(main):
    """Run the scaffold test of each module in ``gui.media_previews`` and
    return each one's ``(status, info)`` result by name."""
    import gui.media_previews
    ui = make_ui(main)
    results = {}
    for module in pkgutil.iter_modules(gui.media_previews.__path__):
        print(f"TESTING media_previews: {module.name}")
        main._test_overlay.show_status(f"Testing {module.name} preview")
        results[module.name] = run_test(
            partial(run_media_preview_test, main, ui, module.name))
        demo.dismiss_modals()
    return results


def collect_config_widgets(root):
    """``root`` and every ConfigWidget under it, popups included."""
    from gui.widgets.config_widget import ConfigWidget
    found = [root] if isinstance(root, ConfigWidget) else []
    return found + root.findChildren(ConfigWidget)


def owned_hooked_widgets(root):
    """The hooked widgets under ``root`` that no other hooked widget owns.

    A hooked widget owns its subtree: hooked descendants run only if its
    hook calls ``ui.test_widgets`` on them (e.g. ConfigDBTree on its
    config_widget, ConfigPages on each page), so nothing runs twice and
    children run while actually visible.
    """
    hooked = [w for w in collect_config_widgets(root) if find_test_hook(w)]
    if root in hooked:
        return [root]

    def ancestors(w):
        while (w := w.parentWidget()) is not None and w is not root:
            yield w

    return [w for w in hooked if not any(a in hooked for a in ancestors(w))]


def make_ui(main):
    """The input helpers passed to every test as ``ui``."""

    # Returns how many hooks actually ran; a hook that raises
    # ``SkipTest`` (nothing it can test here) doesn't count.
    def test_widgets(root, main_arg):
        failures = []
        ran = 0
        for w in demo._run_on_main(lambda: owned_hooked_widgets(root)):
            try:
                find_test_hook(w)(main_arg, ui)
                ran += 1
            except InterruptedError:  # user stopped the run
                raise
            except SkipTest as exc:
                print(f"  skipped {type(w).__name__}: {exc}")
            except Exception:
                failures.append((type(w).__name__, traceback.format_exc()))
            finally:
                demo.dismiss_modals()
        raise_failures(failures, 'widget test(s)')
        return ran

    @contextmanager
    def feature(path):
        """``with ui.feature(path):`` is the step testing the feature at
        ``path`` in ``features.yaml``, e.g. ``'GUI/Pages/System'``. A
        failure in it is recorded for run_hook, and the hook carries on.
        """
        failures = _hook_failures[-1]
        print(f"  step: {path}")
        main._test_overlay.show_status(f'Testing {path}')
        try:
            yield
        except (InterruptedError, SkipTest):
            raise
        except Exception:
            failures.append((f'step {path!r}', traceback.format_exc()))
            demo.dismiss_modals()

    ui = SimpleNamespace(
        **{name: getattr(demo, name) for name in UI_HELPERS},
        run_on_main=demo._run_on_main,
        test_widgets=test_widgets,
        feature=feature,
    )
    return ui


def run_generic_tests(main, only=None):
    """Run each ``test_<name>(main, ui)`` of every file under ``tests/``,
    ``main_test.py`` first. These test things that aren't tied to a
    module's class, unlike a file's ``Scaffolded_Test``. With ``only``,
    just those whose file stem or ``<name>`` is in it.

    A test outside ``main_test.py`` is reported with its file's dotted
    path, e.g. ``gui.pages.system.<name>``.
    """
    main_test = TESTS_DIR / 'main_test.py'
    paths = sorted(TESTS_DIR.rglob('*.py'), key=lambda p: (p != main_test, p))
    ui = make_ui(main)
    results = {}
    unmatched = set(only or ())
    for path in paths:
        module_name = '.'.join(path.relative_to(TESTS_DIR).with_suffix('').parts)
        loaded = run_test(partial(_load_mirror, module_name))
        if loaded[0] == 'fail':
            results[module_name] = loaded
            continue
        prefix = '' if path == main_test else f'{module_name}.'
        for attr, fn in list(vars(_load_mirror(module_name)).items()):
            if not (attr.startswith('test_') and inspect.isfunction(fn)):
                continue
            test_name = attr.removeprefix('test_')
            if only and not {path.stem, test_name} & set(only):
                continue
            unmatched -= {path.stem, test_name}
            name = prefix + test_name
            print(f"TESTING: {name}")
            main._test_overlay.show_status(f"Testing {name}")
            demo.dismiss_modals()
            results[name] = run_test(partial(run_hook, partial(fn, main, ui)))
            demo.dismiss_modals()
    for name in unmatched:
        summary = f"No page or generic test named {name!r}"
        results[name] = ('fail', {'type': 'LookupError', 'summary': summary,
                                  'traceback': summary})
    return results


class TestRunnable(QRunnable):
    """Run every controller's ``test_all``, then the generic tests.

    Mirrors :class:`gui.demo.DemoRunnable` so :py:meth:`gui.main.Main.run_tests`
    can use the same boot mechanism (DB swap + ``init_app`` + thread pool
    dispatch) that the demo uses.
    """

    def __init__(self, main, overlay, only=None):
        super().__init__()
        demo.start_main_pump()
        demo.enable_esc_cancel()
        record_uncaught_errors()
        demo.INPUT_SPEED = TEST_INPUT_SPEED
        pyautogui.PAUSE = 0.1 / TEST_INPUT_SPEED
        self.main = main
        self.overlay = overlay
        # When set, restrict the run to these: each is a suite (a module
        # type, ``media_previews`` or ``main_test``), the name of a page,
        # or a generic test's file stem or name.
        self.only = only

    def run(self):
        self.main._last_test_failures = 1
        try:
            demo.wait_until(self.main.main_pages.isVisible, timeout=60)
            time.sleep(0.5)  # let layout settle
            self._report(self._run_all())
        except InterruptedError:
            print("\nTests stopped by user.")
            self.main._last_test_failures = 1
        except Exception:
            self.main._last_test_failures = 1
            traceback.print_exc()
        finally:
            demo.INPUT_SPEED = 1
            pyautogui.PAUSE = 0.1
            self.overlay.finish()
            # if self.on_finished:
            #     # QTimer.singleShot(0, self.on_finished)
            #     # A timer started on this worker never fires (no event loop).
            #     from gui.demo import post_to_main
            #     post_to_main(self.on_finished)

    def _run_all(self):
        controllers = system.manager.modules.type_controllers
        suites = {
            mtype: controller.test_all
            for mtype, controller in controllers.items()
            if hasattr(controller, 'test_all')
        }
        suites['media_previews'] = test_media_previews
        suites['main_test'] = run_generic_tests
        if self.only is None:
            return {name: run(self.main) for name, run in suites.items()}
        results = {
            name: run(self.main)
            for name, run in suites.items() if name in self.only
        }
        pages = {name.lower() for name in
                 controllers['pages'].get_modules(fetch_keys=('name',))}
        names = [name for name in self.only if name not in suites]
        page_names = [name for name in names if name.lower() in pages]
        test_names = [name for name in names if name.lower() not in pages]
        if page_names:
            results['pages'] = suites['pages'](self.main, only=page_names)
        if test_names and 'main_test' not in results:
            results['main_test'] = run_generic_tests(self.main,
                                                     only=test_names)
        return results

    def _report(self, results):
        counts = Counter(
            status for modules in results.values()
            for status, _ in modules.values()
        )
        term_cols = shutil.get_terminal_size((100, 20)).columns

        lines = []
        tracebacks = []
        for mtype, modules in results.items():
            if not modules:
                continue
            rows = [
                (status.upper(), name, info['summary'] if info else '')
                for name, (status, info) in modules.items()
                if status != 'skip'
            ]
            skips = [
                name for name, (status, _) in modules.items()
                if status == 'skip'
            ]
            lines.append(f"\n[{mtype}]")
            if rows:
                lines += self._render_table(rows, max_width=term_cols)
            else:
                lines.append("  (no tests run)")
            if skips:
                lines.append(f"  skipped ({len(skips)}): {', '.join(skips)}")
            tracebacks += [
                f"\n--- {mtype}.{name} traceback ---\n"
                f"{info['traceback'].rstrip()}"
                for name, (status, info) in modules.items()
                if status == 'fail' and info['type'] != 'AssertionError'
            ]

        summary = (
            f"Summary: {counts['pass']}/{counts.total()} passed, "
            f"{counts['fail']} failed"
        )
        if counts['skip']:
            summary += f", {counts['skip']} skipped"
        print("\n".join([*lines, *tracebacks, "", summary]))

        self.main._last_test_failures = counts['fail'] or int(not counts['pass'])

        try:
            TESTS_DIR.mkdir(exist_ok=True)
            (TESTS_DIR / 'last_run.json').write_text(json.dumps(
                {mtype: {name: {'status': status, 'error': info}
                         for name, (status, info) in modules.items()}
                 for mtype, modules in results.items()},
                indent=2,
                default=str,
            ))
        except OSError as exc:
            print(f"(could not write tests/last_run.json: {exc})")

    @staticmethod
    def _render_table(rows, max_width=100):
        headers = ('Status', 'Module', 'Detail')
        widths = [max(map(len, column)) for column in zip(headers, *rows)]
        # Cap Detail so the table fits: borders and padding take 10 chars.
        budget = max(10, max_width - 10 - widths[0] - widths[1])
        widths[2] = min(widths[2], budget)

        def fmt(row):
            cells = (
                (cell if len(cell) <= w else cell[:w - 1] + '…').ljust(w)
                for cell, w in zip(row, widths)
            )
            return f"│ {' │ '.join(cells)} │"

        def rule(left, joint, right):
            return left + joint.join('─' * (w + 2) for w in widths) + right

        return [
            rule('┌', '┬', '┐'),
            fmt(headers),
            rule('├', '┼', '┤'),
            *map(fmt, rows),
            rule('└', '┴', '┘'),
        ]
