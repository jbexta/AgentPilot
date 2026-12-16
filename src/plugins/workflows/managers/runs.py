import asyncio
import json

import shiboken6

from gui.gui_utils.helpers import Attention
from utils import sql
from utils.helpers import BaseManager, set_module_type


class BaseRunManager(BaseManager):
    """Shared skeleton for managers that track background work by key, route
    output to whichever widget currently displays that key, and keep unread
    state for keys that progressed while not visible. `signals.changed` is
    emitted when work starts or finishes, or unread state changes."""
    state_attrs = ('displays', 'unread')

    def __init__(self, system):
        super().__init__(system, store_data=False)
        self.displays = {}  # key: widget
        self.unread = {}  # key: Attention

    def take_over(self, old):
        """Share the state of the instance rebuilt from, which its
        still-running work keeps using."""
        for attr in self.state_attrs:
            setattr(self, attr, getattr(old, attr))

    def get_display(self, key):
        widget = self.displays.get(key)
        if widget is not None and not shiboken6.isValid(widget):
            self.displays.pop(key, None)
            return None
        return widget

    def register_display(self, key, widget):
        """Point `key` at `widget`, dropping the widget's old registrations,
        and clear the key's unread state."""
        for k in [k for k, w in self.displays.items() if w is widget]:
            del self.displays[k]
        self.displays[key] = widget

        if self.unread.pop(key, None) is not None:
            self.signals.changed.emit()


class WorkflowRun:
    def __init__(self, workflow, notify):
        self.workflow = workflow
        self.notify = notify
        self.stream_tail = {}  # (role, full_member_id): un-persisted streamed text
        self.pending_confirms = {}  # tool_call_id: (Future resolving to approved bool, label to display)
        self.stopped = False
        self.keep_held = False  # stopped to resume, so held messages wait for it


@set_module_type(module_type='Managers')
class WorkflowRunManager(BaseRunManager):
    """Tracks live workflow runs by root context id. `signals.item_updated`
    is emitted with a context id when its queued messages change."""
    state_attrs = BaseRunManager.state_attrs + ('runs', 'errors', 'held')

    def __init__(self, system):
        super().__init__(system)
        self.runs = {}  # context_id: WorkflowRun
        self.errors = {}  # context_id: error of its latest run, if it raised
        self.held = {}  # context_id: messages sent while no member could take them
        self.unread = dict.fromkeys(sql.get_results("""
            SELECT id FROM contexts WHERE id IN (
                SELECT value FROM json_each((SELECT value FROM settings WHERE field = 'unread_chats')))
        """, return_type='list'), Attention.DONE)

    def save_unread(self):
        """Persist the chats with a finished turn unseen, so their dot survives a restart."""
        done = [k for k, state in self.unread.items() if state == Attention.DONE]
        sql.execute("DELETE FROM settings WHERE field = 'unread_chats'")
        sql.execute("INSERT INTO settings (field, value) VALUES ('unread_chats', ?)", (json.dumps(done),))

    def register_display(self, key, widget):
        was_done = self.unread.get(key) == Attention.DONE
        super().register_display(key, widget)
        if was_done:
            self.save_unread()

    def is_running(self, context_id):
        return context_id in self.runs

    def is_displayed(self, context_id):
        widget = self.get_display(context_id)
        return (
            widget is not None
            and widget.isVisible()
            and getattr(widget.workflow, 'context_id', None) == context_id
        )

    def attention(self):
        """The Attention of each chat needing the user, as {context_id: state}.
        A run awaiting approval counts as a new message."""
        states = dict(self.unread)
        for context_id, run in self.runs.items():
            if run.pending_confirms:
                states.setdefault(context_id, Attention.NEW)
        return states

    def mark_new(self, context_id):
        """Flag a message saved by a run whose chat isn't on screen."""
        run = self.runs.get(context_id)
        if (run is None or not run.notify or context_id in self.unread
                or self.is_displayed(context_id)):
            return
        self.unread[context_id] = Attention.NEW
        self.signals.changed.emit()

    def attach(self, widget):
        """Register `widget` as the display for its workflow's context, replay any
        in-flight stream tail and restore the responding UI state."""
        context_id = widget.workflow.context_id
        self.register_display(context_id, widget)

        run = self.runs.get(context_id)
        if run:
            for (role, member_id), text in run.stream_tail.items():
                widget.new_sentence(role, member_id, text)
        widget.input_widget.send_button.update_icon(is_generating=run is not None)

    async def start(self, workflow, from_member_id=None, feed_back=False, notify=True):
        """Run and track a workflow. `notify=False` for runs whose result is
        delivered by the caller, so their progress undisplayed isn't "unread"."""
        context_id = workflow.ensure_context()
        if context_id in self.runs:
            return
        run = self.runs[context_id] = WorkflowRun(workflow, notify)
        self.errors.pop(context_id, None)
        self.signals.changed.emit()
        try:
            await asyncio.create_task(workflow.behaviour.start(from_member_id, feed_back=feed_back))
        except Exception as e:
            self.errors[context_id] = str(e)
            raise
        finally:
            self.runs.pop(context_id, None)
            # End the turn on whichever widget displays this context now; it
            # may hold its own Workflow, e.g. for a run resumed on startup.
            widget = self.get_display(context_id)
            if widget and getattr(widget.workflow, 'context_id', None) == context_id:
                widget.end_turn()
                held = [] if run.keep_held else self.take_held(context_id)
                if held:
                    # Messages no member took go back in the input, sent as
                    # a new turn unless stopped or the user isn't next
                    message_text = widget.input_widget.message_text
                    message_text.setPlainText('\n\n'.join(filter(None, [*held, message_text.toPlainText()])))
                    next_member = widget.workflow.next_expected_member()
                    if not run.stopped and next_member and next_member.config.get('_TYPE', 'agent') == 'user':
                        widget.on_send_message()
            if run.notify and not self.is_displayed(context_id):
                self.unread[context_id] = Attention.DONE
                self.save_unread()
            self.signals.changed.emit()

    def run_members(self, context_id):
        """The members of a running chat, nested ones included."""
        run = self.runs.get(context_id)
        members = list(run.workflow.members.values()) if run else []
        for member in members:
            members.extend(getattr(member, 'members', {}).values())
        return members

    async def queue_message(self, context_id, text):
        """Send a message into a running chat's turn, through a member that
        takes queued messages. Returns whether one took it."""
        for member in self.run_members(context_id):
            queue = getattr(member, 'queue_message', None)
            if queue and await queue(text):
                return True
        return False

    def hold_message(self, context_id, text):
        """Hold a message for the next agent member of the running chat to
        start. Returns whether the chat is running."""
        if context_id not in self.runs:
            return False
        self.held.setdefault(context_id, []).append(text)
        self.signals.item_updated.emit(context_id)
        return True

    def take_held(self, context_id):
        held = self.held.pop(context_id, [])
        if held:
            self.signals.item_updated.emit(context_id)
        return held

    def swap_held(self, context_id, index, text):
        """Replace a held message with `text`, or drop it if `text` is
        blank. Returns the message replaced."""
        held = self.held[context_id]
        old = held.pop(index)
        if text.strip():
            held.insert(index, text)
        self.signals.item_updated.emit(context_id)
        return old

    def queued(self, context_id):
        """A chat's queued messages, as (sent to a member that hasn't taken
        them up yet, held for the next member)."""
        pending = [text for member in self.run_members(context_id) for text in getattr(member, 'pending', ())]
        return pending, self.held.get(context_id, [])

    def stop(self, context_id, keep_held=False):
        """Stop a run. `keep_held` keeps its held messages queued for when
        it's resumed, instead of moving them to the input."""
        run = self.runs.get(context_id)
        if run:
            run.stopped = True
            run.keep_held = keep_held
            run.workflow.behaviour.stop(resume=keep_held)
            self.reject_pending(context_id)

    def request_confirm(self, context_id, tool_call_id, label=''):
        """A Future the user resolves by approving or rejecting a tool call,
        or None when the context has no tracked run to approve it in.
        Notifies the user when the context isn't on screen."""
        run = self.runs.get(context_id)
        if run is None:
            return None
        future = asyncio.get_running_loop().create_future()
        run.pending_confirms[tool_call_id] = (future, label)
        if not self.is_displayed(context_id):
            from utils import sql
            from utils.helpers import display_message
            chat_name = sql.get_scalar("SELECT name FROM contexts WHERE id = ?", (context_id,)) or 'A chat'
            display_message(
                message=f'{chat_name} is waiting for approval: {label}',
                title='Approval needed',
            )
        self.signals.changed.emit()
        return future

    async def confirm(self, context_id, tool_call_id, label=''):
        """Await the user's approval of a tool call. Returns ``(approved,
        reason)``, not approved when the context has no run to approve in."""
        approval = self.request_confirm(context_id, tool_call_id, label=label)
        if approval is None:
            return False, 'This tool requires user approval, which is unavailable in this run'
        if await approval:
            return True, 'Approved by the user'
        return False, 'User rejected tool use'

    def resolve_confirm(self, context_id, tool_call_id, approved):
        run = self.runs.get(context_id)
        future, _ = run.pending_confirms.pop(tool_call_id, (None, '')) if run else (None, '')
        if future is None:
            return
        if not future.done():
            future.set_result(approved)
        self.signals.changed.emit()

    def reject_pending(self, context_id):
        run = self.runs.get(context_id)
        for tool_call_id in list(run.pending_confirms if run else []):
            self.resolve_confirm(context_id, tool_call_id, approved=False)

    def confirm_label(self, context_id, tool_call_id):
        run = self.runs.get(context_id)
        return run.pending_confirms.get(tool_call_id, (None, ''))[1] if run else ''

    def is_awaiting_confirm(self, context_id, tool_call_id=None):
        run = self.runs.get(context_id)
        pending = run.pending_confirms if run else {}
        return bool(pending) if tool_call_id is None else tool_call_id in pending

    def on_chunk(self, context_id, role, member_id, chunk):
        run = self.runs.get(context_id)
        if run is not None:
            key = (role, member_id)
            run.stream_tail[key] = run.stream_tail.get(key, '') + chunk
        widget = self.get_display(context_id)
        if widget:
            widget.new_sentence(role, member_id, chunk)

    def clear_tail(self, context_id, member_id, role=None):
        """Finish one saved block or all remaining streams for a member."""
        run = self.runs.get(context_id)
        if not run or not run.stream_tail or member_id is None:
            return
        tail = run.stream_tail
        # Collapsed chats stream under the top-level workflow's ID.
        if role is None:
            ids = (member_id, member_id.partition('.')[0])
            keys = [key for key in tail if key[1] in ids]
        else:
            key = (role, member_id)
            keys = [key if key in tail else (role, member_id.partition('.')[0])]
        for key in keys:
            if tail.pop(key, None) is None:
                continue
            collection = getattr(self.get_display(context_id), 'message_collection', None)
            if collection is not None:
                collection.last_member_bubbles.pop(key, None)
