import qasync

from gui.gui_utils.form_dialog import FormDialog
from plugins.projects.utils import github, vcs


class AddRemoteDialog(FormDialog):
    """Adds a remote to the repo at `root`, once git can reach it."""

    def __init__(self, parent, root):
        super().__init__(
            parent,
            title='Add Remote',
            heading='Add a remote',
            action='Add',
            schema=[
                {
                    'text': 'Name',
                    'key': 'name',
                    'default': 'origin',
                    'required': True,
                },
                {
                    'text': 'URL',
                    'key': 'url',
                    'placeholder': 'https://github.com/owner/repo.git',
                    'required': True,
                },
            ],
        )
        self.root = root
        self.fields['url'].setFocus()

    @qasync.asyncSlot()
    async def submit(self):
        url, name = self.value('url'), self.value('name')
        self.set_busy(True, 'Checking repository...')
        try:
            await vcs.check_remote(self.root, url)
            await vcs.add_remote(self.root, url, name)
        except RuntimeError as e:
            if url.startswith('https://github.com/') and not await github.get_token():
                message = ('Repository not found, or it is private. Sign in '
                           'to GitHub in Settings to use private repositories.')
            else:
                message = str(e).splitlines()[0].removeprefix('fatal: ')
            self.set_busy(False)
            self.show_error(message)
            return
        self.accept()
