import time
from unittest.mock import patch

from gui import system
from gui.tests import _load_mirror
from utils import sql

_wf = _load_mirror('plugins.workflows.members.workflow')
F = 'Plugins/workflows/Engine/'
_member, _link, _config, _text, _wait = (
    _wf._member, _wf._link, _wf._config, _wf._text, _wf._wait)


def test_running(main, ui):
    from plugins.workflows.behaviors.default import DefaultBehavior
    from plugins.workflows.utils.workflows import compute_workflow
    runs = system.manager.runs

    with _wf._scratch():
        with ui.feature(F + 'Running/parallel members'):
            wf = _wf._make(main, _config(_member(1, _wait(0.6)),
                                         _member(2, _wait(0.6))))
            started = time.monotonic()
            got = _wf._run(wf)
            elapsed = time.monotonic() - started
            assert len(got) == 2, f"The chat has {got}"
            assert elapsed < 1.1, (
                f"Two ready members took {elapsed:.2f}s, so didn't run "
                "together")

        with ui.feature(F + 'Running/waiting for inputs'):
            wf = _wf._make(main, _config(
                _member(1, _wait(0.3)),
                _member(2, _text('B', 'b')),
                _member(3, _text('C', 'c')),
                inputs=[_link(1, 2)]))
            ids = [m[0] for m in _wf._run(wf)]
            assert ids.index('1') < ids.index('3'), (
                f"Member 3 ran before the member it waits behind: {ids}")

        two_texts = _config(_member(1, _text('A', 'a')),
                            _member(2, _text('B', 'b')),
                            inputs=[_link(1, 2)])
        with ui.feature(F + 'Running/final output'):
            assert compute_workflow(two_texts) == 'b', (
                "The workflow's output isn't its last member's")
            assert compute_workflow(_text('T', 'just text')) == 'just text', (
                "A member config didn't run as a workflow")

        # Builder's nested review has intermediate output only visible when expanded.
        review = _config(_member(15, two_texts))
        for expanded in (True, False):
            wf = _wf._make(main, _config(
                _member(8, _text('Review', 'review')), _member(13, review),
                inputs=[_link(8, 13)], options={'show_nested_bubbles': expanded}))
            with patch.object(runs, 'on_chunk', wraps=runs.on_chunk) as chunks:
                _wf._run(wf)
            streamed = [(member, text) for cid, _, member, text in
                        (call.args for call in chunks.call_args_list) if cid == wf.context_id]
            expected = [('13.15.1', 'a'), ('13.15.2', 'b')] if expanded else [('13', 'b')]
            assert streamed == [('8', 'review'), *expected], streamed

        with ui.feature(F + 'Running/filter role'):
            for role, expected in (('Assistant', ''), ('Block', 'b')):
                config = {**two_texts, 'options': {'filter_role': role}}
                output = compute_workflow(config)
                assert output == expected, (
                    f"Filtering on {role} output {output!r}")

        with ui.feature(F + 'Running/stops at a user'):
            for member_type in ('user', 'contact'):
                wf = _wf._make(main, _config(
                    _member(1, _text('A', 'a')),
                    _member(2, {'_TYPE': member_type}),
                    _member(3, _text('C', 'c')),
                    inputs=[_link(1, 2), _link(2, 3)]))
                assert _wf._run(wf) == [('1', 'block', 'a')], (
                    f"The run went past a {member_type}: "
                    f"{_wf._messages(wf)}")

        with ui.feature(F + 'Running/stop'):
            wf = _wf._make(main, _config(
                _member(1, _wait(1)), _member(2, _text('B', 'b')),
                inputs=[_link(1, 2)]))
            future = _wf._start(wf, notify=False)
            ui.run_on_main(lambda: runs.stop(wf.context_id))
            future.result(30)
            assert not [m for m in _wf._messages(wf) if m[0] == '2'], (
                f"A member ran after stopping: {_wf._messages(wf)}")
            assert not runs.is_running(wf.context_id), "It's still running"
            assert wf.stop_requested is False, "The stop request was kept"
            assert wf.responding is False, "It's still responding"

        with ui.feature(F + 'Running/errors'):
            wf = _wf._make(main, _config(
                _member(1, {'_TYPE': 'code', 'data': 'raise ValueError("boom")'}),
                _member(2, _text('B', 'b')), inputs=[_link(1, 2)]))
            error = _wf._run_error(wf)
            assert 'boom' in str(error), f"The run raised {error!r}"
            assert 'boom' in runs.errors.get(wf.context_id, ''), (
                "The chat's error wasn't kept")
            assert not [m for m in _wf._messages(wf) if m[0] == '2'], (
                "A member ran after the error")
            runs.errors.pop(wf.context_id, None)

        with ui.feature(F + 'Running/turns'):
            wf = _wf._make(main, two_texts)
            _wf._run(wf)
            history = wf.message_history
            assert history.alt_turn_state == 1, "The turn didn't end"
            assert all(m.turn_output is None for m in wf.members.values()), (
                "The members kept their turn outputs")
            assert wf.members['2'].last_output == 'b', (
                "The members lost their last outputs")
            _wf._run(wf)
            turns = [t for (t,) in sql.get_results(
                "SELECT alt_turn FROM contexts_messages WHERE context_id = ? "
                "ORDER BY id", (wf.context_id,))]
            assert turns == [0, 0, 1, 1], (
                f"The second run isn't a new turn: {turns}")

        with ui.feature(F + 'Running/speed'):
            half_speed = {'speed_override': 0.5}
            wf = _wf._make(main, _config(
                _member(1, _wait(0.3)), options=half_speed))
            started = time.monotonic()
            _wf._run(wf)
            elapsed = time.monotonic() - started
            assert elapsed >= 0.55, (
                f"A half speed step took {elapsed:.2f}s, not twice as long")
            wf = _wf._make(main, _config(
                _member(1, _config(_member(1, _wait(0.3)))),
                options=half_speed))
            started = time.monotonic()
            _wf._run(wf)
            elapsed = time.monotonic() - started
            assert 0.55 <= elapsed < 1.1, (
                f"A nested workflow at half speed took {elapsed:.2f}s, so "
                "it wasn't slowed once")

        with ui.feature(F + 'Running/default behavior'):
            wf = _wf._make(main, two_texts)
            assert type(wf.behaviour) is DefaultBehavior, (
                f"The behavior is {type(wf.behaviour).__name__}")
            assert wf.receivable_function == wf.behaviour.receive


def test_engine(main, ui):
    runs = system.manager.runs

    with _wf._scratch():
        with ui.feature('Plugins/workflows/Engine'):
            wf = _wf._make(main, _config(
                _member(1, _wait(0.5)), _member(2, _text('B', 'b')),
                inputs=[_link(1, 2)]))
            future = _wf._start(wf, notify=False)
            assert runs.is_running(wf.context_id), "The run isn't tracked"
            future.result(30)
            assert not runs.is_running(wf.context_id)
            history = [(m.member_id, m.role, m.content)
                       for m in wf.message_history.messages]
            assert history == _wf._messages(wf), (
                f"The history {history} isn't what was saved")
            assert history[-1] == ('2', 'block', 'b'), (
                f"The chat has {history}")
