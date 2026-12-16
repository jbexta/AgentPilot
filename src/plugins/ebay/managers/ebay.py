import json
import time
from datetime import datetime, timezone

import aiohttp

from utils import sql
from utils.helpers import set_module_type

API_ROOT = 'https://api.ebay.com'
API_NAME = 'eBay'
KEYS_URL = 'https://developer.ebay.com/my/keys'
TABLE = 'ebay_watching'
APP_SCOPE = 'https://api.ebay.com/oauth/api_scope'
BID_SCOPE = 'https://api.ebay.com/oauth/api_scope/buy.offer.auction'
# marketplace: currency
MARKETPLACES = {
    'EBAY_GB': 'GBP', 'EBAY_US': 'USD', 'EBAY_AU': 'AUD', 'EBAY_CA': 'CAD',
    'EBAY_DE': 'EUR', 'EBAY_FR': 'EUR', 'EBAY_IT': 'EUR', 'EBAY_ES': 'EUR',
    'EBAY_IE': 'EUR', 'EBAY_NL': 'EUR',
}
# label: Browse API sort
SORTS = {
    'Ending soonest': 'endingSoonest',
    'Newly listed': 'newlyListed',
    'Lowest price': 'price',
    'Highest price': '-price',
    'Best match': '',
}
PAGE_SIZE = 50
# watched item statuses the daemon no longer acts on
FINAL_STATUSES = ('won', 'lost', 'ended', 'missed', 'failed')


def parse_time(text):
    return datetime.fromisoformat(text.replace('Z', '+00:00'))


def seconds_left(item):
    if not item.get('ends'):
        return None
    return (parse_time(item['ends'])
            - datetime.now(timezone.utc)).total_seconds()


def normalize(item):
    """A Browse API item or item summary as the fields the plugin uses."""
    price = item.get('currentBidPrice') or item.get('price') or {}
    return {
        'id': item['itemId'],
        'title': item.get('title', ''),
        'price': float(price.get('value', 0)),
        'currency': price.get('currency', ''),
        'bids': item.get('bidCount', 0),
        'ends': item.get('itemEndDate', ''),
        'auction': 'AUCTION' in item.get('buyingOptions', []),
        'condition': item.get('condition', ''),
        'seller': item.get('seller', {}).get('username', ''),
        'url': item.get('itemWebUrl', ''),
    }


@set_module_type(module_type='Managers')
class EbayManager:
    """Searches eBay, keeps the watched items and places their snipes."""

    def __init__(self, system):
        self.system = system
        self._tokens = {}  # scope: (token, expiry)

    def load(self):
        sql.define_table(TABLE)
        secrets = self.system.secrets
        secrets.declare(
            'EBAY_APP_ID', f'App ID of a keyset from {KEYS_URL}', 'ebay')
        secrets.declare(
            'EBAY_CERT_ID', f'Cert ID of a keyset from {KEYS_URL}', 'ebay')
        secrets.declare(
            'EBAY_REFRESH_TOKEN',
            'User refresh token with the buy.offer.auction scope, '
            f'needed to bid. Generate one under User Tokens at {KEYS_URL}',
            'ebay')
        secrets.migrate_api(API_NAME, 'EBAY_APP_ID', 'EBAY_CERT_ID')
        config = self.system.config
        if 'ebay.refresh_token' in config and secrets.migrate(
                'EBAY_REFRESH_TOKEN', config['ebay.refresh_token']):
            del config['ebay.refresh_token']

    def setting(self, key, default=''):
        return self.system.config.get(f'ebay.{key}', default)

    @property
    def marketplace(self):
        return self.setting('marketplace', 'EBAY_GB')

    # ---- api ----

    async def _token(self, scope):
        """An OAuth access token, cached until shortly before it expires.

        The app token comes from the App ID and Cert ID; the bidding token
        also needs a user refresh token, set in the eBay settings.
        """
        token, expiry = self._tokens.get(scope, (None, 0))
        if token and time.time() < expiry - 60:
            return token
        secrets = self.system.secrets
        app_id = secrets.get('EBAY_APP_ID')
        cert_id = secrets.get('EBAY_CERT_ID')
        if not app_id or not cert_id:
            raise RuntimeError(
                f'Create a keyset at <a href="{KEYS_URL}">'
                'developer.ebay.com</a>, then set its App ID and Cert ID '
                'in Settings > Secrets.')
        if scope == APP_SCOPE:
            data = {'grant_type': 'client_credentials', 'scope': scope}
        else:
            refresh_token = secrets.get('EBAY_REFRESH_TOKEN')
            if not refresh_token:
                raise RuntimeError(
                    'Bidding needs a user refresh token. Generate one '
                    f'under User Tokens at <a href="{KEYS_URL}">'
                    'developer.ebay.com</a> and set it in Settings > '
                    'Secrets.')
            data = {'grant_type': 'refresh_token',
                    'refresh_token': refresh_token, 'scope': scope}
        async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=30)) as session:
            async with session.post(
                    f'{API_ROOT}/identity/v1/oauth2/token', data=data,
                    auth=aiohttp.BasicAuth(app_id, cert_id)) as resp:
                body = await resp.json(content_type=None)
                if resp.status != 200:
                    raise RuntimeError(
                        'eBay sign in failed: '
                        f"{body.get('error_description', resp.reason)}")
        self._tokens[scope] = (body['access_token'],
                               time.time() + body['expires_in'])
        return body['access_token']

    async def _request(self, method, path, scope=APP_SCOPE, **kwargs):
        headers = {
            'Authorization': f'Bearer {await self._token(scope)}',
            'X-EBAY-C-MARKETPLACE-ID': self.marketplace,
        }
        async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=30)) as session:
            async with session.request(
                    method, API_ROOT + path, headers=headers,
                    **kwargs) as resp:
                body = await resp.json(content_type=None) or {}
                if resp.status >= 400:
                    errors = body.get('errors') or [{}]
                    raise RuntimeError(
                        f'eBay error {resp.status}: '
                        f"{errors[0].get('message', resp.reason)}")
                return body

    async def search(self, text, auctions_only=True, max_price=None,
                     sort='endingSoonest', page=0):
        """Find a page of listings.

        Returns
        -------
        dict
            ``{'total', 'items'}``.
        """
        filters = []
        if auctions_only:
            filters.append('buyingOptions:{AUCTION}')
        if max_price:
            filters.append(f'price:[..{max_price}],'
                           f'priceCurrency:{MARKETPLACES[self.marketplace]}')
        params = {'q': text, 'limit': PAGE_SIZE, 'offset': page * PAGE_SIZE}
        if filters:
            params['filter'] = ','.join(filters)
        if sort:
            params['sort'] = sort
        data = await self._request(
            'GET', '/buy/browse/v1/item_summary/search', params=params)
        return {'total': data.get('total', 0),
                'items': [normalize(i) for i in data.get('itemSummaries', [])]}

    async def get_item(self, item_id):
        return normalize(await self._request(
            'GET', f'/buy/browse/v1/item/{item_id}'))

    async def place_bid(self, item_id, amount, currency):
        """Place a proxy bid of up to ``amount`` through the Offer API."""
        await self._request(
            'POST', f'/buy/offer/v1_beta/bidding/{item_id}/place_proxy_bid',
            scope=BID_SCOPE,
            json={'maxAmount': {'currency': currency,
                                'value': f'{amount:.2f}'}})

    async def bid_result(self, item_id):
        """``'won'`` or ``'lost'`` once the auction ended, else None."""
        data = await self._request(
            'GET', f'/buy/offer/v1_beta/bidding/{item_id}', scope=BID_SCOPE)
        if data.get('auctionStatus') != 'ENDED':
            return None
        return 'won' if data.get('highBidder') else 'lost'

    # ---- watched items ----

    def watched_ids(self):
        return set(sql.get_results(
            f"SELECT json_extract(metadata, '$.id') FROM {TABLE}",
            return_type='list'))

    def watch(self, item):
        sql.execute(
            f"INSERT INTO {TABLE} (name, config, metadata) VALUES (?, ?, ?)",
            (item['title'],
             json.dumps({'max_bid': 0.0, 'snipe': False, 'notes': ''}),
             json.dumps({**item, 'status': 'watching'})))

    def unwatch(self, item_id):
        sql.execute(
            f"DELETE FROM {TABLE} WHERE json_extract(metadata, '$.id') = ?",
            (item_id,))

    def watched(self):
        """Every watched row as ``(row id, item, config)``."""
        return [(row_id, json.loads(metadata), json.loads(config))
                for row_id, metadata, config in sql.get_results(
                    f"SELECT id, metadata, config FROM {TABLE}")]

    def watched_row(self, row_id):
        metadata, config = sql.get_results(
            f"SELECT metadata, config FROM {TABLE} WHERE id = ?",
            (row_id,))[0]
        return json.loads(metadata), json.loads(config)

    def update_item(self, row_id, **fields):
        sql.execute(
            f"UPDATE {TABLE} SET metadata = json_patch(metadata, ?) "
            f"WHERE id = ?", (json.dumps(fields), row_id))

    async def refresh(self, row_id):
        """Fetch a watched item's latest price, bids and end time."""
        item, _ = self.watched_row(row_id)
        latest = await self.get_item(item['id'])
        self.update_item(row_id, **latest)
        return {**item, **latest}
