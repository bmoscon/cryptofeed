from decimal import Decimal

import pytest

from cryptofeed.exchanges.gemini import Gemini


pytestmark = pytest.mark.unit


def test_tick_size_is_the_price_increment():
    # /v1/symbols/details responses. tick_size is the quantity step and quote_increment is the price step
    data = [
        {"symbol": "BTCUSD", "quote_currency": "USD", "tick_size": Decimal("1E-8"), "quote_increment": Decimal("0.01"),
         "min_order_size": "0.00001", "status": "open", "wrap_enabled": False, "product_type": "spot",
         "contract_type": "vanilla", "contract_price_currency": "USD", "base_currency": "BTC"},
        {"symbol": "BTCGUSDPERP", "quote_currency": "GUSD", "tick_size": Decimal("0.0001"), "quote_increment": Decimal("0.5"),
         "min_order_size": "0.0001", "status": "open", "wrap_enabled": False, "product_type": "swap",
         "contract_type": "linear", "contract_price_currency": "GUSD", "base_currency": "BTC"},
    ]

    symbols, info = Gemini._parse_symbol_data(data)

    assert symbols == {'BTC-USD': 'BTCUSD', 'BTC-GUSD-PERP': 'BTCGUSDPERP'}
    assert info['tick_size'] == {'BTC-USD': Decimal('0.01'), 'BTC-GUSD-PERP': Decimal('0.5')}
