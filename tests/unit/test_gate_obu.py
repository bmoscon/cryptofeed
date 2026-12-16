'''
Copyright (C) 2017-2026 Bryant Moscon - bmoscon@gmail.com

Please see the LICENSE file for the terms and conditions
associated with this software.
'''
import json
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from cryptofeed.defines import ASK, BID, L2_BOOK
from cryptofeed.exceptions import MissingSequenceNumber
from cryptofeed.exchanges.gate import Gate


pytestmark = pytest.mark.unit


def obu_feed(depth=400):
    # Avoid symbol discovery or any live exchange access.
    feed = Gate(obu_depth=depth)
    feed.exchange_symbol_to_std_symbol = lambda symbol: symbol.replace('_', '-')
    feed.book_callback = AsyncMock()
    feed._reset()
    return feed


def full(u, bids, asks, symbol='BTC_USDT'):
    # the shape of the first push on a spot.obu subscription
    return {'channel': 'spot.obu', 'event': 'update', 'time_ms': 1797337211148,
            'result': {'t': 1797337211147, 'full': True, 's': f'ob.{symbol}.400', 'u': u, 'b': bids, 'a': asks}}


def update(first, last, bids=None, asks=None, symbol='BTC_USDT'):
    result = {'t': 1797337211247, 's': f'ob.{symbol}.400', 'U': first, 'u': last}
    if bids is not None:
        result['b'] = bids
    if asks is not None:
        result['a'] = asks
    return {'channel': 'spot.obu', 'event': 'update', 'time_ms': 1797337211248, 'result': result}


async def test_obu_subscribes_at_its_depth():
    feed = obu_feed(50)
    feed.subscription = {'spot.order_book_update': ['BTC_USDT']}
    conn = AsyncMock()
    await feed.subscribe(conn)
    sent = json.loads(conn.write.await_args.args[0])
    assert sent['channel'] == 'spot.obu'
    assert sent['payload'] == ['ob.BTC_USDT.50']


async def test_obu_full_push_starts_the_book_with_no_snapshot():
    feed = obu_feed()
    await feed._handle(full(100, [['10.0', '1']], [['10.1', '2']]), None, 1.0)
    book = feed._l2_book['BTC-USDT']
    assert book.book[BID].to_dict() == {Decimal('10.0'): Decimal('1')}
    assert book.book[ASK].to_dict() == {Decimal('10.1'): Decimal('2')}
    assert book.sequence_number == 100
    assert not feed._syncing
    assert feed.book_callback.await_args.args[0] == L2_BOOK


async def test_obu_updates_chain_from_the_full_push():
    feed = obu_feed()
    await feed._handle(full(100, [['10.0', '1']], [['10.1', '2']]), None, 1.0)
    await feed._handle(update(101, 103, bids=[['9.9', '3'], ['10.0', '0']]), None, 1.1)
    await feed._handle(update(104, 104), None, 1.2)  # an update with neither side
    await feed._handle(update(105, 106, asks=[['10.2', '4']]), None, 1.3)
    book = feed._l2_book['BTC-USDT']
    assert book.book[BID].to_dict() == {Decimal('9.9'): Decimal('3')}
    assert book.book[ASK].to_dict() == {Decimal('10.1'): Decimal('2'), Decimal('10.2'): Decimal('4')}
    assert feed.last_update_id['BTC-USDT'] == 106


async def test_obu_gap_restarts_the_connection():
    feed = obu_feed()
    await feed._handle(full(100, [['10.0', '1']], [['10.1', '2']]), None, 1.0)
    with pytest.raises(MissingSequenceNumber):
        await feed._handle(update(102, 103, bids=[['9.9', '3']]), None, 1.1)


async def test_obu_update_before_its_full_push_is_dropped():
    feed = obu_feed()
    await feed._handle(update(98, 99, bids=[['9.9', '3']]), None, 1.0)
    assert 'BTC-USDT' not in feed._l2_book
    assert not feed._syncing
    await feed._handle(full(100, [['10.0', '1']], [['10.1', '2']]), None, 1.1)
    assert feed._l2_book['BTC-USDT'].book[BID].to_dict() == {Decimal('10.0'): Decimal('1')}
    assert not feed._syncing


@pytest.mark.parametrize('depth', [20, 100, 1000])
def test_obu_depth_is_50_or_400(depth):
    with pytest.raises(ValueError):
        Gate(obu_depth=depth)


def test_order_book_update_stays_the_default():
    feed = Gate()
    assert feed.obu_depth is None
    assert feed._book_subscription('BTC_USDT') == ['BTC_USDT', '100ms']
