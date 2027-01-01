from decimal import Decimal
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from cryptofeed.defines import BUY, TRADES
from cryptofeed.exchanges.bitfinex import Bitfinex
from cryptofeed.symbols import Symbols


pytestmark = pytest.mark.unit


def _make_feed() -> tuple[Bitfinex, list]:
    Symbols.set(
        Bitfinex.id,
        {
            'BTC-USD': 'tBTCUSD',
            'ETH-USD': 'tETHUSD',
            'SOL-USD': 'tSOLUSD',
        },
        {
            'instrument_type': {
                'BTC-USD': 'spot',
                'ETH-USD': 'spot',
                'SOL-USD': 'spot',
            }
        },
    )
    received = []

    async def on_trade(trade, receipt_timestamp):
        received.append((trade, receipt_timestamp))

    feed = Bitfinex(
        symbols=['BTC-USD', 'ETH-USD', 'SOL-USD'],
        channels=[TRADES],
        callbacks={TRADES: on_trade},
    )
    return feed, received


def _conn(uuid: str, subscription: dict | None = None):
    return SimpleNamespace(
        uuid=uuid,
        subscription={} if subscription is None else subscription,
        write=AsyncMock(),
    )


def _subscribed(chan_id: int, symbol: str) -> str:
    return json.dumps({
        'event': 'subscribed',
        'channel': 'trades',
        'chanId': chan_id,
        'symbol': symbol,
    })


def _trade_snapshot(chan_id: int, seq_no: int, order_id: int, amount: float, price: float) -> str:
    return json.dumps([chan_id, [[order_id, 1700000000000, amount, price]], seq_no])


def _trade_update(chan_id: int, seq_no: int, order_id: int, amount: float, price: float) -> str:
    return json.dumps([chan_id, 'te', [order_id, 1700000001000, amount, price], seq_no])


@pytest.mark.asyncio
async def test_channel_handlers_are_isolated_per_connection():
    feed, received = _make_feed()
    conn_a = _conn('BITFINEX.ws.1')
    conn_b = _conn('BITFINEX.ws.2')

    await feed.message_handler(_subscribed(42, 'tBTCUSD'), conn_a, 1700000000.1)
    await feed.message_handler(_subscribed(42, 'tETHUSD'), conn_b, 1700000000.2)

    # Initial snapshots establish each connection's trade watermark; live 'te' updates follow.
    await feed.message_handler(_trade_snapshot(42, 1, 100, 0.1, 49999.0), conn_a, 1700000000.5)
    await feed.message_handler(_trade_snapshot(42, 1, 200, 0.2, 2999.0), conn_b, 1700000000.6)
    await feed.message_handler(_trade_update(42, 2, 101, 0.5, 50000.0), conn_a, 1700000001.0)
    await feed.message_handler(_trade_update(42, 2, 202, 2.0, 3000.0), conn_b, 1700000001.1)

    assert [(t.symbol, t.price, t.amount, t.side) for t, _ in received] == [
        ('BTC-USD', Decimal('50000.0'), Decimal('0.5'), BUY),
        ('ETH-USD', Decimal('3000.0'), Decimal('2.0'), BUY),
    ]


@pytest.mark.asyncio
async def test_reconnect_clears_only_closed_connections_channel_handlers():
    feed, received = _make_feed()
    conn_a = _conn('BITFINEX.ws.1', subscription={})
    conn_b = _conn('BITFINEX.ws.2', subscription={})

    await feed.message_handler(_subscribed(7, 'tBTCUSD'), conn_a, 1700000000.1)
    await feed.message_handler(_subscribed(7, 'tETHUSD'), conn_b, 1700000000.2)
    await feed.message_handler(_trade_snapshot(7, 1, 100, 0.1, 49999.0), conn_a, 1700000000.3)
    await feed.message_handler(_trade_snapshot(7, 1, 200, 0.2, 2999.0), conn_b, 1700000000.4)

    # Reconnecting conn_a must drop its old chanId mappings without disturbing conn_b.
    await feed.subscribe(conn_a)

    await feed.message_handler(_trade_update(7, 1, 101, 0.5, 50000.0), conn_a, 1700000001.0)
    await feed.message_handler(_trade_update(7, 2, 202, 2.0, 3000.0), conn_b, 1700000001.1)

    assert [(t.symbol, t.price, t.amount) for t, _ in received] == [
        ('ETH-USD', Decimal('3000.0'), Decimal('2.0')),
    ]

    # Once conn_a re-subscribes on the reused chanId, new messages dispatch to the new symbol.
    await feed.message_handler(_subscribed(7, 'tSOLUSD'), conn_a, 1700000002.0)
    await feed.message_handler(_trade_snapshot(7, 2, 300, 1.0, 149.0), conn_a, 1700000002.2)
    await feed.message_handler(_trade_update(7, 3, 303, 10.0, 150.0), conn_a, 1700000002.5)

    assert [(t.symbol, t.price, t.amount) for t, _ in received] == [
        ('ETH-USD', Decimal('3000.0'), Decimal('2.0')),
        ('SOL-USD', Decimal('150.0'), Decimal('10.0')),
    ]
