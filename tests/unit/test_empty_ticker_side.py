from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from cryptofeed.defines import TICKER
from cryptofeed.exchanges.htx import HTX
from cryptofeed.exchanges.kraken import Kraken


pytestmark = pytest.mark.unit


def _feed(cls):
    feed = object.__new__(cls)
    feed.exchange_symbol_to_std_symbol = lambda symbol: symbol
    feed.callback = AsyncMock()
    return feed


def _kraken(symbol: str, bid: str, ask: str) -> dict:
    return {'symbol': symbol, 'bid': Decimal(bid), 'ask': Decimal(ask), 'timestamp': '2026-10-22T11:17:30.505911Z'}


async def test_kraken_skips_a_ticker_with_an_empty_side():
    feed = _feed(Kraken)

    await feed._ticker({'channel': 'ticker', 'type': 'snapshot', 'data': [
        _kraken('BDXN/USD', '0.0', '0.00027'),
        _kraken('MXNB/USD', '0.03', '0.0'),
        _kraken('BTC/USD', '64666.5', '64666.6'),
    ]}, 0)

    feed.callback.assert_awaited_once()
    channel, ticker, _ = feed.callback.await_args.args
    assert channel == TICKER
    assert (ticker.symbol, ticker.bid, ticker.ask) == ('BTC/USD', Decimal('64666.5'), Decimal('64666.6'))


@pytest.mark.parametrize('bid, ask, published', [
    ('0.0', '0.0269', 0),
    ('0.0269', '0.0', 0),
    ('0.0177', '0.0269', 1),
])
async def test_htx_skips_a_ticker_with_an_empty_side(bid, ask, published):
    feed = _feed(HTX)

    await feed._ticker({'ch': 'market.wmtxusdt.ticker', 'ts': 1798376838292, 'tick': {'bid': Decimal(bid), 'ask': Decimal(ask)}}, 0)

    assert feed.callback.await_count == published
