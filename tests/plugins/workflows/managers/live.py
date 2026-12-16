import json

from gui import system
from gui.tests import _load_mirror
from utils import sql

_wf = _load_mirror('plugins.workflows.members.workflow')
F = 'Plugins/workflows/Engine/Live tools'
_member, _config, _wait = _wf._member, _wf._config, _wf._wait


def test_live_tools(main, ui):
    live = system.manager.live
    runs = system.manager.runs

    def call(method, *args, context_id):
        return _wf._on_loop(
            getattr(live, method)(*args, caller_context_id=context_id))

    def fails(method, *args, context_id):
        try:
            call(method, *args, context_id=context_id)
        except ValueError as e:
            return str(e)
        raise AssertionError(f"{method}() didn't fail without a session")

    with _wf._scratch():
        wf = _wf._make(main, _config(
            _member(1, _wait(3)), _member(2, _config(_member(1, _wait(0))))))
        future = _wf._start(wf, notify=False)
        cid = wf.context_id
        client = _wf._FakeLiveClient()
        nested_client = _wf._FakeLiveClient()
        closed_client = _wf._FakeLiveClient(is_open=False)
        wf.live_clients['1'] = client
        wf.live_clients['9'] = closed_client
        wf.members['2'].live_clients['1'] = nested_client
        delegated = sql.execute(
            "INSERT INTO contexts (kind, metadata) VALUES ('CHAT', ?)",
            (json.dumps({'delegated_from': cid}),))
        try:
            with ui.feature(F):
                assert live.open_clients(wf) == [client, nested_client], (
                    "The open clients of the chat and its nested "
                    "workflows weren't found")
                call('say', 'from a delegate', context_id=delegated)
                assert ('commentary', 'from a delegate', None) in (
                    client.calls), (
                    "A delegated chat didn't steer the chat it came from")

            with ui.feature(F + '/say()'):
                call('say', 'Hello', context_id=cid)
                assert ('commentary', 'Hello', None) in client.calls
                assert ('commentary', 'Hello', None) in nested_client.calls
                assert not closed_client.calls, "A closed client was used"

            with ui.feature(F + '/think()'):
                call('think', 'Booked', context_id=cid)
                assert ('thinking', 'Booked', None) in client.calls

            with ui.feature(F + '/instruct()'):
                call('instruct', 'Be brief', context_id=cid)
                assert ('instructions', 'Be brief') in client.calls

            with ui.feature(F + '/hang_up()'):
                call('hang_up', context_id=cid)
                assert ('close',) in client.calls, "The session wasn't closed"
        finally:
            ui.run_on_main(lambda: runs.stop(cid))
            future.result(30)
            wf.live_clients.clear()
            wf.members['2'].live_clients.clear()

        with ui.feature(F + '/no session'):
            error = fails('say', 'x', context_id=cid)
            assert error == 'No live voice session is open in this chat', (
                f"It failed with {error!r}")
            fails('hang_up', context_id=10 ** 9)
            wf = _wf._make(main, _config(_member(1, _wait(2))))
            future = _wf._start(wf, notify=False)
            try:
                wf.live_clients['1'] = _wf._FakeLiveClient(is_open=False)
                fails('think', 'x', context_id=wf.context_id)
            finally:
                ui.run_on_main(lambda: runs.stop(wf.context_id))
                future.result(30)
