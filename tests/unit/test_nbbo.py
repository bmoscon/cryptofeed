from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from cryptofeed.nbbo import NBBO
from cryptofeed.types import OrderBook


pytestmark = pytest.mark.unit


def book(symbol, bid=100):
    return OrderBook('exchange', symbol, bids={Decimal(bid): Decimal(1)}, asks={Decimal(bid + 1): Decimal(2)})


@pytest.mark.asyncio
async def test_nbbo_identical_quotes_for_different_symbols():
    callback = AsyncMock()
    nbbo = NBBO(callback, ['BTC-USD', 'ETH-USD'])
    await nbbo(book('BTC-USD'), 0)
    await nbbo(book('ETH-USD'), 1)
    assert [call.args[0] for call in callback.await_args_list] == ['BTC-USD', 'ETH-USD']


@pytest.mark.asyncio
async def test_nbbo_deduplicates_each_symbol_when_updates_interleave():
    callback = AsyncMock()
    nbbo = NBBO(callback, ['BTC-USD', 'ETH-USD'])
    await nbbo(book('BTC-USD'), 0)
    await nbbo(book('ETH-USD', 50), 1)
    await nbbo(book('BTC-USD'), 2)
    await nbbo(book('ETH-USD', 50), 3)
    assert callback.await_count == 2
    await nbbo(book('BTC-USD', 101), 4)
    assert callback.await_count == 3
    assert callback.await_args.args[:2] == ('BTC-USD', Decimal(101))


@pytest.mark.asyncio
async def test_nbbo_withdraws_empty_venue_quotes():
    callback = AsyncMock()
    nbbo = NBBO(callback, ['BTC-USD'])
    await nbbo(OrderBook('first', 'BTC-USD', bids={Decimal(100): Decimal(1)}, asks={Decimal(101): Decimal(1)}), 0)
    await nbbo(OrderBook('second', 'BTC-USD', bids={Decimal(99): Decimal(2)}, asks={Decimal(102): Decimal(2)}), 1)
    await nbbo(OrderBook('first', 'BTC-USD', bids={}, asks={}), 2)
    assert callback.await_args.args == ('BTC-USD', Decimal(99), Decimal(2), Decimal(102), Decimal(2), 'second', 'second')


@pytest.mark.asyncio
async def test_nbbo_withdraws_only_the_empty_side():
    callback = AsyncMock()
    nbbo = NBBO(callback, ['BTC-USD'])
    await nbbo(OrderBook('first', 'BTC-USD', bids={Decimal(100): Decimal(1)}, asks={Decimal(101): Decimal(1)}), 0)
    await nbbo(OrderBook('second', 'BTC-USD', bids={Decimal(99): Decimal(2)}, asks={Decimal(102): Decimal(2)}), 1)
    await nbbo(OrderBook('first', 'BTC-USD', bids={}, asks={Decimal(101): Decimal(1)}), 2)
    assert callback.await_args.args == ('BTC-USD', Decimal(99), Decimal(2), Decimal(101), Decimal(1), 'second', 'first')


@pytest.mark.asyncio
@pytest.mark.parametrize('withdrawn_side', ['bids', 'asks'])
async def test_nbbo_publishes_restored_quotes_after_losing_a_side(withdrawn_side):
    callback = AsyncMock()
    nbbo = NBBO(callback, ['BTC-USD', 'ETH-USD'])
    await nbbo(book('BTC-USD'), 0)
    await nbbo(book('ETH-USD', 50), 1)

    # A two-sided NBBO no longer exists, so there is nothing to publish.
    sides = {'bids': {Decimal(100): Decimal(1)}, 'asks': {Decimal(101): Decimal(2)}}
    sides[withdrawn_side] = {}
    await nbbo(OrderBook('exchange', 'BTC-USD', **sides), 2)
    assert callback.await_count == 2

    # Losing one symbol's NBBO does not invalidate another symbol's cache.
    await nbbo(book('ETH-USD', 50), 3)
    assert callback.await_count == 2

    # Restoring the exact same price, size and venue is a new valid NBBO.
    await nbbo(book('BTC-USD'), 4)
    assert callback.await_count == 3
    assert callback.await_args.args == ('BTC-USD', Decimal(100), Decimal(1), Decimal(101), Decimal(2), 'exchange', 'exchange')

    # Unchanged quotes are still deduplicated once the NBBO is available again.
    await nbbo(book('BTC-USD'), 5)
    assert callback.await_count == 3


@pytest.mark.asyncio
async def test_nbbo_updates_size_change_on_best_venue():
    callback = AsyncMock()
    nbbo = NBBO(callback, ['BTC-USD'])
    await nbbo(OrderBook('ex1', 'BTC-USD', bids={Decimal(100): Decimal(1)}, asks={Decimal(101): Decimal(2)}), 0)
    await nbbo(OrderBook('ex2', 'BTC-USD', bids={Decimal(99): Decimal(5)}, asks={Decimal(102): Decimal(4)}), 1)
    assert callback.await_count == 1
    await nbbo(OrderBook('ex1', 'BTC-USD', bids={Decimal(100): Decimal(3)}, asks={Decimal(101): Decimal(2)}), 2)
    assert callback.await_count == 2
    assert callback.await_args.args == ('BTC-USD', Decimal(100), Decimal(3), Decimal(101), Decimal(2), 'ex1', 'ex1')


@pytest.mark.asyncio
async def test_nbbo_best_price_drop_and_tie_breaking():
    callback = AsyncMock()
    nbbo = NBBO(callback, ['BTC-USD'])
    # ex1 arrives first, ex2 second (ex2 is worse, so only 1 emission so far)
    await nbbo(OrderBook('ex1', 'BTC-USD', bids={Decimal(100): Decimal(1)}, asks={Decimal(102): Decimal(1)}), 0)
    await nbbo(OrderBook('ex2', 'BTC-USD', bids={Decimal(99): Decimal(1)}, asks={Decimal(103): Decimal(1)}), 1)
    assert callback.await_count == 1
    # ex2 jumps above ex1 on bid
    await nbbo(OrderBook('ex2', 'BTC-USD', bids={Decimal(101): Decimal(2)}, asks={Decimal(103): Decimal(1)}), 2)
    assert callback.await_args.args == ('BTC-USD', Decimal(101), Decimal(2), Decimal(102), Decimal(1), 'ex2', 'ex1')
    # ex1 ties ex2 at 101 -> ex1 was inserted first, so ex1 wins the tie
    await nbbo(OrderBook('ex1', 'BTC-USD', bids={Decimal(101): Decimal(4)}, asks={Decimal(102): Decimal(1)}), 3)
    assert callback.await_args.args == ('BTC-USD', Decimal(101), Decimal(4), Decimal(102), Decimal(1), 'ex1', 'ex1')
    # ex2 drops its bid below ex1 -> ex1 remains best bid without emitting a duplicate
    await nbbo(OrderBook('ex2', 'BTC-USD', bids={Decimal(98): Decimal(2)}, asks={Decimal(103): Decimal(1)}), 4)
    assert callback.await_count == 3
    # ex1 drops its bid below ex2 -> ex2 becomes best bid
    await nbbo(OrderBook('ex1', 'BTC-USD', bids={Decimal(97): Decimal(4)}, asks={Decimal(102): Decimal(1)}), 5)
    assert callback.await_count == 4
    assert callback.await_args.args == ('BTC-USD', Decimal(98), Decimal(2), Decimal(102), Decimal(1), 'ex2', 'ex1')


@pytest.mark.asyncio
async def test_nbbo_tie_when_earlier_venue_catches_up_after_reinsert():
    callback = AsyncMock()
    nbbo = NBBO(callback, ['BTC-USD'])
    await nbbo(OrderBook('ex1', 'BTC-USD', bids={Decimal(100): Decimal(1)}, asks={Decimal(102): Decimal(1)}), 0)
    await nbbo(OrderBook('ex2', 'BTC-USD', bids={Decimal(100): Decimal(1)}, asks={Decimal(103): Decimal(1)}), 1)
    # Withdraw ex1 bids only (ex1 still holds best ask 102) -> dict bid insertion order is now [ex2]
    await nbbo(OrderBook('ex1', 'BTC-USD', bids={}, asks={Decimal(102): Decimal(1)}), 2)
    assert callback.await_args.args == ('BTC-USD', Decimal(100), Decimal(1), Decimal(102), Decimal(1), 'ex2', 'ex1')
    # ex2 takes lead on bid
    await nbbo(OrderBook('ex2', 'BTC-USD', bids={Decimal(101): Decimal(1)}, asks={Decimal(103): Decimal(1)}), 3)
    assert callback.await_args.args == ('BTC-USD', Decimal(101), Decimal(1), Decimal(102), Decimal(1), 'ex2', 'ex1')
    # ex1 re-enters tied at 101 -> ex2 is earlier in bid insertion order now, so ex2 keeps tie (size stays 1)
    await nbbo(OrderBook('ex1', 'BTC-USD', bids={Decimal(101): Decimal(9)}, asks={Decimal(102): Decimal(1)}), 4)
    assert callback.await_args.args == ('BTC-USD', Decimal(101), Decimal(1), Decimal(102), Decimal(1), 'ex2', 'ex1')

