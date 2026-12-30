import pytest

from cryptofeed.exchanges.kucoin import KuCoin
from cryptofeed.exchanges.kucoin_futures import KuCoinFutures


pytestmark = pytest.mark.unit


def test_kucoin_futures_refuses_6h_candles():
    # KuCoin acks a 6hour futures subscription and then never sends a candle
    with pytest.raises(ValueError, match='Candle interval must be one of'):
        KuCoinFutures(candle_interval='6h')


def test_only_6h_differs_between_spot_and_futures():
    assert KuCoin(candle_interval='6h').candle_interval == '6h'
    assert KuCoin.valid_candle_intervals - KuCoinFutures.valid_candle_intervals == {'6h'}
    assert KuCoinFutures.valid_candle_intervals < KuCoin.valid_candle_intervals
