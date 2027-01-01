from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from cryptofeed.defines import CANDLES
from cryptofeed.exchanges.kucoin import KuCoin
from cryptofeed.exchanges.kucoin_futures import KuCoinFutures
from cryptofeed.util.history import CandleWatermark


pytestmark = pytest.mark.unit


@pytest.mark.parametrize('exchange, message, traded', [
    # recorded, the last frame of a minute in which the trade channel sent 104 trades adding up to 0.62130636 BTC
    (KuCoin,
     {'T': 'kline.SPOT', 'P': 1798757639456892182, 'd': {
         'a': '61780.950490208', 's': 'BTC-USDT', 'C': 1798757640, 'c': '49723.4', 'S': False, 'v': '1.24261272',
         'h': '49727.2', 'i': '1min', 'l': '49711', 'O': 1798757580, 'o': '49727.2'}},
     Decimal('0.62130636')),
    # recorded in the same minute, 8 trades adding up to 59 contracts
    (KuCoinFutures,
     {'T': 'kline.FUTURES', 'P': 1798757643011639510, 'd': {
         'a': '5860.5688', 's': 'XBTUSDTM', 'C': 1798757640, 'c': '49665.7', 'S': False, 'v': '118',
         'h': '49671.7', 'i': '1min', 'l': '49662', 'O': 1798757580, 'o': '49665.4'}},
     Decimal(59)),
])
async def test_candle_volume_counts_one_side(exchange, message, traded):
    # Avoid symbol discovery or any live exchange access.
    feed = object.__new__(exchange)
    feed.normalize_candle_interval = {venue: std for std, venue in exchange.candle_interval_map.items()}
    feed.candle_watermark = CandleWatermark()
    feed.candle_closed_only = False
    feed._open_candles = {}
    feed.callback = AsyncMock()

    await feed._candles(message, 'BTC-USDT', 1798757640.0)

    channel, candle, _ = feed.callback.await_args.args
    assert channel == CANDLES
    assert candle.volume == traded
