import pytest

from cryptofeed.exchanges.hyperliquid import Hyperliquid
from cryptofeed.symbols import str_to_symbol


pytestmark = pytest.mark.unit


def test_hyperliquid_lists_hip3_perps_under_their_dex_prefix():
    perps = {'universe': [{'name': 'BTC'}, {'name': 'MATIC', 'isDelisted': True}]}
    spot = {'tokens': [{'index': 0, 'name': 'USDC'}, {'index': 1, 'name': 'PURR'}],
            'universe': [{'name': 'PURR/USDC', 'tokens': [1, 0]}]}
    builder = [
        {'universe': [{'name': 'xyz:TSLA'}, {'name': 'xyz:OLD', 'isDelisted': True}]},
        {'universe': [{'name': 'flx:TSLA'}, {'name': 'hyna:BTC'}]},
    ]

    symbols, info = Hyperliquid._parse_symbol_data([perps, spot, builder])

    assert symbols == {
        'BTC-USD-PERP': 'BTC',
        'PURR-USDC': 'PURR/USDC',
        'xyz:TSLA-USD-PERP': 'xyz:TSLA',
        'flx:TSLA-USD-PERP': 'flx:TSLA',
        'hyna:BTC-USD-PERP': 'hyna:BTC',
    }
    assert info['instrument_type']['xyz:TSLA-USD-PERP'] == 'perpetual'
    assert str_to_symbol('xyz:TSLA-USD-PERP').base == 'xyz:TSLA'
