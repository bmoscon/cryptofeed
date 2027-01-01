from decimal import Decimal

import pytest

from cryptofeed.defines import ASK, BID, INDEPENDENT_RESERVE, L3_BOOK
from cryptofeed.exchanges.independent_reserve import IndependentReserve
from cryptofeed.symbols import Symbols
from cryptofeed.types import OrderBook


pytestmark = pytest.mark.unit


def _make_feed() -> IndependentReserve:
    Symbols.set(
        INDEPENDENT_RESERVE,
        {'BTC-AUD': 'xbt-aud'},
        {'instrument_type': {'BTC-AUD': 'spot'}},
    )
    return IndependentReserve(symbols=['BTC-AUD'], channels=[L3_BOOK])


def _order_changed(guid: str, volume) -> dict:
    return {
        'Event': 'OrderChanged',
        'Data': {
            'OrderType': 'LimitBid',
            'OrderGuid': guid,
            'Volume': volume,
        },
    }


def test_order_changed_zero_volume_ignores_order_missing_from_book():
    feed = _make_feed()
    book = OrderBook(INDEPENDENT_RESERVE, 'BTC-AUD', bids={Decimal('49900'): {'other': Decimal('1')}})
    orders = {'missing-guid': (Decimal('50000'), BID)}

    delta = feed._apply(book, orders, 'aud', _order_changed('missing-guid', 0))

    assert delta is None
    assert 'missing-guid' not in orders
    assert book.book[BID].to_dict() == {Decimal('49900'): {'other': Decimal('1')}}


def test_order_changed_zero_volume_removes_present_order_and_empty_price_level():
    feed = _make_feed()
    price = Decimal('50000')
    book = OrderBook(INDEPENDENT_RESERVE, 'BTC-AUD', bids={price: {'guid-1': Decimal('1.5')}})
    orders = {'guid-1': (price, BID)}

    delta = feed._apply(book, orders, 'aud', _order_changed('guid-1', 0.0))

    assert delta == {BID: [('guid-1', price, Decimal(0))], ASK: []}
    assert 'guid-1' not in orders
    assert len(book.book[BID]) == 0


def test_order_changed_zero_volume_keeps_other_orders_at_same_price():
    feed = _make_feed()
    price = Decimal('50100')
    book = OrderBook(
        INDEPENDENT_RESERVE,
        'BTC-AUD',
        asks={price: {'guid-1': Decimal('1.5'), 'guid-2': Decimal('2.0')}},
    )
    orders = {'guid-1': (price, ASK), 'guid-2': (price, ASK)}

    delta = feed._apply(book, orders, 'aud', _order_changed('guid-1', '0'))

    assert delta == {BID: [], ASK: [('guid-1', price, Decimal(0))]}
    assert orders == {'guid-2': (price, ASK)}
    assert book.book[ASK].to_dict() == {price: {'guid-2': Decimal('2.0')}}


def test_order_changed_nonzero_updates_existing_order():
    feed = _make_feed()
    price = Decimal('50000')
    book = OrderBook(INDEPENDENT_RESERVE, 'BTC-AUD', bids={price: {'guid-1': Decimal('1.5')}})
    orders = {'guid-1': (price, BID)}

    delta = feed._apply(book, orders, 'aud', _order_changed('guid-1', '2.75'))

    assert delta == {BID: [('guid-1', price, Decimal('2.75'))], ASK: []}
    assert orders == {'guid-1': (price, BID)}
    assert book.book[BID].to_dict() == {price: {'guid-1': Decimal('2.75')}}


def test_unknown_event_raises_formatted_value_error():
    feed = _make_feed()
    book = OrderBook(INDEPENDENT_RESERVE, 'BTC-AUD')
    msg = {'Event': 'UnexpectedEvent', 'Data': {'OrderGuid': 'guid-1'}}

    with pytest.raises(ValueError) as exc_info:
        feed._apply(book, {}, 'aud', msg)

    assert len(exc_info.value.args) == 1
    assert exc_info.value.args[0] == f"{INDEPENDENT_RESERVE}: Invalid OrderBook event message of type {msg}"
