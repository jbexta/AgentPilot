import asyncio

import aiohttp
from keyring.errors import KeyringError, NoKeyringError
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QLabel

from gui.gui_utils.form_dialog import FormDialog
from plugins.projects.utils import github


class GitHubSignInDialog(FormDialog):
    """Signs in to GitHub with a device code, accepted once signed in."""

    def __init__(self, parent):
        super().__init__(
            parent,
            title='Sign in to GitHub',
            message=(
                'Enter this code on GitHub to let AgentPilot push and pull '
                'your repositories.'),
            action='Copy Code && Open GitHub',
        )
        self.verification_uri = ''

        self.code_lbl = QLabel('····-····')
        self.code_lbl.setObjectName('githubCode')
        self.code_lbl.setAlignment(Qt.AlignCenter)
        self.code_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        hint = QLabel('Only enter codes that AgentPilot shows you.')
        hint.setObjectName('dialogDetail')
        self.body.addWidget(self.code_lbl)
        self.body.addSpacing(16)
        self.body.addWidget(hint)
        self.body.addSpacing(4)

        self.action_btn.setEnabled(False)
        self.set_status('Requesting a code...')
        self.task = asyncio.ensure_future(self.sign_in())

    async def sign_in(self):
        try:
            code = await github.request_device_code()
            self.code_lbl.setText(code['user_code'])
            self.verification_uri = code['verification_uri']
            self.action_btn.setEnabled(True)
            self.set_status('Waiting for you to approve on GitHub...')
            token = await github.poll_token(code['device_code'], code['interval'])
            self.set_status('Signing in...')
            await github.sign_in(token)
        except NoKeyringError:
            self.fail(
                "No system keyring is available, so the sign-in can't be saved.")
        except KeyringError:
            self.fail("Couldn't save the sign-in to the system keyring.")
        except aiohttp.ClientError:
            self.fail("Couldn't reach GitHub. Check your connection.")
        except RuntimeError as e:
            self.fail(str(e))
        else:
            self.accept()

    def fail(self, text):
        self.set_status('')
        self.action_btn.setEnabled(False)
        self.show_error(text)

    def submit(self):
        QApplication.clipboard().setText(self.code_lbl.text())
        QDesktopServices.openUrl(QUrl(self.verification_uri))

    def done(self, result):
        self.task.cancel()
        super().done(result)
