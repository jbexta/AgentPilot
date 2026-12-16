import aiohttp
import qasync

from gui.gui_utils.form_dialog import FormDialog
from plugins.projects.utils import github, vcs
from utils.helpers import display_message


class GitHubPublishDialog(FormDialog):
    """Creates a GitHub repo for `root`, adds it as origin and pushes."""

    def __init__(self, parent, root):
        super().__init__(
            parent,
            title='Publish to GitHub',
            action='Publish',
            schema=[
                {
                    'text': 'Repository name',
                    'key': 'name',
                    'default': root.name,
                    'required': True,
                },
                {
                    'text': 'Description',
                    'key': 'description',
                    'placeholder': 'Optional',
                },
                {
                    'text': 'Private repository',
                    'key': 'private',
                    'type': bool,
                    'default': True,
                },
            ],
        )
        self.root = root

    @qasync.asyncSlot()
    async def submit(self):
        self.set_busy(True, 'Creating repository...')
        try:
            url = await github.create_repo(
                await github.get_token(), self.value('name'),
                self.value('description'), self.value('private'))
            self.set_busy(True, 'Adding remote...')
            await vcs.add_remote(self.root, url)
        except aiohttp.ClientError:
            self.set_busy(False)
            self.show_error("Couldn't reach GitHub. Check your connection.")
            return
        except RuntimeError as e:
            self.set_busy(False)
            self.show_error(str(e))
            return
        try:
            if await vcs.has_commits(self.root):
                self.set_busy(True, 'Pushing...')
                await vcs.push(self.root)
        except RuntimeError as e:
            display_message(f'Published to GitHub, but the push failed: {e}', 'GitHub')
        self.accept()
