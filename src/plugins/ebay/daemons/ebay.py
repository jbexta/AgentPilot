import asyncio
import logging

from gui import system
from plugins.ebay.managers.ebay import FINAL_STATUSES, seconds_left

CHECK_INTERVAL = 30
RESULT_DELAY = 120  # seconds after the end before asking who won

logger = logging.getLogger(__name__)


class EbayDaemon:
    """Bids each sniped item's max bid a few seconds before it ends."""

    def __init__(self, system):
        self.system = system
        self._stopped = asyncio.Event()
        self._snipes = {}  # row id: task

    @property
    def manager(self):
        return system.manager.ebay

    async def start(self):
        self._stopped.clear()
        while not self._stopped.is_set():
            await self.check()
            try:
                await asyncio.wait_for(
                    self._stopped.wait(), timeout=CHECK_INTERVAL)
            except asyncio.TimeoutError:
                pass

    def stop(self):
        self._stopped.set()
        for task in self._snipes.values():
            task.cancel()
        self._snipes.clear()

    async def check(self):
        lead = self.manager.setting('snipe_seconds', 6)
        for row_id, item, config in self.manager.watched():
            status = item.get('status', 'watching')
            left = seconds_left(item)
            if status in FINAL_STATUSES or left is None:
                continue
            if status == 'bid placed':
                if left < -RESULT_DELAY:
                    await self.record_result(row_id, item)
            elif left < 0:
                self.manager.update_item(row_id, status='ended')
            elif (config.get('snipe') and config.get('max_bid')
                    and item.get('auction') and row_id not in self._snipes
                    and left < 2 * CHECK_INTERVAL + lead):
                task = asyncio.create_task(self.snipe(row_id, lead))
                task.add_done_callback(
                    lambda _, r=row_id: self._snipes.pop(r, None))
                self._snipes[row_id] = task

    async def snipe(self, row_id, lead):
        try:
            item = await self.manager.refresh(row_id)
            await asyncio.sleep(max(0, seconds_left(item) - lead))
            # the user may have changed or cancelled the snipe meanwhile
            item, config = self.manager.watched_row(row_id)
            if not config.get('snipe'):
                return
            if seconds_left(item) <= 0:
                self.manager.update_item(row_id, status='missed')
                return
            await self.manager.place_bid(
                item['id'], config['max_bid'], item['currency'])
            self.manager.update_item(row_id, status='bid placed')
        except RuntimeError as e:
            logger.warning('eBay snipe %s failed: %s', row_id, e)
            self.manager.update_item(row_id, status='failed', error=str(e))

    async def record_result(self, row_id, item):
        try:
            result = await self.manager.bid_result(item['id'])
        except RuntimeError as e:
            logger.warning('eBay result for %s failed: %s', row_id, e)
            return
        if result:
            self.manager.update_item(row_id, status=result)
