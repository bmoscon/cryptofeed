'''
Copyright (C) 2017-2026 Bryant Moscon - bmoscon@gmail.com

Please see the LICENSE file for the terms and conditions
associated with this software.
'''
from decimal import Decimal

import pytest

from cryptofeed.defines import ASK, BID
from cryptofeed.types import OrderBook


pytestmark = pytest.mark.unit


def _sample_l2_book():
    book = OrderBook(
        'COINBASE',
        'BTC-USD',
        bids={Decimal('100.50'): Decimal('1.25'), Decimal('99.50'): Decimal('2.50'), Decimal('9.50'): Decimal('3.00')},
        asks={Decimal('101.00'): Decimal('4.00'), Decimal('102.00'): Decimal('5.00'), Decimal('1000.00'): Decimal('6.00')},
    )
    book.timestamp = 1700000000.5
    book.sequence_number = 7
    book.checksum = 123456
    return book


def _sample_l3_book():
    book = OrderBook(
        'BITSTAMP',
        'BTC-USD',
        bids={Decimal('99'): {'a': Decimal('1')}, Decimal('100'): {'b': Decimal('2'), 'c': Decimal('3')}},
        asks={Decimal('101'): {'d': Decimal('4')}, Decimal('1000'): {'e': Decimal('5')}},
    )
    book.timestamp = 1700000001.25
    return book


@pytest.mark.parametrize('factory', [_sample_l2_book, _sample_l3_book])
@pytest.mark.parametrize('numeric_type', [None, float, Decimal, str])
def test_to_dict_levels_and_key_order(factory, numeric_type):
    book = factory()
    result = book.to_dict(numeric_type=numeric_type)

    assert result['exchange'] == book.exchange
    assert result['symbol'] == book.symbol
    assert result['timestamp'] == book.timestamp
    assert result['delta'] is None

    if numeric_type is None:
        assert result['book'] == {
            BID: {str(price): size for price, size in book.book.bids.to_dict().items()},
            ASK: {str(price): size for price, size in book.book.asks.to_dict().items()},
        }
        assert list(result['book'][BID].keys()) == [str(p) for p in book.book.bids.keys()]
        assert list(result['book'][ASK].keys()) == [str(p) for p in book.book.asks.keys()]
    elif numeric_type is float:
        assert result['book'] == {
            BID: {float(price): {oid: float(sz) for oid, sz in size.items()} if isinstance(size, dict) else float(size)
                  for price, size in book.book.bids.to_dict().items()},
            ASK: {float(price): {oid: float(sz) for oid, sz in size.items()} if isinstance(size, dict) else float(size)
                  for price, size in book.book.asks.to_dict().items()},
        }
        assert list(result['book'][BID].keys()) == [float(p) for p in book.book.bids.keys()]
        assert list(result['book'][ASK].keys()) == [float(p) for p in book.book.asks.keys()]
    elif numeric_type is Decimal:
        assert result['book'] == {
            BID: {str(price): size for price, size in book.book.bids.to_dict().items()},
            ASK: {str(price): size for price, size in book.book.asks.to_dict().items()},
        }
    else:
        assert result['book'] == {
            BID: {str(price): {oid: str(sz) for oid, sz in size.items()} if isinstance(size, dict) else str(size)
                  for price, size in book.book.bids.to_dict().items()},
            ASK: {str(price): {oid: str(sz) for oid, sz in size.items()} if isinstance(size, dict) else str(size)
                  for price, size in book.book.asks.to_dict().items()},
        }


def test_to_dict_custom_numeric_type_and_none_to():
    book = _sample_l2_book()
    result = book.to_dict(numeric_type=lambda v: f'{float(v):.1f}', none_to='NULL')
    assert result['book'][BID]['100.5'] == '1.2'
    assert result['delta'] == 'NULL'

    book.delta = {BID: [(Decimal('100.50'), Decimal('2.5'))], ASK: [(Decimal('101.00'), Decimal('0'))]}
    delta_out = book.to_dict(delta=True, numeric_type=float)
    assert delta_out['delta'] == {BID: [(100.5, 2.5)], ASK: [(101.0, 0.0)]}

    snap_with_delta = book.to_dict(numeric_type=float)
    assert snap_with_delta['delta'] == {BID: [(100.5, 2.5)], ASK: [(101.0, 0.0)]}

    book.timestamp = None
    assert book.to_dict(delta=True, none_to='')['timestamp'] is None
    assert book.to_dict(delta=True, none_to='NULL')['timestamp'] == 'NULL'


def test_empty_orderbook_to_dict():
    book = OrderBook('COINBASE', 'BTC-USD')
    assert book.to_dict()['book'] == {BID: {}, ASK: {}}
    assert book.to_dict(numeric_type=float)['book'] == {BID: {}, ASK: {}}
    assert book.to_dict(numeric_type=Decimal)['book'] == {BID: {}, ASK: {}}
    assert book.to_dict(numeric_type=str)['book'] == {BID: {}, ASK: {}}


def test_orderbook_equality_fast_paths_and_edge_cases():
    a = _sample_l2_book()
    b = _sample_l2_book()
    assert a == b
    assert (a == None) is False  # noqa: E711
    assert (a == {}) is False

    # Same timestamp/length/top-of-book, but deepest level differs
    last_bid_price = b.book.bids.keys()[-1]
    del b.book.bids[last_bid_price]
    b.book.bids[Decimal('1.00')] = Decimal('1.0')
    assert a != b

    # Deepest level price matches, but size differs
    c = _sample_l2_book()
    last_bid_price = c.book.bids.keys()[-1]
    del c.book.bids[last_bid_price]
    c.book.bids[last_bid_price] = Decimal('999.0')
    assert a != c

    # Empty books equal and unequal to non-empty
    e1 = OrderBook('COINBASE', 'BTC-USD')
    e2 = OrderBook('COINBASE', 'BTC-USD')
    assert e1 == e2
    assert e1 != a

    # L3 equality
    l3_a = _sample_l3_book()
    l3_b = _sample_l3_book()
    assert l3_a == l3_b
    l3_b.book.bids[Decimal('99')] = {'a': Decimal('99')}
    assert l3_a != l3_b
