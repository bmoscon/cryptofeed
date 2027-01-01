'''
Copyright (C) 2017-2026 Bryant Moscon - bmoscon@gmail.com

Please see the LICENSE file for the terms and conditions
associated with this software.
'''
from decimal import Decimal

import pytest

from cryptofeed.types import Funding, OrderBook


pytestmark = pytest.mark.unit


@pytest.mark.parametrize('numeric_type', [None, Decimal, float])
def test_from_dict_restores_the_book_to_dict_produced(numeric_type):
    # the prices straddle a digit boundary, so price strings sorted as text would put 99 above 100 and 1000 below 101.
    # to_dict() writes string price keys unless numeric_type is float, whose keys stay floats
    book = OrderBook('COINBASE', 'BTC-USD',
                     bids={Decimal('99'): Decimal('1'), Decimal('100'): Decimal('2'), Decimal('9.5'): Decimal('3')},
                     asks={Decimal('101'): Decimal('4'), Decimal('200'): Decimal('5'), Decimal('1000'): Decimal('6')})

    restored = OrderBook.from_dict(book.to_dict(numeric_type=numeric_type))

    assert restored.book.bids.index(0) == (Decimal('100'), Decimal('2'))
    assert restored.book.asks.index(0) == (Decimal('101'), Decimal('4'))
    assert list(restored.book.bids.to_dict()) == [Decimal('100'), Decimal('99'), Decimal('9.5')]
    assert list(restored.book.asks.to_dict()) == [Decimal('101'), Decimal('200'), Decimal('1000')]
    assert restored.book.to_dict() == book.book.to_dict()


def test_from_dict_restores_an_l3_book():
    book = OrderBook('BITSTAMP', 'BTC-USD',
                     bids={Decimal('99'): {'a': Decimal('1')}, Decimal('100'): {'b': Decimal('2'), 'c': Decimal('3')}},
                     asks={Decimal('101'): {'d': Decimal('4')}, Decimal('1000'): {'e': Decimal('5')}})

    restored = OrderBook.from_dict(book.to_dict())

    assert restored.book.bids.index(0) == (Decimal('100'), {'b': Decimal('2'), 'c': Decimal('3')})
    assert restored.book.asks.index(0) == (Decimal('101'), {'d': Decimal('4')})
    assert restored.book.to_dict() == book.book.to_dict()


@pytest.mark.parametrize('numeric_type', [None, Decimal, float, str])
def test_funding_from_dict_restores_zero_numeric_fields(numeric_type):
    funding = Funding(
        'BINANCE_FUTURES',
        'BTC-USDT-PERP',
        Decimal('0'),
        Decimal('0'),
        1700003600.0,
        1700000000.0,
        predicted_rate=Decimal('0'),
    )

    restored = Funding.from_dict(funding.to_dict(numeric_type=numeric_type))

    assert isinstance(restored.mark_price, Decimal)
    assert isinstance(restored.rate, Decimal)
    assert isinstance(restored.predicted_rate, Decimal)
    assert restored.mark_price == Decimal('0')
    assert restored.rate == Decimal('0')
    assert restored.predicted_rate == Decimal('0')
    assert restored == funding


@pytest.mark.parametrize('zero_value', [0, 0.0, '0', Decimal('0')])
def test_funding_from_dict_converts_zero_representations(zero_value):
    data = {
        'exchange': 'OKX',
        'symbol': 'BTC-USDT-SWAP',
        'mark_price': zero_value,
        'rate': zero_value,
        'next_funding_time': None,
        'timestamp': 1700000000.0,
        'predicted_rate': zero_value,
    }

    restored = Funding.from_dict(data)

    assert isinstance(restored.mark_price, Decimal) and restored.mark_price == Decimal('0')
    assert isinstance(restored.rate, Decimal) and restored.rate == Decimal('0')
    assert isinstance(restored.predicted_rate, Decimal) and restored.predicted_rate == Decimal('0')


def test_funding_from_dict_handles_optional_and_empty_fields():
    data = {
        'exchange': 'OKX',
        'symbol': 'BTC-USDT-SWAP',
        'mark_price': '50000.5',
        'rate': '',
        'next_funding_time': None,
        'timestamp': 1700000000.0,
    }

    restored = Funding.from_dict(data)

    assert restored.mark_price == Decimal('50000.5')
    assert restored.rate is None
    assert restored.predicted_rate is None


def test_funding_from_dict_preserves_nonzero_and_none_values():
    funding = Funding(
        'BINANCE_FUTURES',
        'BTC-USDT-PERP',
        Decimal('50000.5'),
        Decimal('-0.0001'),
        1700003600.0,
        1700000000.0,
        predicted_rate=None,
    )

    for numeric_type in (None, Decimal, float, str):
        restored = Funding.from_dict(funding.to_dict(numeric_type=numeric_type))
        assert isinstance(restored.mark_price, Decimal) and restored.mark_price == Decimal('50000.5')
        assert isinstance(restored.rate, Decimal) and float(restored.rate) == -0.0001
        if numeric_type is not float:
            assert restored.rate == Decimal('-0.0001')
            assert restored == funding
        assert restored.predicted_rate is None
