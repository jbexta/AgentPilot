"""The snipe daemon, run against an in-memory stand-in for the manager."""
import asyncio
import sys
import time
from datetime import datetime, timedelta, timezone

from gui import system
from gui.tests import _load_mirror

api = _load_mirror('plugins.ebay.managers.ebay')
LEAD = 1  # snipe seconds, kept short so snipes fire quickly


def test_snipe_daemon(main, ui):
    daemon_cls = next(cls for cls in system.manager.daemons.available_daemons
                      .values() if cls.__name__ == 'EbayDaemon')
    mod = sys.modules[daemon_cls.__module__]

    class Daemon(daemon_cls):
        manager = None

    def check(manager):
        daemon = Daemon(system.manager)
        daemon.manager = manager
        api.run(ui, daemon.check())
        return daemon

    with ui.feature('Plugins/ebay/Snipe daemon/schedule snipe'):
        manager = _Manager(
            sniped=_row(30), soon_unsniped=_row(30, snipe=False),
            no_max_bid=_row(30, max_bid=0), buy_it_now=_row(30, auction=False),
            later=_row(2 * mod.CHECK_INTERVAL + LEAD + 60))
        daemon = check(manager)
        assert set(daemon._snipes) == {'sniped'}, daemon._snipes
        api.run(ui, daemon.check())
        assert set(daemon._snipes) == {'sniped'}, "Scheduled it twice"
        ui.run_on_main(daemon.stop)

    with ui.feature('Plugins/ebay/Snipe daemon/place snipe'):
        manager = _Manager(sniped=_row(LEAD + 1, max_bid=20.5))
        daemon = check(manager)
        ui.wait_until(lambda: manager.status('sniped') == 'bid placed',
                      timeout=6, message="The snipe didn't bid")
        assert manager.bids == [('v1|sniped|0', 20.5, 'GBP')], manager.bids
        assert manager.refreshed == ['sniped'], "It didn't refresh first"
        ui.wait_until(lambda: not daemon._snipes,
                      message="The finished snipe wasn't forgotten")

    with ui.feature('Plugins/ebay/Snipe daemon/snipe cancelled'):
        manager = _Manager(sniped=_row(LEAD + 1))
        check(manager)
        manager.rows['sniped'][2]['snipe'] = False
        time.sleep(LEAD + 2)
        assert not manager.bids, "A cancelled snipe bid"
        assert manager.status('sniped') == 'watching'

    with ui.feature('Plugins/ebay/Snipe daemon/missed'):
        manager = _Manager(sniped=_row(30))
        manager.ends_on_refresh['sniped'] = _ends(-5)
        check(manager)
        ui.wait_until(lambda: manager.status('sniped') == 'missed',
                      message="A snipe after the end wasn't marked missed")
        assert not manager.bids

    with ui.feature('Plugins/ebay/Snipe daemon/failed'):
        manager = _Manager(sniped=_row(LEAD + 1))
        manager.bid_error = 'Bid rejected'
        check(manager)
        ui.wait_until(lambda: manager.status('sniped') == 'failed',
                      timeout=6, message="A failed snipe wasn't marked")
        assert manager.rows['sniped'][1]['error'] == 'Bid rejected'

    with ui.feature('Plugins/ebay/Snipe daemon/ended'):
        manager = _Manager(over=_row(-5), sniped_over=_row(-5, max_bid=9))
        daemon = check(manager)
        assert manager.status('over') == manager.status('sniped_over') == (
            'ended')
        assert not daemon._snipes

    with ui.feature('Plugins/ebay/Snipe daemon/result'):
        late = -mod.RESULT_DELAY - 10
        manager = _Manager(
            won=_row(late, status='bid placed'),
            pending=_row(late, status='bid placed'),
            broken=_row(late, status='bid placed'),
            just_ended=_row(-10, status='bid placed'))
        manager.results = {'v1|won|0': 'won', 'v1|pending|0': None,
                           'v1|broken|0': RuntimeError('Down')}
        check(manager)
        assert [manager.status(r) for r in (
            'won', 'pending', 'broken', 'just_ended')] == [
            'won', 'bid placed', 'bid placed', 'bid placed']
        assert 'v1|just_ended|0' not in manager.asked, "Asked too early"

    with ui.feature('Plugins/ebay/Snipe daemon/final statuses'):
        rows = {status: _row(30, status=status)
                for status in api._module().FINAL_STATUSES}
        manager = _Manager(no_end=_row(None), **rows)
        daemon = check(manager)
        assert not manager.updates and not daemon._snipes, manager.updates

    with ui.feature('Plugins/ebay/Snipe daemon/stop'):
        manager = _Manager(sniped=_row(40))
        daemon = Daemon(system.manager)
        daemon.manager = manager
        loop = ui.run_on_main(asyncio.get_event_loop)
        running = asyncio.run_coroutine_threadsafe(daemon.start(), loop)
        ui.wait_until(lambda: daemon._snipes,
                      message="The running daemon didn't schedule the snipe")
        task = daemon._snipes['sniped']
        ui.run_on_main(daemon.stop)
        running.result(5)
        assert not daemon._snipes, daemon._snipes
        ui.wait_until(task.cancelled, message="The snipe wasn't cancelled")
        assert not manager.bids

    with ui.feature('Plugins/ebay/Snipe daemon'):
        assert mod.CHECK_INTERVAL == 30, mod.CHECK_INTERVAL
        ends = time.time() + LEAD + 2
        manager = _Manager(
            sniped=_row(LEAD + 2, max_bid=15),
            later=_row(2 * mod.CHECK_INTERVAL + LEAD + 60))
        bid_times = []
        place_bid = manager.place_bid

        async def timed_bid(*args):
            bid_times.append(time.time())
            await place_bid(*args)
        manager.place_bid = timed_bid
        daemon = Daemon(system.manager)
        daemon.manager = manager
        loop = ui.run_on_main(asyncio.get_event_loop)
        running = asyncio.run_coroutine_threadsafe(daemon.start(), loop)
        try:
            ui.wait_until(lambda: manager.status('sniped') == 'bid placed',
                          timeout=8, message="The running daemon didn't bid")
            assert manager.bids == [('v1|sniped|0', 15, 'GBP')], manager.bids
            early = ends - bid_times[0]
            assert 0 < early <= LEAD + 0.5, f"Bid {early:.1f}s before the end"
            assert manager.status('later') == 'watching'
            assert 'later' not in manager.refreshed
        finally:
            ui.run_on_main(daemon.stop)
            running.result(5)


def _ends(seconds):
    return (datetime.now(timezone.utc)
            + timedelta(seconds=seconds)).isoformat()


def _row(ends_in, snipe=True, max_bid=10.0, auction=True,
         status='watching'):
    """A watched item ending in ``ends_in`` seconds (None for no end)."""
    item = {'title': 'Camera', 'price': 5.0, 'currency': 'GBP',
            'auction': auction, 'status': status,
            'ends': '' if ends_in is None else _ends(ends_in)}
    return item, {'snipe': snipe, 'max_bid': max_bid}


class _Manager:
    """The EbayManager calls the daemon makes, over in-memory rows keyed
    by name, each item's id being ``v1|<name>|0``."""

    def __init__(self, **rows):
        self.rows = {name: (name, {**item, 'id': f'v1|{name}|0'}, config)
                     for name, (item, config) in rows.items()}
        self.bids, self.refreshed, self.updates, self.asked = [], [], [], []
        self.ends_on_refresh, self.results = {}, {}
        self.bid_error = None

    def status(self, row_id):
        return self.rows[row_id][1]['status']

    def setting(self, key, default=''):
        return LEAD if key == 'snipe_seconds' else default

    def watched(self):
        return [(row_id, dict(item), dict(config))
                for row_id, item, config in self.rows.values()]

    def watched_row(self, row_id):
        _, item, config = self.rows[row_id]
        return dict(item), dict(config)

    def update_item(self, row_id, **fields):
        self.updates.append((row_id, fields))
        self.rows[row_id][1].update(fields)

    async def refresh(self, row_id):
        self.refreshed.append(row_id)
        if row_id in self.ends_on_refresh:
            self.update_item(row_id, ends=self.ends_on_refresh[row_id])
        return self.watched_row(row_id)[0]

    async def place_bid(self, item_id, amount, currency):
        if self.bid_error:
            raise RuntimeError(self.bid_error)
        self.bids.append((item_id, amount, currency))

    async def bid_result(self, item_id):
        self.asked.append(item_id)
        result = self.results.get(item_id)
        if isinstance(result, Exception):
            raise result
        return result
