import faulthandler
import io
import os
import re
import sys
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar

from PySide6.QtCore import qInstallMessageHandler

from utils.filesystem import get_application_path

_chunks = deque(maxlen=50000)
_stdout_capture = ContextVar('stdout_capture', default=None)
crash_log_path = None

CRASH_MARKER = 'Fatal Python error: '
FAULT_DUMP_LINE = re.compile(
    r'(|Fatal Python error: .*|Python runtime state: .*|(Current thread|Thread) 0x\w+ .*'
    r'|Stack \(most recent call first\):|  .*|Extension modules: .*)$'
)


class Tee:
    """Mirrors writes to a stream into the log file and in-memory log."""
    def __init__(self, stream, log_file, capture=None):
        self.stream = stream
        self.log_file = log_file
        self.capture = capture

    def write(self, data):
        buffer = self.capture.get() if self.capture else None
        if buffer is not None:
            return buffer.write(data)
        _chunks.append(data)
        try:
            self.log_file.write(data)
        except OSError:  # shared folders (e.g. vboxsf) can reject writes
            pass
        # Windowed executables have no console, so the stream can be None
        return self.stream.write(data) if self.stream else len(data)

    def flush(self):
        try:
            self.log_file.flush()
        except OSError:
            pass
        if self.stream:
            self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream or self.log_file, name)


def start():
    global crash_log_path
    log_path = os.path.join(get_application_path(), 'run.log')
    if os.path.exists(log_path):
        with open(log_path, encoding='utf-8', errors='replace') as f:
            lines = f.read().splitlines()
        markers = [i for i, line in enumerate(lines) if line.startswith(CRASH_MARKER)]
        if markers and all(FAULT_DUMP_LINE.match(line) for line in lines[markers[-1]:]):
            crash_log_path = os.path.join(get_application_path(), 'crash.log')
            os.replace(log_path, crash_log_path)
    log_file = open(log_path, 'w', buffering=1, encoding='utf-8')
    sys.stdout = Tee(sys.stdout, log_file, _stdout_capture)
    sys.stderr = Tee(sys.stderr, log_file)
    # faulthandler.enable(log_file)
    # Test runs: run.log is overwritten by the next launch, so send crash
    # dumps to the real stderr, which run_tests.sh tees to run_tests.log.
    if os.environ.get('AP_RUN_TESTS') and sys.__stderr__:
        faulthandler.enable(sys.__stderr__)
    else:
        faulthandler.enable(log_file)
    qInstallMessageHandler(lambda mode, context, msg: print(msg, file=sys.stderr))


@contextmanager
def capture_stdout():
    """Captures stdout written by the current thread or task only."""
    buffer = io.StringIO()
    token = _stdout_capture.set(buffer)
    try:
        yield buffer
    finally:
        _stdout_capture.reset(token)


def tail(lines):
    return '\n'.join(''.join(_chunks).splitlines()[-lines:])
