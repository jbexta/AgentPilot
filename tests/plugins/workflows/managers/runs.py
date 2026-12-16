import asyncio
from types import SimpleNamespace

import shiboken6
from PySide6.QtWidgets import QWidget

from gui import system
from gui.gui_utils.helpers import Attention
from gui.tests import _load_mirror

_wf = _load_mirror('plugins.workflows.members.workflow')
_chat = _load_mirror('plugins.workflows.pages.chat')
F = 'Plugins/workflows/Engine/Runs'
_member, _link, _config, _text, _wait = (
    _wf._member, _wf._link, _wf._config, _wf._text, _wf._wait)


class _Display(QWidget):
    """Stands in for a chat widget showing ``context_id``."""

    def __init__(self, context_id, shown=True):
        super().__init__()
        self.workflow = SimpleNamespace(context_id=context_id)
        self.shown = shown
        self.sentences = []
        self.turns_ended = 0
        self.icons = []
        self.input_widget = SimpleNamespace(send_button=SimpleNamespace(
            update_icon=lambda is_generating: self.icons.append(
                is_generating)))

    def isVisible(self):
        return self.shown

    def new_sentence(self, role, member_id, text):
        self.sentences.append((role, member_id, text))

    def end_turn(self):
        self.turns_ended += 1


def _slow(main, seconds=1.0, then='b'):
    """A workflow that waits ``seconds``, then outputs ``then``."""
    return _wf._make(main, _config(
        _member(1, _wait(seconds)), _member(2, _text('B', then)),
        inputs=[_link(1, 2)]))


def _confirm(context_id, tool_call_id, label=''):
    async def request():
        return system.manager.runs.request_confirm(
            context_id, tool_call_id, label=label)
    return _wf._on_loop(request())


def _notifications(main, ui):
    return ui.run_on_main(
        lambda: len(main.notification_manager.notifications))


def test_runs(main, ui):
    runs = system.manager.runs

    with _wf._scratch():
        with ui.feature(F):
            wf = _slow(main, 0.5)
            future = _wf._start(wf, notify=False)
            assert runs.is_running(wf.context_id), "The chat isn't tracked"
            future.result(30)
            assert not runs.is_running(wf.context_id), (
                "The chat is still tracked after its run")

        with ui.feature(F + '/start()'):
            wf = _slow(main)
            assert wf.context_id is None
            future = _wf._start(wf, notify=False)
            run = runs.runs[wf.context_id]
            assert run.workflow is wf and run.notify is False, (
                "The run isn't tracked with its workflow")

        with ui.feature(F + '/already running'):
            _wf._on_loop(runs.start(wf, notify=False), timeout=5)
            assert runs.runs.get(wf.context_id) is run, (
                "Starting a running chat replaced its run")
            future.result(30)
            assert _wf._messages(wf)[-1] == ('2', 'block', 'b'), (
                f"The chat has {_wf._messages(wf)}")
            assert wf.context_id not in runs.runs

        with ui.feature(F + '/unread'):
            wf = _wf._make(main, _config(
                _member(1, _text('A', 'a')), _member(2, _wait(1)),
                inputs=[_link(1, 2)]))
            future = _wf._start(wf, notify=True)
            ui.wait_until(
                lambda: runs.unread.get(wf.context_id) == Attention.NEW,
                message="A message saved off screen isn't new")
            future.result(30)
            assert runs.unread.get(wf.context_id) == Attention.DONE, (
                "A run finished off screen isn't done")
            assert runs.attention()[wf.context_id] == Attention.DONE

            quiet = _slow(main)
            future = _wf._start(quiet, notify=False)
            assert quiet.context_id not in runs.attention()
            count = _notifications(main, ui)
            approval = _confirm(quiet.context_id, 'ap-call', 'Delete it')
            try:
                assert runs.attention().get(quiet.context_id) == (
                    Attention.NEW), "A run awaiting approval isn't new"
                ui.wait_until(
                    lambda: len(main.notification_manager.notifications)
                    > count, message="No approval notification was shown")
            finally:
                ui.run_on_main(lambda: runs.stop(quiet.context_id))
            future.result(30)
            assert approval.result() is False
            assert quiet.context_id not in runs.unread, (
                "A run that doesn't notify was marked unread")

        with ui.feature(F + '/errors'):
            wf = _wf._make(main, _config(
                _member(1, _wait(1)),
                _member(2, {'_TYPE': 'code', 'data': 'raise ValueError("x")'}),
                inputs=[_link(1, 2)]))
            _wf._run_error(wf)
            assert 'x' in runs.errors.get(wf.context_id, ''), (
                "The run's error wasn't kept")
            future = _wf._start(wf, notify=False)
            assert wf.context_id not in runs.errors, (
                "The error wasn't cleared when the chat ran again")
            try:
                future.result(30)
            except Exception:
                pass
            assert wf.context_id in runs.errors

        with ui.feature(F + '/stop()'):
            ui.run_on_main(lambda: runs.stop(10 ** 9))
            wf = _slow(main, 2)
            future = _wf._start(wf, notify=False)
            approval = _confirm(wf.context_id, 'ap-call')
            ui.run_on_main(lambda: runs.stop(wf.context_id))
            future.result(30)
            assert approval.done() and approval.result() is False, (
                "Stopping didn't reject the pending approval")
            assert ('2', 'block', 'b') not in _wf._messages(wf), (
                "A member ran after stopping")

        with ui.feature(F + '/tool approvals'):
            assert _confirm(10 ** 9, 'ap-call') is None, (
                "A chat without a run gave an approval to await")
            wf = _slow(main, 2)
            future = _wf._start(wf, notify=False)
            cid = wf.context_id
            try:
                approval = _confirm(cid, 'ap-call', 'Run tests')
                assert runs.is_awaiting_confirm(cid)
                assert runs.is_awaiting_confirm(cid, 'ap-call')
                assert not runs.is_awaiting_confirm(cid, 'ap-other')
                assert runs.confirm_label(cid, 'ap-call') == 'Run tests'
                ui.run_on_main(
                    lambda: runs.resolve_confirm(cid, 'ap-other', True))
                assert not approval.done(), "Another call's answer was used"
                ui.run_on_main(
                    lambda: runs.resolve_confirm(cid, 'ap-call', True))
                assert approval.result() is True, "The approval was lost"
                assert not runs.is_awaiting_confirm(cid)
                assert runs.confirm_label(cid, 'ap-call') == ''
            finally:
                ui.run_on_main(lambda: runs.stop(cid))
                future.result(30)

        with ui.feature(F + '/stream tail'):
            wf = _slow(main, 2)
            future = _wf._start(wf, notify=False)
            cid = wf.context_id
            try:
                def chunk(role, member_id, text):
                    ui.run_on_main(
                        lambda: runs.on_chunk(cid, role, member_id, text))
                chunk('assistant', '2', 'Hel')
                chunk('assistant', '2', 'lo')
                chunk('thinking', '2', 'hm')
                chunk('assistant', '3', 'x')
                tail = runs.runs[cid].stream_tail
                assert tail == {('assistant', '2'): 'Hello',
                                ('thinking', '2'): 'hm',
                                ('assistant', '3'): 'x'}, (
                    f"The tail is {tail}")
                ui.run_on_main(
                    lambda: runs.clear_tail(cid, '2', role='thinking'))
                assert set(tail) == {('assistant', '2'), ('assistant', '3')}
                ui.run_on_main(
                    lambda: wf.save_message('assistant', 'x', '3'))
                assert set(tail) == {('assistant', '2')}, (
                    f"Saving didn't drop the saved text: {tail}")
                ui.run_on_main(lambda: runs.clear_tail(cid, '2'))
                assert tail == {}, f"The tail is {tail}"
            finally:
                ui.run_on_main(lambda: runs.stop(cid))
                future.result(30)

        with ui.feature(F + '/queue_message()'):
            assert not _wf._on_loop(runs.queue_message(10 ** 9, 'hi'))
            wf = _slow(main, 2)
            future = _wf._start(wf, notify=False)
            cid = wf.context_id
            queued = []

            async def take(text):
                queued.append(text)
                return True
            try:
                assert not _wf._on_loop(runs.queue_message(cid, 'hi')), (
                    "A chat without a member taking messages took one")
                wf.members['2'].queue_message = take
                assert _wf._on_loop(runs.queue_message(cid, 'hi'))
                assert queued == ['hi'], f"The member got {queued}"
            finally:
                ui.run_on_main(lambda: runs.stop(cid))
                future.result(30)

        with ui.feature(F + '/hold_message()'):
            assert not runs.hold_message(10 ** 9, 'hi'), (
                "A chat that isn't running held a message")
            wf = _slow(main, 2)
            future = _wf._start(wf, notify=False)
            cid = wf.context_id
            try:
                assert ui.run_on_main(lambda: runs.hold_message(cid, 'zz a'))
                ui.run_on_main(lambda: runs.hold_message(cid, 'zz b'))
                assert runs.queued(cid) == ([], ['zz a', 'zz b']), runs.queued(cid)
                assert ui.run_on_main(lambda: runs.swap_held(cid, 0, 'zz c')) == 'zz a'
                assert ui.run_on_main(lambda: runs.swap_held(cid, 1, ' ')) == 'zz b'
                assert runs.held[cid] == ['zz c'], (
                    f"Swapping in blank text didn't drop it: {runs.held[cid]}")
            finally:
                ui.run_on_main(lambda: runs.stop(cid, keep_held=True))
                future.result(30)
            assert runs.held.get(cid) == ['zz c'], (
                "A run stopped to resume lost its held messages")
            assert ui.run_on_main(lambda: runs.take_held(cid)) == ['zz c']
            assert cid not in runs.held

        with ui.feature(F + '/take_over()'):
            wf = _slow(main, 2)
            future = _wf._start(wf, notify=False)
            try:
                rebuilt = ui.run_on_main(lambda: type(runs)(system.manager))
                assert not rebuilt.is_running(wf.context_id)
                ui.run_on_main(lambda: rebuilt.take_over(runs))
                assert rebuilt.is_running(wf.context_id), (
                    "The rebuilt manager lost the running chat")
                assert rebuilt.errors is runs.errors
                assert rebuilt.unread is runs.unread
            finally:
                ui.run_on_main(lambda: runs.stop(wf.context_id))
                future.result(30)


def test_run_displays(main, ui):
    runs = system.manager.runs
    widgets = []

    def display(context_id, shown=True):
        widget = ui.run_on_main(lambda: _Display(context_id, shown))
        widgets.append(widget)
        return widget

    with _wf._scratch():
        try:
            with ui.feature(F + '/displays'):
                first = _chat._add_chat(_config(_member(1, _text('A', 'a'))))
                second = _chat._add_chat(_config(_member(1, _text('B', 'b'))))
                widget = display(first)
                ui.run_on_main(lambda: runs.register_display(first, widget))
                assert runs.get_display(first) is widget
                assert runs.is_displayed(first)
                ui.run_on_main(lambda: runs.register_display(second, widget))
                assert runs.get_display(first) is None, (
                    "A widget still shows its old chat")
                assert not runs.is_displayed(second), (
                    "A widget whose workflow is another chat counts as "
                    "showing it")
                widget.workflow.context_id = second
                widget.shown = False
                assert not runs.is_displayed(second), (
                    "A hidden widget counts as showing its chat")
                ui.run_on_main(lambda: shiboken6.delete(widget))
                assert runs.get_display(second) is None, (
                    "A deleted widget still shows its chat")
                assert second not in runs.displays

                runs.unread[first] = Attention.DONE
                other = display(first)
                ui.run_on_main(lambda: runs.register_display(first, other))
                assert first not in runs.unread, (
                    "Showing a chat didn't clear its unread state")

                wf = _wf._make(main, {}, context_id=first)
                ui.run_on_main(lambda: runs.on_chunk(first, 'block', '1', 'x'))
                assert other.sentences == [('block', '1', 'x')], (
                    f"The stream went to {other.sentences}")
                _wf._on_loop(runs.start(wf, notify=True))
                assert other.turns_ended == 1, (
                    "The turn didn't end on the chat showing it")
                assert first not in runs.unread, (
                    "A chat on screen was marked unread")

            with ui.feature(F + '/attach()'):
                context_id = _chat._add_chat(_config(
                    _member(1, _wait(1.5)), _member(2, _text('B', 'b')),
                    inputs=[_link(1, 2)]))
                wf = _wf._make(main, {}, context_id=context_id)
                future = _wf._start(wf, notify=False)
                ui.run_on_main(lambda: runs.on_chunk(
                    context_id, 'block', '2', 'streamed'))
                chat = _chat._open_chat(main, ui)
                ui.run_on_main(lambda: chat.goto_context(context_id))
                assert runs.get_display(context_id) is chat
                bubbles = chat.message_collection.last_member_bubbles
                bubble = ui.run_on_main(lambda: bubbles.get(('block', '2')))
                assert bubble is not None, "The stream wasn't replayed"
                text = ui.run_on_main(bubble.bubble.toPlainText)
                assert 'streamed' in text, f"The replay shows {text!r}"
                ui.run_on_main(lambda: runs.clear_tail(context_id, '2.15.2', role='block'))
                assert ui.run_on_main(lambda: ('block', '2') not in bubbles), "The replayed bubble stayed open"
                future.result(30)
                ui.wait_until(
                    lambda: ('2', 'block', 'b') in [
                        (m.member_id, m.role, m.content)
                        for m in chat.workflow.message_history.messages],
                    message="The chat showing the run didn't end its turn")
                ui.run_on_main(lambda: chat.new_context(
                    config=_chat._workflow(_chat.USER, _chat.AGENT)))
        finally:
            for widget in widgets:
                if shiboken6.isValid(widget):
                    ui.run_on_main(widget.deleteLater)
