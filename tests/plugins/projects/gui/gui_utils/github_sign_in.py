"""The GitHub sign-in dialog, opened from the System page's GitHub account,
with GitHub's device flow, the keyring and the browser faked. Also the
GitHub fakes the other version control tests load with ``_load_mirror``."""
import asyncio
from contextlib import contextmanager
from types import SimpleNamespace

import aiohttp
import shiboken6
from keyring.errors import KeyringError, NoKeyringError
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication, QDialog

from gui.tests import _load_mirror
from plugins.projects.utils import github

fx = _load_mirror('plugins.projects.utils.vcs')

CODE = {
    'user_code': 'ZZZZ-1234',
    'verification_uri': 'https://github.com/login/device',
    'device_code': 'zz-device',
    'interval': 0,
}


def _raising(exc):
    async def fake(*args, **kwargs):
        raise exc
    return fake


@contextmanager
def _fake_github(token=None, approved=True, **fakes):
    """Fake GitHub and the keyring for the block, so nothing reaches either.

    Yields the state: the signed in ``token``, whether GitHub gives the
    code yet (``code_ready``) and the sign-in is ``approved`` yet, whether
    waiting for it was ``cancelled``, and the tokens ``signed_in``.
    ``fakes`` replace more of the ``github`` functions.
    """
    state = {'token': token, 'approved': approved, 'code_ready': True,
             'cancelled': False, 'signed_in': []}

    async def request_device_code():
        while not state['code_ready']:
            await asyncio.sleep(0.05)
        return dict(CODE)

    async def poll_token(device_code, interval):
        assert device_code == CODE['device_code'], device_code
        try:
            while not state['approved']:
                await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            state['cancelled'] = True
            raise
        return 'zz-token'

    async def sign_in(token):
        state['signed_in'].append(token)
        state['token'] = token
        return 'zz-user'

    async def sign_out():
        state['token'] = None

    async def get_token():
        return state['token']

    async def get_account():
        if not state['token']:
            return None
        return {'token': state['token'], 'login': 'zz-user'}

    not_faked = _raising(RuntimeError('This GitHub call is not faked'))
    with fx._patched(github, **{
        'request_device_code': request_device_code,
        'poll_token': poll_token,
        'sign_in': sign_in,
        'sign_out': sign_out,
        'get_token': get_token,
        'get_account': get_account,
        'get_login': not_faked,
        'get_identity': not_faked,
        'create_repo': not_faked,
        **fakes,
    }):
        yield state


def _find_dialog(title):
    return next((
        w for w in QApplication.topLevelWidgets()
        if isinstance(w, QDialog) and w.isVisible()
        and w.windowTitle() == title), None)


def _dialog(ui, title, timeout=10):
    """The dialog titled ``title``, once it opens."""
    return ui.wait_until(lambda: _find_dialog(title), timeout,
                         message=f"The {title} dialog didn't open")


def _closed(dialog):
    return not shiboken6.isValid(dialog) or not dialog.isVisible()


def _wait_closed(ui, dialog):
    ui.wait_until(lambda: _closed(dialog), timeout=10,
                  message="The dialog didn't close")


def _error(ui, dialog, text):
    """Wait until a form dialog shows the error ``text``."""
    ui.wait_until(
        lambda: not dialog.error_lbl.isHidden() and dialog.error_lbl.text() == text,
        timeout=15,
        message=f"{text!r} wasn't shown, the error is "
                f"{ui.run_on_main(dialog.error_lbl.text)!r}")


def test_github_sign_in(main, ui):
    ga = _load_mirror('plugins.projects.gui.widgets.github_account')
    account = ga._account(main, ui)
    with _fake_github(approved=False) as state:
        try:
            _sign_in_steps(ui, account, state)
        finally:
            ui.dismiss_modals()
            state['token'] = None
            ui.run_on_main(account.load)


def _open(ui, account):
    ui.click_widget(account.button)
    return _dialog(ui, 'Sign in to GitHub')


def _sign_in_steps(ui, account, state):
    with ui.feature('Plugins/projects/Version control/GitHub sign in dialog/code'):
        state['code_ready'] = False
        dialog = _open(ui, account)
        assert ui.run_on_main(lambda: (
            dialog.code_lbl.text(), dialog.action_btn.isEnabled(),
            dialog.status_lbl.text(), dialog.action_btn.text(),
        )) == ('····-····', False, 'Requesting a code...',
               'Copy Code && Open GitHub')
        state['code_ready'] = True
        ui.wait_until(lambda: dialog.code_lbl.text() == 'ZZZZ-1234',
                      message="The code wasn't shown")
        assert ui.run_on_main(lambda: (
            dialog.action_btn.isEnabled(), dialog.status_lbl.text())) == (
            True, 'Waiting for you to approve on GitHub...')
        _copy_and_open(ui, dialog)
        assert ui.run_on_main(dialog.isVisible), "Copying closed the dialog"

    with ui.feature('Plugins/projects/Version control/GitHub sign in dialog'):
        state['approved'] = True
        _wait_closed(ui, dialog)
        assert state['signed_in'] == ['zz-token'], state['signed_in']
        ui.wait_until(lambda: account.status_lbl.text() == 'Signed in as zz-user',
                      message="Signing in didn't show the account")
        state['token'] = None
        ui.run_on_main(account.load)

    with ui.feature('Plugins/projects/Version control/GitHub sign in dialog/cancel'):
        state['approved'] = False
        dialog = _open(ui, account)
        ui.wait_until(dialog.action_btn.isEnabled, message="No code was shown")
        ui.click_widget(dialog.cancel_btn)
        _wait_closed(ui, dialog)
        ui.wait_until(lambda: state['cancelled'],
                      message="Closing didn't stop waiting for the approval")
        state['approved'] = True
        assert (state['token'], state['signed_in']) == (None, ['zz-token'])

    with ui.feature('Plugins/projects/Version control/GitHub sign in dialog/errors'):
        cases = (
            ({'request_device_code': _raising(aiohttp.ClientError())},
             "Couldn't reach GitHub. Check your connection."),
            ({'poll_token': _raising(RuntimeError('ZZ access denied'))},
             'ZZ access denied'),
            ({'sign_in': _raising(NoKeyringError())},
             "No system keyring is available, so the sign-in can't be saved."),
            ({'sign_in': _raising(KeyringError())},
             "Couldn't save the sign-in to the system keyring."),
        )
        for fakes, text in cases:
            with fx._patched(github, **fakes):
                dialog = _open(ui, account)
                _error(ui, dialog, text)
                assert ui.run_on_main(lambda: (
                    dialog.action_btn.isEnabled(), dialog.status_lbl.isHidden(),
                )) == (False, True), f"{text!r} left the button enabled"
                ui.click_widget(dialog.cancel_btn)
                _wait_closed(ui, dialog)
            assert state['token'] is None, f"{text!r} signed in"


def _copy_and_open(ui, dialog):
    """Click Copy Code & Open GitHub with the browser faked, and check the
    code is copied and GitHub's page opened. The clipboard is restored."""
    opened = []
    names = ui.run_on_main(lambda: type(dialog).submit.__globals__)
    saved = names['QDesktopServices'], ui.run_on_main(
        lambda: QApplication.clipboard().text())
    names['QDesktopServices'] = SimpleNamespace(openUrl=opened.append)
    try:
        ui.click_widget(dialog.action_btn)
        ui.wait_until(lambda: opened, message="GitHub's page wasn't opened")
        assert opened == [QUrl(CODE['verification_uri'])], opened
        assert ui.run_on_main(lambda: QApplication.clipboard().text()) == 'ZZZZ-1234'
    finally:
        names['QDesktopServices'] = saved[0]
        ui.run_on_main(lambda: QApplication.clipboard().setText(saved[1]))
