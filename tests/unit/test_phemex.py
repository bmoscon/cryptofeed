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


def _make_book_feed():
    feed = object.__new__(Phemex)
    feed.id = Phemex.id
    feed.max_depth = 0
    feed._l2_book = {}
    feed._crossed_run = {}
    feed.cross_check = False
    feed.price_scale = {'BTC-USD-PERP': 10 ** 4}
    feed.size_scale = {'BTC-USD-PERP': 1}
    feed.exchange_symbol_to_std_symbol = lambda symbol: {
        'BTCUSD': 'BTC-USD-PERP',
        'BTCUSDT': 'BTC-USDT-PERP',
    }[symbol]
    feed.book_callback = AsyncMock()
    return feed


async def test_v1_incremental_book_before_snapshot_is_ignored():
    feed = _make_book_feed()
    msg = {
        'book': {'asks': [], 'bids': [[345475000, 14340]]},
        'depth': 30,
        'sequence': 9047872983,
        'symbol': 'BTCUSD',
        'timestamp': 1625329629283990943,
        'type': 'incremental',
    }

    await feed._book(msg, 100.0)

    assert 'BTC-USD-PERP' not in feed._l2_book
    feed.book_callback.assert_not_awaited()


async def test_v2_incremental_book_before_snapshot_is_ignored():
    feed = _make_book_feed()
    msg = {
        'depth': 30,
        'orderbook_p': {'asks': [['64280', '0.093']], 'bids': [['64270.6', '0.233']]},
        'sequence': 12903876710,
        'symbol': 'BTCUSDT',
        'timestamp': 1786993351151333998,
        'type': 'incremental',
    }

    await feed._book_p(msg, 100.0)

    assert 'BTC-USDT-PERP' not in feed._l2_book
    feed.book_callback.assert_not_awaited()


async def test_snapshot_filters_zero_quantity_levels():
    feed = _make_book_feed()
    snap = {
        'orderbook_p': {
            'asks': [['101', '6'], ['102', '0']],
            'bids': [['100', '5'], ['99', '0']],
        },
        'symbol': 'BTCUSDT',
        'timestamp': 1786993351151333998,
        'type': 'snapshot',
    }
    await feed._book_p(snap, 100.0)

    book = feed._l2_book['BTC-USDT-PERP']
    assert dict(book.book.bids) == {Decimal('100'): Decimal('5')}
    assert dict(book.book.asks) == {Decimal('101'): Decimal('6')}


async def test_repeated_delete_for_absent_price_is_omitted_from_delta():
    feed = _make_book_feed()
    snap = {
        'orderbook_p': {
            'asks': [['101', '6']],
            'bids': [['100', '5']],
        },
        'symbol': 'BTCUSDT',
        'timestamp': 1786993351151333998,
        'type': 'snapshot',
    }
    await feed._book_p(snap, 100.0)

    inc = {
        'orderbook_p': {
            'asks': [['102', '0']],
            'bids': [['99', '0'], ['100', '4']],
        },
        'symbol': 'BTCUSDT',
        'timestamp': 1786993351151334998,
        'type': 'incremental',
    }
    await feed._book_p(inc, 101.0)

    book = feed._l2_book['BTC-USDT-PERP']
    delta = feed.book_callback.await_args.kwargs['delta']
    assert delta == {'bid': [(Decimal('100'), Decimal('4'))], 'ask': []}
    assert dict(book.book.bids) == {Decimal('100'): Decimal('4')}
    assert dict(book.book.asks) == {Decimal('101'): Decimal('6')}
