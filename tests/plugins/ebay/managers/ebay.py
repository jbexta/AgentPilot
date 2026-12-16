"""eBay API calls and parsing, against a fake aiohttp with canned JSON."""
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from gui import system
from gui.tests import _load_mirror
from utils import sql

fh = _load_mirror('utils.fake_http')
run = fh.run
TOTAL = 120  # listings found for any search but 'nothing'
SECRETS = {'EBAY_APP_ID': 'app', 'EBAY_CERT_ID': 'cert',
           'EBAY_REFRESH_TOKEN': 'refresh'}


def test_ebay_api(main, ui):
    mgr = system.manager.ebay
    mod = _module()
    with ebay() as api, fh.kept_config('ebay.marketplace'):
        fh.unset_config(ui, 'ebay.marketplace')
        with ui.feature('Plugins/ebay/eBay API/credentials'):
            names = sql.get_results(
                "SELECT name FROM secrets WHERE kind = 'ebay'",
                return_type='list')
            assert set(SECRETS) <= set(names), names
            migrated = _reload_with_old_refresh_token(ui, mgr)
            assert migrated == [('EBAY_REFRESH_TOKEN', 'old-token')], migrated
            assert 'ebay.refresh_token' not in system.manager.config

        with ui.feature('Plugins/ebay/eBay API/tokens'):
            run(ui, mgr.get_item('v1|1|0'))
            run(ui, mgr.get_item('v1|1|0'))
            tokens = [c for c in api.calls if c.path.endswith('/token')]
            assert len(tokens) == 1, "The app token wasn't reused"
            token, _ = mgr._tokens[mod.APP_SCOPE]
            mgr._tokens[mod.APP_SCOPE] = (token, time.time() + 30)
            run(ui, mgr.get_item('v1|1|0'))
            assert len([c for c in api.calls if c.path.endswith('/token')]) \
                == 2, "A token about to expire was reused"
            run(ui, mgr.bid_result('v1|1|0'))
            bid_token = [c for c in api.calls if c.path.endswith('/token')][-1]
            assert bid_token.kwargs['data']['grant_type'] == 'refresh_token'

        with ui.feature('Plugins/ebay/eBay API/missing keys'):
            mgr._tokens.clear()
            api.secrets['EBAY_CERT_ID'] = ''
            _assert_fails(ui, mgr.get_item('x'), 'App ID and Cert ID')
            _assert_fails(ui, mgr.get_item('x'), mod.KEYS_URL)
            api.secrets.update(SECRETS, EBAY_REFRESH_TOKEN='')
            _assert_fails(ui, mgr.place_bid('x', 5, 'GBP'),
                          'Bidding needs a user refresh token')
            api.secrets.update(SECRETS)

        with ui.feature('Plugins/ebay/eBay API/errors'):
            mgr._tokens.clear()
            api.fail = (400, {'error_description': 'bad client'}, '/token')
            _assert_fails(ui, mgr.get_item('x'),
                          'eBay sign in failed: bad client')
            api.fail = (404, {'errors': [{'message': 'No item'}]}, '/item/')
            _assert_fails(ui, mgr.get_item('x'), 'eBay error 404: No item')
            api.fail = (500, None, '/item/')
            _assert_fails(ui, mgr.get_item('x'),
                          'eBay error 500: Internal Server Error')
            api.fail = None

        with ui.feature('Plugins/ebay/eBay API/marketplace'):
            run(ui, mgr.get_item('x'))
            assert _marketplace(api) == 'EBAY_GB'
            fh.set_config(ui, 'ebay.marketplace', 'EBAY_US')
            run(ui, mgr.get_item('x'))
            assert _marketplace(api) == 'EBAY_US'
            run(ui, mgr.search('lamp', max_price='25'))
            assert api.calls[-1].kwargs['params']['filter'].endswith(
                'priceCurrency:USD')
            fh.unset_config(ui, 'ebay.marketplace')

        with ui.feature('Plugins/ebay/eBay API/place bid'):
            run(ui, mgr.place_bid('v1|7|0', 12.5, 'GBP'))
            amount = api.calls[-1].kwargs['json']['maxAmount']
            assert amount == {'currency': 'GBP', 'value': '12.50'}, amount

        with ui.feature('Plugins/ebay/eBay API/bid result'):
            for answer, result in (
                    ({'auctionStatus': 'ENDED', 'highBidder': True}, 'won'),
                    ({'auctionStatus': 'ENDED', 'highBidder': False}, 'lost'),
                    ({'auctionStatus': 'ACTIVE'}, None)):
                api.bidding = answer
                assert run(ui, mgr.bid_result('v1|7|0')) == result, answer

        with ui.feature('Plugins/ebay/eBay API/refresh item'):
            item = mod.normalize(item_json(1))
            row_id = watch(item)
            try:
                api.price = 99.0
                latest = run(ui, mgr.refresh(row_id))
                assert latest['price'] == 99.0, latest
                stored, config = mgr.watched_row(row_id)
                assert (stored['price'], stored['status']) == (
                    99.0, 'watching'), stored
                assert config == {'max_bid': 0.0, 'snipe': False,
                                  'notes': ''}, config
            finally:
                unwatch_all()

        with ui.feature('Plugins/ebay/eBay API'):
            mgr._tokens.clear()
            found = run(ui, mgr.search('lamp'))
            run(ui, mgr.place_bid('v1|0|0', 7, 'GBP'))
            assert found['total'] == TOTAL and len(found['items']) == 50

    with ui.feature('Plugins/ebay/eBay API/item parsing'):
        item = mod.normalize(item_json(0))
        assert (item['price'], item['currency'], item['bids'],
                item['auction'], item['seller'], item['condition']) == (
            12.5, 'GBP', 3, True, 'seller0', 'Used')
        fixed = mod.normalize(item_json(4))
        assert (fixed['price'], fixed['bids'], fixed['auction'],
                fixed['ends']) == (1234.0, 0, False, '')
        bare = mod.normalize({'itemId': 'x'})
        assert (bare['title'], bare['price'], bare['currency'],
                bare['seller'], bare['url']) == ('', 0.0, '', '', '')


def item_json(n, price=None):
    """A Browse API listing. 0-3 are auctions ending in about a day, 3
    hours, 5 minutes and in the past; others are Buy it now."""
    ends = {0: timedelta(days=1, hours=2, seconds=30),
            1: timedelta(hours=3, minutes=10, seconds=30),
            2: timedelta(minutes=5, seconds=30),
            3: timedelta(seconds=-60)}.get(n)
    item = {
        'itemId': f'v1|{n}|0', 'title': f'Camera {n}',
        'condition': 'Used', 'seller': {'username': f'seller{n}'},
        'itemWebUrl': f'https://ebay.invalid/itm/{n}',
    }
    if ends is None:
        item.update(buyingOptions=['FIXED_PRICE'],
                    price={'value': price or '1234.00', 'currency': 'GBP'})
    else:
        when = datetime.now(timezone.utc) + ends
        item.update(
            buyingOptions=['AUCTION'], bidCount=3,
            itemEndDate=when.strftime('%Y-%m-%dT%H:%M:%S.000Z'),
            currentBidPrice={'value': str(price or 12.5), 'currency': 'GBP'})
    return item


def watch(item):
    system.manager.ebay.watch(item)
    return sql.get_scalar(f"SELECT MAX(id) FROM {_module().TABLE}")


def unwatch_all():
    """Delete the watched rows of the test listings."""
    sql.execute(f"DELETE FROM {_module().TABLE} "
                "WHERE json_extract(metadata, '$.id') LIKE 'v1|%|0'")


@contextmanager
def ebay():
    """Answer the manager's eBay calls with canned JSON, with test keys and
    no cached tokens. Set ``fail`` to ``(status, body, path part)`` to fail
    the calls to that path, or a keyword to fail searches for it."""
    mgr = system.manager.ebay
    mod = _module()
    api = SimpleNamespace(calls=[], fail=None, price=None, bidding={},
                          secrets=dict(SECRETS))

    def respond(method, url, kwargs):
        path = url.removeprefix(mod.API_ROOT)
        api.calls.append(SimpleNamespace(
            method=method, path=path, kwargs=kwargs))
        if isinstance(api.fail, tuple) and api.fail[2] in path:
            return api.fail[:2]
        if path.endswith('/token'):
            return 200, {'access_token': f'token-{len(api.calls) - 1}',
                         'expires_in': 7200}
        if path.endswith('/item_summary/search'):
            return _search_page(api, kwargs['params'])
        if '/bidding/' in path:
            return 200, ({} if method == 'POST' else api.bidding)
        n = int(path.split('|')[1]) if '|' in path else 4
        return 200, item_json(n, price=api.price)

    secrets = mgr.system.secrets
    get_secret = secrets.get
    kept_tokens = dict(mgr._tokens)
    real_http = mod.aiohttp
    secrets.get = lambda name, default='': (
        api.secrets.get(name, '') if name in SECRETS
        else get_secret(name, default))
    mod.aiohttp = fh.FakeAiohttp(respond)
    mgr._tokens.clear()
    try:
        yield api
    finally:
        mod.aiohttp = real_http
        mgr._tokens.clear()
        mgr._tokens.update(kept_tokens)
        del secrets.get


def _search_page(api, params):
    if api.fail and api.fail == params['q']:
        return 500, {'errors': [{'message': 'Search broke'}]}
    if params['q'] == 'nothing':
        return 200, {'total': 0}
    first = params['offset']
    return 200, {'total': TOTAL, 'itemSummaries': [
        item_json(n) for n in range(first, min(first + params['limit'],
                                               TOTAL))]}


def _reload_with_old_refresh_token(ui, mgr):
    """Load the manager with a refresh token in the old setting, and
    return what it moved into the secrets (without touching the
    keyring)."""
    secrets = mgr.system.secrets
    migrated = []
    secrets.migrate = lambda name, value: migrated.append((name, value)) or 1
    secrets.migrate_api = lambda *args: None
    try:
        with fh.kept_config('ebay.refresh_token'):
            fh.set_config(ui, 'ebay.refresh_token', 'old-token')
            ui.run_on_main(mgr.load)
            assert 'ebay.refresh_token' not in system.manager.config, (
                "The old refresh token setting was kept")
    finally:
        del secrets.migrate
        del secrets.migrate_api
    return migrated


def _assert_fails(ui, coro, message):
    try:
        run(ui, coro)
    except RuntimeError as e:
        assert message in str(e), f"{message!r} not in {str(e)!r}"
    else:
        raise AssertionError(f"Didn't fail with {message!r}")


def _marketplace(api):
    return api.calls[-1].kwargs['headers']['X-EBAY-C-MARKETPLACE-ID']


def _module():
    return sys.modules[type(system.manager.ebay).__module__]
