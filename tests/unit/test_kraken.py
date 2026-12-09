from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from cryptofeed.exchanges.kraken import Kraken
from cryptofeed.util.history import CandleWatermark


pytestmark = pytest.mark.unit


def _feed(closed_only: bool) -> Kraken:
    feed = object.__new__(Kraken)
    feed.normalize_candle_interval = {value: key for key, value in Kraken.candle_interval_map.items()}
    feed.exchange_symbol_to_std_symbol = lambda symbol: 'BNB-USD'
    feed.candle_closed_only = closed_only
    feed.candle_watermark = CandleWatermark()
    feed.candle_grace = 5.0
    feed._candle_held = {}
    feed._candle_due = {}
    feed._candle_dropped = {}
    feed.callback = AsyncMock()
    return feed


def _ohlc_update(timestamp: str, begin: str, close: str, trades: int, volume: str) -> str:
    return ('{"channel":"ohlc","type":"update","timestamp":"%s","data":[{"symbol":"BNB/USD","open":707.25,"high":%s,'
            '"low":707.25,"close":%s,"trades":%d,"volume":%s,"vwap":707.50,"interval_begin":"%s","interval":1}]}'
            % (timestamp, close, close, trades, volume, begin))


@pytest.mark.parametrize('closed_only', [True, False])
async def test_candle_is_closed_when_the_next_interval_starts(closed_only):
    feed = _feed(closed_only)
    conn = SimpleNamespace(uuid='ohlc')

    # updates are only sent on trades and carry no close flag, the first trade of the next interval closes the candle
    for receipt, msg in ((1787583229.6, _ohlc_update('2026-08-24T14:53:49.505336674Z', '2026-08-24T14:53:00.000000000Z', '707.67', 2, '0.05330')),
                         (1787583232.2, _ohlc_update('2026-08-24T14:53:52.102985938Z', '2026-08-24T14:53:00.000000000Z', '707.78', 3, '0.23040')),
                         (1787583246.0, _ohlc_update('2026-08-24T14:54:05.957883498Z', '2026-08-24T14:54:00.000000000Z', '707.85', 1, '0.30311'))):
        await feed.message_handler(msg, conn, receipt)

    candles = [call.args[1] for call in feed.callback.await_args_list]
    closed = [c for c in candles if c.closed]
    assert [(c.start, c.close, c.trades, c.volume) for c in closed] == [(1787583180, Decimal('707.78'), 3, Decimal('0.23040'))]
    if not closed_only:
        # every update of the open candles is delivered too, the closed candle before the next one opens
        assert [(c.start, c.closed) for c in candles] == [(1787583180, False), (1787583180, False), (1787583180, True), (1787583240, False)]
