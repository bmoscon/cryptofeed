from unittest.mock import AsyncMock

import pytest

from cryptofeed.exchanges.htx import HTX


pytestmark = pytest.mark.unit


def _feed():
    feed = object.__new__(HTX)
    feed.normalize_candle_interval = {value: key for key, value in HTX.candle_interval_map.items()}
    feed.exchange_symbol_to_std_symbol = lambda symbol: 'BTC-USDT'
    feed._candle = AsyncMock()
    return feed


def _msg(start: int, period: str) -> dict:
    return {
        'ch': f'market.btcusdt.kline.{period}',
        'ts': start * 1000 + 500,
        'tick': {'id': start, 'open': '1', 'close': '1', 'low': '1', 'high': '1', 'amount': '0', 'vol': '0', 'count': 0}
    }


@pytest.mark.parametrize('start, period, stop', [
    # the August 2026 bar opens 2026-08-01 00:00 UTC+8 and the September bar 31 days later
    (1785513600, '1mon', 1788192000 - 1),
    # December rolls over into January of the next year
    (1796054400, '1mon', 1798732800 - 1),
    # 2028 is a leap year, so its bar runs for 366 days
    (1830268800, '1year', 1861891200 - 1),
    # fixed-length intervals are unchanged
    (1785513600, '1week', 1785513600 + 604800 - 1),
])
async def test_calendar_candles_stop_at_the_end_of_the_period(start, period, stop):
    feed = _feed()

    await feed._candles(_msg(start, period), 'btcusdt', period, 0)

    candle = feed._candle.await_args.args[0]
    assert candle.start == start
    assert candle.stop == stop
