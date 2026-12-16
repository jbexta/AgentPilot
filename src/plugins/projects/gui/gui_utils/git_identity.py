import aiohttp
import qasync

from gui.gui_utils.form_dialog import FormDialog
from plugins.projects.utils import github, vcs


class GitIdentityDialog(FormDialog):
    """Asks for the name and email git labels commits with, and saves them
    to the global git config. Filled in from GitHub when signed in."""

    def __init__(self, parent):
        super().__init__(
            parent,
            title='Commit Identity',
            heading='Who is committing?',
            message=(
                'Git labels each commit with a name and email. They are saved '
                'to your git config and used for all your repositories.'),
            schema=[
                {'text': 'Name', 'key': 'name', 'required': True},
                {'text': 'Email', 'key': 'email', 'required': True},
            ],
        )
        self.fill_from_github()

    @qasync.asyncSlot()
    async def fill_from_github(self):
        token = await github.get_token()
        if not token:
            return
        try:
            name, email = await github.get_identity(token)
        except (RuntimeError, aiohttp.ClientError):
            return
        if not self.value('name'):
            self.set_value('name', name)
        if not self.value('email'):
            self.set_value('email', email)
        self.set_status(
            'Filled in from your GitHub account. The email is GitHub\'s '
            'private address, so your real email stays out of commits.')

    @qasync.asyncSlot()
    async def submit(self):
        try:
            await vcs.set_identity(self.value('name'), self.value('email'))
        except RuntimeError as e:
            self.show_error(str(e))
            return
        self.accept()
