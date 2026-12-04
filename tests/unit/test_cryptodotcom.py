import pytest

from cryptofeed.exchanges.cryptodotcom import CryptoDotCom


pytestmark = pytest.mark.unit


def test_monthly_candle_ends_at_the_end_of_the_month():
    feed = object.__new__(CryptoDotCom)
    # the August 2026 bar opens 2026-08-01 00:00 UTC, the September bar 31 days later
    entry = {'o': '1', 'h': '1', 'l': '1', 'c': '1', 'v': '0', 't': 1785542400000, 'ut': 1788220800000}

    candle = feed._build_candle('BTC-USD', '1M', entry, True)

    assert candle.stop == 1788220800 - 1
