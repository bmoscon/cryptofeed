from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from cryptofeed.defines import BID, FUNDING, OPEN_INTEREST
from cryptofeed.exchanges.kraken_futures import KrakenFutures


pytestmark = pytest.mark.unit


def _make_feed():
    feed = object.__new__(KrakenFutures)
    feed.id = KrakenFutures.id
    feed.max_depth = 0
    feed._l2_book = {}
    feed._crossed_run = {}
    feed.cross_check = False
    feed._open_interest_cache = {}
    feed.seq_no = {}
    feed._channel_symbols = {
        FUNDING: {'PF_XBTUSD', 'IN_XBTUSD'},
        OPEN_INTEREST: {'PF_XBTUSD', 'IN_XBTUSD'},
    }
    feed.subscribed = lambda channel, symbol: symbol in feed._channel_symbols.get(channel, set())
    feed.exchange_symbol_to_std_symbol = lambda symbol: {
        'PF_XBTUSD': 'BTC-USD-PERP',
        'IN_XBTUSD': 'XBT-XBT',
    }[symbol]
    feed.book_callback = AsyncMock()
    feed.callback = AsyncMock()
    return feed


async def test_zero_qty_book_delete_for_absent_price_does_not_crash_or_emit_delta():
    feed = _make_feed()
    snap = {
        'feed': 'book_snapshot',
        'product_id': 'PF_XBTUSD',
        'timestamp': 1700000000000,
        'seq': 100,
        'bids': [{'price': 100.0, 'qty': 5.0}],
        'asks': [{'price': 101.0, 'qty': 6.0}],
    }
    await feed._book_snapshot(snap, 'BTC-USD-PERP', 1.0)

    absent_delete = {
        'feed': 'book',
        'product_id': 'PF_XBTUSD',
        'side': 'buy',
        'seq': 101,
        'price': 99.0,
        'qty': 0.0,
        'timestamp': 1700000001000,
    }
    await feed._book(absent_delete, 'BTC-USD-PERP', 2.0)

    book = feed._l2_book['BTC-USD-PERP']
    assert dict(book.book[BID]) == {Decimal('100.0'): Decimal('5.0')}
    assert feed.book_callback.await_args.kwargs['delta'] == {'bid': [], 'ask': []}


async def test_funding_handles_missing_or_null_next_funding_rate_time():
    feed = _make_feed()
    msg_missing = {
        'feed': 'ticker',
        'product_id': 'PF_XBTUSD',
        'time': 1700000000000,
        'relative_funding_rate': '0.0001',
        'relative_funding_rate_prediction': '0.0002',
        'markPrice': '50000.0',
    }
    await feed._funding(msg_missing, 'BTC-USD-PERP', 1.0)

    funding = feed.callback.await_args.args[1]
    assert funding.next_funding_time is None
    assert funding.rate == Decimal('0.0001')
    assert funding.predicted_rate == Decimal('0.0002')

    feed.callback.reset_mock()
    msg_null = {**msg_missing, 'next_funding_rate_time': None}
    await feed._funding(msg_null, 'BTC-USD-PERP', 2.0)

    funding_null = feed.callback.await_args.args[1]
    assert funding_null.next_funding_time is None

    feed.callback.reset_mock()
    msg_with_time = {**msg_missing, 'next_funding_rate_time': 1700003600000}
    await feed._funding(msg_with_time, 'BTC-USD-PERP', 3.0)

    funding_ts = feed.callback.await_args.args[1]
    assert funding_ts.next_funding_time == 1700003600.0


async def test_open_interest_handles_missing_null_and_zero_values():
    feed = _make_feed()
    msg_no_oi = {
        'feed': 'ticker',
        'product_id': 'IN_XBTUSD',
        'time': 1700000000000,
    }
    await feed._funding(msg_no_oi, 'XBT-XBT', 1.0)
    feed.callback.assert_not_awaited()

    msg_null_oi = {
        'feed': 'ticker',
        'product_id': 'PF_XBTUSD',
        'time': 1700000000000,
        'openInterest': None,
    }
    await feed._funding(msg_null_oi, 'BTC-USD-PERP', 2.0)
    feed.callback.assert_not_awaited()

    msg_zero_oi = {
        'feed': 'ticker',
        'product_id': 'PF_XBTUSD',
        'time': 1700000000000,
        'openInterest': 0,
    }
    await feed._funding(msg_zero_oi, 'BTC-USD-PERP', 3.0)
    oi_obj = feed.callback.await_args.args[1]
    assert oi_obj.open_interest == Decimal('0')
    assert isinstance(oi_obj.open_interest, Decimal)
