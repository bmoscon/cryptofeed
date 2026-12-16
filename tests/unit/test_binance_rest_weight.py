'''
Copyright (C) 2017-2026 Bryant Moscon - bmoscon@gmail.com

Please see the LICENSE file for the terms and conditions
associated with this software.
'''
import asyncio
from types import SimpleNamespace

import pytest

from cryptofeed.exchanges import Binance, BinanceFutures
from cryptofeed.exchanges import binance as binance_module
from cryptofeed.exchanges.binance import REST_WEIGHTS, RestWeight


pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def clear_rest_weights():
    REST_WEIGHTS.clear()
    yield
    REST_WEIGHTS.clear()


@pytest.fixture
def frozen_minute(monkeypatch):
    # every acquire lands in one minute window
    monkeypatch.setattr(binance_module, 'time', SimpleNamespace(time=lambda: 120.0))


async def test_headroom_caps_the_minute(frozen_minute):
    weights = RestWeight(6000, headroom=0.1)
    for _ in range(12):
        await weights.acquire(50)
    assert weights.used == 600
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(weights.acquire(50), 0.05)


async def test_observed_address_weight_counts_toward_the_headroom(frozen_minute):
    weights = RestWeight(6000, headroom=0.1)
    weights.observe({'x-mbx-used-weight-1m': '560'})
    await weights.acquire(25)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(weights.acquire(25), 0.05)


def test_default_headroom_is_unchanged():
    assert Binance().rest_weight_headroom == RestWeight.HEADROOM
    assert RestWeight(6000).headroom == RestWeight.HEADROOM


def test_feeds_on_one_host_share_the_lowest_headroom():
    loose, tight = Binance(rest_weight_headroom=0.5), Binance(rest_weight_headroom=0.1)
    assert loose._rest_weight() is tight._rest_weight()
    assert loose._rest_weight().headroom == 0.1
    assert Binance(rest_weight_headroom=0.3)._rest_weight().headroom == 0.1


def test_hosts_keep_their_own_pacer():
    spot, futures = Binance(rest_weight_headroom=0.1), BinanceFutures(rest_weight_headroom=0.5)
    assert spot._rest_weight() is not futures._rest_weight()
    assert futures._rest_weight().headroom == 0.5
    assert futures._rest_weight().limit == BinanceFutures.REQUEST_WEIGHT_LIMIT


@pytest.mark.parametrize('headroom', [0, -0.1, 1.5])
def test_headroom_out_of_range_is_refused(headroom):
    with pytest.raises(ValueError):
        Binance(rest_weight_headroom=headroom)


def test_a_snapshot_heavier_than_the_headroom_is_refused():
    # a 5000 level snapshot weighs 250, more than 0.04 * 6000
    with pytest.raises(ValueError):
        Binance(max_depth=5000, rest_weight_headroom=0.04)
    assert Binance(max_depth=5000, rest_weight_headroom=0.05)._snapshot_weight() == 250
