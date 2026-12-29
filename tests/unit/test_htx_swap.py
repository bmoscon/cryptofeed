import gzip
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from cryptofeed import _json as json
from cryptofeed.defines import BUY, SELL, TRADES
from cryptofeed.exchanges.htx_swap import HTXSwap
from cryptofeed.util.history import TradeWatermark


pytestmark = pytest.mark.unit


def _feed():
    # Avoid symbol discovery or any live exchange access.
    feed = object.__new__(HTXSwap)
    feed.exchange_symbol_to_std_symbol = lambda symbol: symbol + '-PERP'
    feed.trade_watermark = TradeWatermark()
    feed.callback = AsyncMock()
    return feed


@pytest.mark.parametrize('message, expected', [
    # recorded on the linear swap; amount, and the quantity and trade_turnover derived from it, count both sides,
    # so this is 1 contract (0.001 BTC per swap_contract_info) traded, not 2
    ({'ch': 'market.BTC-USDT.trade.detail', 'ts': 1787582029594, 'tick': {'id': 100126931117933, 'ts': 1787582029592, 'data': [
        {'amount': 2, 'quantity': 0.002, 'trade_turnover': 159.3846, 'ts': 1787582029592, 'id': 1001269311179330000, 'price': 79692.3, 'direction': 'buy'}]}},
     [(BUY, Decimal(1), Decimal('79692.3'))]),
    # recorded on the linear swap, two fills in one frame (100 DOGE per contract, quantity = amount * 100)
    ({'ch': 'market.DOGE-USDT.trade.detail', 'ts': 1787582029408, 'tick': {'id': 100024285212369, 'ts': 1787582029405, 'data': [
        {'amount': 426, 'quantity': 42600, 'trade_turnover': 3928.3164, 'ts': 1787582029405, 'id': 1000242852123690000, 'price': 0.092214, 'direction': 'sell'},
        {'amount': 236, 'quantity': 23600, 'trade_turnover': 2176.2268, 'ts': 1787582029405, 'id': 1000242852123690001, 'price': 0.092213, 'direction': 'sell'}]}},
     [(SELL, Decimal(213), Decimal('0.092214')), (SELL, Decimal(118), Decimal('0.092213'))]),
    # recorded on the coin-margined swap; the 79600 ask level it hit shrank from 1047 to 1019 contracts, by 28 not 56
    ({'ch': 'market.BTC-USD.trade.detail', 'ts': 1787582033479, 'tick': {'id': 100004767679822, 'ts': 1787582033478, 'data': [
        {'amount': 56, 'quantity': 0.07035175879396985, 'ts': 1787582033478, 'id': 1000047676798220000, 'price': 79600.0, 'direction': 'buy'}]}},
     [(BUY, Decimal(28), Decimal('79600.0'))]),
])
async def test_trade_amount_counts_one_side(message, expected):
    # HTX documents trade.detail amount as "quantity(Cont.). Sum of both buy and sell sides"
    feed = _feed()

    await feed.message_handler(gzip.compress(json.dumpb(message)), None, 1787582030.0)

    assert feed.callback.await_count == len(expected)
    for call, entry, (side, amount, price) in zip(feed.callback.await_args_list, message['tick']['data'], expected):
        channel, trade, _ = call.args
        assert channel == TRADES
        assert trade.symbol == message['ch'].split('.')[1] + '-PERP'
        assert trade.side == side
        assert trade.amount == amount
        assert trade.price == price
        assert trade.id == str(entry['id'])
        assert trade.timestamp == entry['ts'] / 1000.0
