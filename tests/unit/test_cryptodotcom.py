from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from cryptofeed.exchanges.cryptodotcom import CryptoDotCom
from cryptofeed.util.history import CandleWatermark


pytestmark = pytest.mark.unit


def test_monthly_candle_ends_at_the_end_of_the_month():
    feed = object.__new__(CryptoDotCom)
    # the August 2026 bar opens 2026-08-01 00:00 UTC, the September bar 31 days later
    entry = {'o': '1', 'h': '1', 'l': '1', 'c': '1', 'v': '0', 't': 1785542400000, 'ut': 1788220800000}

    candle = feed._build_candle('BTC-USD', '1M', entry, True)

    assert candle.stop == 1788220800 - 1


def _candle_update(entry: dict) -> dict:
    return {'instrument_name': 'BTC_USDT', 'subscription': 'candlestick.1m.BTC_USDT', 'channel': 'candlestick',
            'interval': '1m', 'data': [entry]}


@pytest.mark.parametrize('closed_only', [True, False])
async def test_bar_is_closed_when_the_next_bar_starts(closed_only):
    feed = object.__new__(CryptoDotCom)
    feed.normalize_candle_interval = {value: key for key, value in CryptoDotCom.candle_interval_map.items()}
    feed.exchange_symbol_to_std_symbol = lambda symbol: 'BTC-USDT'
    feed.candle_closed_only = closed_only
    feed.candle_watermark = CandleWatermark()
    feed._candles = {}
    feed._candle_newest = {}
    feed.callback = AsyncMock()

    # each update only carries the bar that is open, the first update of the next bar is what closes it
    for entry in ({'o': '79146.26', 'h': '79424.99', 'l': '79136.96', 'c': '79376.03', 'v': '3.19351', 't': 1787581680000, 'ut': 1787581738712},
                  {'o': '79146.26', 'h': '79424.99', 'l': '79136.96', 'c': '79371.58', 'v': '3.2335', 't': 1787581680000, 'ut': 1787581739193},
                  {'o': '79371.57', 'h': '79371.57', 'l': '79371.57', 'c': '79371.57', 'v': '0.00012', 't': 1787581740000, 'ut': 1787581740031}):
        await feed._candle(_candle_update(entry), False, 0)

    candles = [call.args[1] for call in feed.callback.await_args_list]
    closed = [c for c in candles if c.closed]
    assert [(c.start, c.close, c.volume) for c in closed] == [(1787581680, Decimal('79371.58'), Decimal('3.2335'))]
    if not closed_only:
        # every update of the open bars is delivered too, the closed bar before the next one opens
        assert [(c.start, c.closed) for c in candles] == [(1787581680, False), (1787581680, False), (1787581680, True), (1787581740, False)]
