from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from cryptofeed.defines import BID, L2_BOOK
from cryptofeed.exchanges.okx import OKX


pytestmark = pytest.mark.unit


def _make_feed():
    feed = object.__new__(OKX)
    feed.id = OKX.id
    feed.max_depth = 0
    feed._l2_book = {}
    feed._crossed_run = {}
    feed.cross_check = False
    feed.seq_no = {}
    feed._unsent = {}
    feed._ping_due = {}
    feed.channel_excludes = OKX.channel_excludes
    feed.exchange_symbol_to_std_symbol = lambda symbol: {
        'BTC-USDT': 'BTC-USDT',
        'ETH-USDT': 'ETH-USDT',
    }[symbol]
    feed.exchange_channel_to_std = OKX.exchange_channel_to_std
    feed.build_subscription = lambda channel, ticker: {'channel': channel, 'instId': ticker}
    feed.book_callback = AsyncMock()
    return feed


def _conn(uuid: str, subscription: dict):
    return SimpleNamespace(
        uuid=uuid,
        subscription=subscription,
        write=AsyncMock(),
    )


async def test_subscribe_clears_l2_book_and_seq_no_on_reconnect():
    feed = _make_feed()
    public_conn = _conn('okx.public.1', {OKX.websocket_channels[L2_BOOK]: ['BTC-USDT', 'ETH-USDT']})

    await feed.subscribe(public_conn)
    snap = {
        'arg': {'channel': 'books', 'instId': 'BTC-USDT'},
        'action': 'snapshot',
        'data': [{'ts': '1700000000000', 'seqId': 100, 'bids': [['100', '5', '0', '1']], 'asks': [['101', '6', '0', '1']]}],
    }
    await feed._book(snap, 1.0)
    upd = {
        'arg': {'channel': 'books', 'instId': 'BTC-USDT'},
        'action': 'update',
        'data': [{'ts': '1700000001000', 'seqId': 101, 'prevSeqId': 100, 'bids': [['100', '4', '0', '1']], 'asks': []}],
    }
    await feed._book(upd, 2.0)

    assert 'BTC-USDT' in feed._l2_book
    assert feed.seq_no['BTC-USDT'] == 101

    # Reconnect the public WebSocket connection
    await feed.subscribe(public_conn)

    assert 'BTC-USDT' not in feed._l2_book
    assert 'BTC-USDT' not in feed.seq_no

    # Updates arriving before the post-reconnect snapshot must be ignored,
    # whether their seqId jumped or prevSeqId is -1.
    feed.book_callback.reset_mock()
    pre_snap_jumped = {
        'arg': {'channel': 'books', 'instId': 'BTC-USDT'},
        'action': 'update',
        'data': [{'ts': '1700000002000', 'seqId': 5001, 'prevSeqId': 5000, 'bids': [['200', '1', '0', '1']], 'asks': []}],
    }
    await feed._book(pre_snap_jumped, 3.0)

    pre_snap_neg = {
        'arg': {'channel': 'books', 'instId': 'BTC-USDT'},
        'action': 'update',
        'data': [{'ts': '1700000003000', 'seqId': 5002, 'prevSeqId': -1, 'bids': [['201', '1', '0', '1']], 'asks': []}],
    }
    await feed._book(pre_snap_neg, 4.0)

    assert 'BTC-USDT' not in feed._l2_book
    feed.book_callback.assert_not_awaited()

    # Once the new snapshot arrives, updates resume normally.
    fresh_snap = {
        'arg': {'channel': 'books', 'instId': 'BTC-USDT'},
        'action': 'snapshot',
        'data': [{'ts': '1700000004000', 'seqId': 5010, 'bids': [['300', '2', '0', '1']], 'asks': [['301', '3', '0', '1']]}],
    }
    await feed._book(fresh_snap, 5.0)
    post_snap_upd = {
        'arg': {'channel': 'books', 'instId': 'BTC-USDT'},
        'action': 'update',
        'data': [{'ts': '1700000005000', 'seqId': 5011, 'prevSeqId': 5010, 'bids': [['300', '5', '0', '1']], 'asks': []}],
    }
    await feed._book(post_snap_upd, 6.0)

    assert feed.seq_no['BTC-USDT'] == 5011
    assert dict(feed._l2_book['BTC-USDT'].book[BID]) == {Decimal('300'): Decimal('5')}


async def test_reconnecting_business_connection_preserves_public_l2_book():
    feed = _make_feed()
    public_conn = _conn('okx.public.1', {OKX.websocket_channels[L2_BOOK]: ['BTC-USDT']})
    business_conn = _conn('okx.business.2', {OKX.websocket_channels['trades']: ['BTC-USDT']})

    await feed.subscribe(public_conn)
    await feed.subscribe(business_conn)

    snap = {
        'arg': {'channel': 'books', 'instId': 'BTC-USDT'},
        'action': 'snapshot',
        'data': [{'ts': '1700000000000', 'seqId': 100, 'bids': [['100', '5', '0', '1']], 'asks': [['101', '6', '0', '1']]}],
    }
    await feed._book(snap, 1.0)

    # Reconnecting the business WS must not wipe the public WS's live L2 book or sequence state
    await feed.subscribe(business_conn)

    assert 'BTC-USDT' in feed._l2_book
    assert feed.seq_no['BTC-USDT'] == 100

    upd = {
        'arg': {'channel': 'books', 'instId': 'BTC-USDT'},
        'action': 'update',
        'data': [{'ts': '1700000001000', 'seqId': 101, 'prevSeqId': 100, 'bids': [['100', '7', '0', '1']], 'asks': []}],
    }
    await feed._book(upd, 2.0)

    assert feed.seq_no['BTC-USDT'] == 101
    assert dict(feed._l2_book['BTC-USDT'].book[BID]) == {Decimal('100'): Decimal('7')}
