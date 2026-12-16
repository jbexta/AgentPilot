from utils import sql
from utils.helpers import BaseManager, llm_tool


class LiveManager(BaseManager):
    """Tools for an agent to steer the live voice session of its own chat,
    e.g. one a Live Agent delegates to."""

    def __init__(self, system):
        super().__init__(system, store_data=False)

    def open_clients(self, workflow):
        """The open live clients of a workflow and its nested workflows."""
        clients = [c for c in workflow.live_clients.values() if c.is_open]
        for member in workflow.members.values():
            if hasattr(member, 'live_clients'):
                clients += self.open_clients(member)
        return clients

    async def send(self, method, context_id, *args):
        context_id = sql.get_scalar(
            "SELECT COALESCE(json_extract(metadata, '$.delegated_from'), id) FROM contexts WHERE id = ?",
            (context_id,))
        run = self.system.runs.runs.get(context_id)
        clients = self.open_clients(run.workflow) if run else []
        if not clients:
            raise ValueError('No live voice session is open in this chat')
        for client in clients:
            await getattr(client.session, method)(*args)

    @llm_tool(
        description='Have the live voice agent say something aloud to the person it is talking to',
        params={'content': 'What to communicate, at most 500 tokens'},
    )
    async def say(self, content: str, caller_context_id=None):
        await self.send('append_commentary', caller_context_id, content)

    @llm_tool(
        description='Give the live voice agent silent context, such as your progress. '
                    'It is not spoken, but can influence what the agent says later',
        params={'content': 'The context, at most 500 tokens'},
    )
    async def think(self, content: str, caller_context_id=None):
        await self.send('append_thinking', caller_context_id, content)

    @llm_tool(
        description='Give the live voice agent instructions to follow from now on',
        params={'content': 'The instructions, at most 500 tokens'},
    )
    async def instruct(self, content: str, caller_context_id=None):
        await self.send('append_instructions', caller_context_id, content)

    @llm_tool(
        description='End the live voice session, hanging up if it is a phone call',
        params={},
    )
    async def hang_up(self, caller_context_id=None):
        await self.send('close', caller_context_id)
