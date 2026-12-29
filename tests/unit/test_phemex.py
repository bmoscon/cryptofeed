from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from cryptofeed.exchanges.phemex import Phemex


pytestmark = pytest.mark.unit


def test_candle_intervals_map_to_phemex_resolutions():
    assert Phemex.candle_interval_map['1m'] == 60
    assert Phemex.candle_interval_map['5m'] == 300
    assert Phemex.candle_interval_map['15m'] == 900
    assert Phemex.candle_interval_map['30m'] == 1800
    assert Phemex.candle_interval_map['1h'] == 3600
    assert Phemex.candle_interval_map['4h'] == 14400
    assert Phemex.candle_interval_map['1d'] == 86400
    assert Phemex.candle_interval_map['1w'] == 604800
    assert Phemex.candle_interval_map['1M'] == 2592000
    assert Phemex.candle_interval_map['1Q'] == 7776000
    assert Phemex.candle_interval_map['1Y'] == 31104000


def test_spot_tick_size_is_a_number():
    data = {'data': {
        'currencies': [{'currency': 'BTC', 'valueScale': 8}, {'currency': 'USDT', 'valueScale': 8}],
        'products': [
            {'symbol': 'sBTCUSDT', 'displaySymbol': 'BTC / USDT', 'type': 'Spot', 'status': 'Listed', 'baseCurrency': 'BTC',
             'priceScale': 8, 'quoteTickSize': '0.01 USDT', 'quoteTickSizeEv': 1000000},
            {'symbol': 'BTCUSDT', 'displaySymbol': 'BTC / USDT', 'type': 'PerpetualV2', 'status': 'Listed', 'tickSize': Decimal('0.1')},
        ],
    }}
    _, info = Phemex._parse_symbol_data(data)
    assert info['tick_size']['BTC-USDT'] == Decimal('0.01')
    assert info['tick_size']['BTC-USDT-PERP'] == Decimal('0.1')


async def test_monthly_candle_stops_at_the_start_of_the_next_month():
    feed = object.__new__(Phemex)
    feed.candle_interval = '1M'
    feed.exchange_symbol_to_std_symbol = lambda symbol: 'BTC-USDT-PERP'
    feed._candles = AsyncMock()
    # the August 2026 bar opens 2026-08-01 00:00 UTC, the September bar 31 days later
    msg = {'symbol': 'BTCUSDT', 'kline_p': [[1785542400, 2592000, '1', '1', '1', '1', '1', '0', '0']]}

    await feed._candle_p(msg, 0)

    assert feed._candles.await_args.args[2][0].stop == 1788220800
