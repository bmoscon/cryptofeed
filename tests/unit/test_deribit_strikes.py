from decimal import Decimal

import pytest

from cryptofeed.exchanges.deribit import Deribit


pytestmark = pytest.mark.unit


def option(name, base, quote, strike, option_type='call'):
    return {'kind': 'option', 'instrument_name': name, 'base_currency': base, 'quote_currency': quote,
            'settlement_period': 'day', 'option_type': option_type, 'strike': strike,
            'expiration_timestamp': 1796025600000, 'tick_size': Decimal('0.0005')}


def test_fractional_strikes_keep_their_own_symbols():
    data = [{'result': [
        option('XRP_USDC-30NOV26-0d85-C', 'XRP', 'USDC', Decimal('0.85')),
        option('XRP_USDC-30NOV26-0d98-C', 'XRP', 'USDC', Decimal('0.98')),
        option('XRP_USDC-30NOV26-1-C', 'XRP', 'USDC', Decimal('1.0')),
        option('XRP_USDC-30NOV26-1d05-C', 'XRP', 'USDC', Decimal('1.05')),
        option('BTC-30NOV26-74000-P', 'BTC', 'USD', Decimal('74000.0'), 'put'),
    ]}]

    symbols, _ = Deribit._parse_symbol_data(data)
    options = {std: venue for std, venue in symbols.items() if '-' in std}

    assert options == {
        'XRP-USDC-0.85-26X30-call': 'XRP_USDC-30NOV26-0d85-C',
        'XRP-USDC-0.98-26X30-call': 'XRP_USDC-30NOV26-0d98-C',
        'XRP-USDC-1-26X30-call': 'XRP_USDC-30NOV26-1-C',
        'XRP-USDC-1.05-26X30-call': 'XRP_USDC-30NOV26-1d05-C',
        'BTC-USD-74000-26X30-put': 'BTC-30NOV26-74000-P',
    }
