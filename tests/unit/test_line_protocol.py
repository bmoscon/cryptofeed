'''
Copyright (C) 2017-2026 Bryant Moscon - bmoscon@gmail.com

Please see the LICENSE file for the terms and conditions
associated with this software.
'''
from decimal import Decimal
from enum import IntEnum

import pytest

from cryptofeed.backends._line_protocol import (
    INFLUXDB,
    QUESTDB,
    TimestampMicros,
    _escape_key,
    _escape_measurement,
    _escape_string_field,
    _render_field,
    _renderable,
    encode,
)


pytestmark = pytest.mark.unit


@pytest.mark.parametrize('dialect,backslash', [(QUESTDB, True), (INFLUXDB, False)])
def test_escape_key_and_measurement_edge_cases(dialect, backslash):
    samples = [
        '',
        'BTC-USD',
        'bid_0_price',
        'trades-COINBASE',
        'a,b=c d\\e',
        'line1\nline2\rline3',
        '\\\n\\\r\\,\\=\\ ',
        'emoji🚀,café=1',
    ]
    for s in samples:
        expected = s
        if backslash:
            expected = expected.replace('\\', '\\\\')
        expected = expected.replace('\n', ' ').replace('\r', ' ').replace(',', '\\,').replace('=', '\\=').replace(' ', '\\ ')
        assert _escape_key(s, backslash=backslash) == expected

        expected_meas = s
        if backslash:
            expected_meas = expected_meas.replace('\\', '\\\\')
        expected_meas = expected_meas.replace('\n', ' ').replace('\r', ' ').replace(',', '\\,').replace(' ', '\\ ')
        assert _escape_measurement(s, backslash=backslash) == expected_meas


def test_escape_string_field():
    assert _escape_string_field('plain_text') == 'plain_text'
    assert _escape_string_field('a"b\\c\nd\re') == 'a\\"b\\\\c d e'
    assert _escape_string_field('') == ''


def test_encode_questdb_and_influxdb_types():
    tags = {
        'symbol': 'BTC-USD',
        'side': 'buy',
        'none_tag': None,
        'empty_tag': '',
        'spaced tag': 'val,1=2',
        'numeric_tag': 42,
    }
    fields = {
        'price': 100000.5,
        'amount': Decimal('0.00000001'),
        'trade_id': 'tx"1\\2\n3',
        'count': 7,
        'is_buyer': True,
        'is_seller': False,
        'receipt_timestamp': TimestampMicros(1700000000123456),
        'none_field': None,
        'nan_field': float('nan'),
        'inf_field': float('inf'),
        'ninf_field': float('-inf'),
        'dnan_field': Decimal('NaN'),
        'dinf_field': Decimal('Infinity'),
    }

    assert encode('trades-COINBASE', tags, fields, 1700000000123456789, dialect=QUESTDB) == (
        'trades-COINBASE,symbol=BTC-USD,side=buy,spaced\\ tag=val\\,1\\=2,numeric_tag=42 '
        'price=100000.5,amount=0.00000001,trade_id="tx\\"1\\\\2 3",count=7i,'
        'is_buyer=true,is_seller=false,receipt_timestamp=1700000000123456t 1700000000123456789'
    )
    assert encode('trades-COINBASE', tags, fields, 1700000000123456789, dialect=INFLUXDB) == (
        'trades-COINBASE,symbol=BTC-USD,side=buy,spaced\\ tag=val\\,1\\=2,numeric_tag=42 '
        'price=100000.5,amount=0.00000001,trade_id="tx\\"1\\\\2 3",count=7,'
        'is_buyer=true,is_seller=false,receipt_timestamp=1700000000123456 1700000000123456789'
    )


def test_encode_influxdb_preserves_literal_backslash_in_keys():
    assert encode('meas\\x', {'k\\1': 'v\\2'}, {'f\\3': 1}, 99, dialect=INFLUXDB) == 'meas\\x,k\\1=v\\2 f\\3=1 99'
    assert encode('meas\\x', {'k\\1': 'v\\2'}, {'f\\3': 1}, 99, dialect=QUESTDB) == 'meas\\\\x,k\\\\1=v\\\\2 f\\\\3=1i 99'


def test_encode_empty_or_non_finite_fields_returns_empty_string():
    assert encode('m', {'k': 'v'}, {}, 1) == ''
    assert encode('m', {'k': 'v'}, {'a': None, 'b': float('nan'), 'c': float('inf'), 'd': Decimal('-Infinity')}, 1) == ''


def test_encode_no_tags_and_measurement_escaping():
    assert encode('m,1 2\\3\n4', {}, {'a': 1.0}, 10, dialect=QUESTDB) == 'm\\,1\\ 2\\\\3\\ 4 a=1.0 10'
    assert encode('m=1,2', {}, {'a': 1.0}, 10, dialect=QUESTDB) == 'm=1\\,2 a=1.0 10'
    assert encode('m=1,2', {}, {'a': 1}, 10, dialect=QUESTDB) == 'm=1\\,2 a=1i 10'
    assert encode('m=1,2', {}, {'a': 1.0}, 10, dialect=INFLUXDB) == 'm=1\\,2 a=1.0 10'
    assert _escape_measurement('m=1\\2', backslash=True) == 'm=1\\\\2'
    assert _escape_measurement('m=1\\2', backslash=False) == 'm=1\\2'


def test_encode_subclasses_and_errors():
    class CustomFloat(float):
        pass

    class CustomInt(int):
        pass

    class CustomStr(str):
        pass

    class CustomTs(TimestampMicros):
        pass

    class SideEnum(IntEnum):
        BUY = 1

    line = encode('m', {'k': 'v'}, {'f': CustomFloat(1.5), 'i': CustomInt(3), 's': CustomStr('a"b'), 'e': SideEnum.BUY, 'ts': CustomTs(999)}, 5)
    assert line == 'm,k=v f=1.5,i=3i,s="a\\"b",e=1i,ts=999t 5'
    assert encode('m', {'k': 'v'}, {'ts': CustomTs(999)}, 5, dialect=INFLUXDB) == 'm,k=v ts=999 5'

    assert _renderable(CustomFloat(1.0)) is True
    assert _renderable(CustomFloat(float('nan'))) is False
    assert _renderable(Decimal('1.25')) is True
    assert _renderable(Decimal('NaN')) is False
    assert _render_field(CustomInt(3), int_suffix=False) == '3'
    assert _render_field(TimestampMicros(123), int_suffix=False) == '123'
    assert _render_field(TimestampMicros(123), int_suffix=True) == '123t'

    with pytest.raises(TypeError):
        encode('m', {}, {'bad': object()}, 1)

    with pytest.raises(ValueError):
        encode('m', {}, {'a': 1}, 1, dialect='unknown')
