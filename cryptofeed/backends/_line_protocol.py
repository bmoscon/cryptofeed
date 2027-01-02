'''
Copyright (C) 2017-2026 Bryant Moscon - bmoscon@gmail.com

Please see the LICENSE file for the terms and conditions
associated with this software.
'''
import math
import re
from decimal import Decimal


QUESTDB = 'questdb'
INFLUXDB = 'influxdb'
_DIALECTS = (QUESTDB, INFLUXDB)

_CLEAN_KEY_BACKSLASH = re.compile(r'[\\,\n\r= ]').search
_CLEAN_KEY_NO_BACKSLASH = re.compile(r'[,\n\r= ]').search
_CLEAN_MEASUREMENT_BACKSLASH = re.compile(r'[\\,\n\r ]').search
_CLEAN_MEASUREMENT_NO_BACKSLASH = re.compile(r'[,\n\r ]').search
_CLEAN_STRING_FIELD = re.compile(r'[\\"\n\r]').search

_ISFINITE = math.isfinite
_DECIMAL = Decimal
_TIMESTAMP_MICROS = None  # bound below after TimestampMicros definition
_STR = str
_INT = int
_FLOAT = float
_BOOL = bool
_REPR = repr


class TimestampMicros(int):
    __slots__ = ()


_TIMESTAMP_MICROS = TimestampMicros


def _escape_key(value: str, *, backslash: bool = True) -> str:
    if value.isalnum():
        return value
    if backslash:
        if _CLEAN_KEY_BACKSLASH(value) is None:
            return value
        return value.replace('\\', '\\\\').replace('\n', ' ').replace('\r', ' ').replace(',', '\\,').replace('=', '\\=').replace(' ', '\\ ')
    if _CLEAN_KEY_NO_BACKSLASH(value) is None:
        return value
    return value.replace('\n', ' ').replace('\r', ' ').replace(',', '\\,').replace('=', '\\=').replace(' ', '\\ ')


def _escape_measurement(value: str, *, backslash: bool = True) -> str:
    if value.isalnum():
        return value
    if backslash:
        if _CLEAN_MEASUREMENT_BACKSLASH(value) is None:
            return value
        return value.replace('\\', '\\\\').replace('\n', ' ').replace('\r', ' ').replace(',', '\\,').replace(' ', '\\ ')
    if _CLEAN_MEASUREMENT_NO_BACKSLASH(value) is None:
        return value
    return value.replace('\n', ' ').replace('\r', ' ').replace(',', '\\,').replace(' ', '\\ ')


def _escape_string_field(value: str) -> str:
    if value.isalnum() or _CLEAN_STRING_FIELD(value) is None:
        return value
    return value.replace('\\', '\\\\').replace('"', '\\"').replace('\n', ' ').replace('\r', ' ')


def _renderable(value) -> bool:
    if value is None:
        return False
    t = type(value)
    if t is _FLOAT:
        return _ISFINITE(value)
    if t is _DECIMAL:
        return value.is_finite()
    if t is _STR or t is _INT or t is _BOOL or t is _TIMESTAMP_MICROS:
        return True
    if isinstance(value, _FLOAT):
        return _ISFINITE(value)
    if isinstance(value, _DECIMAL):
        return value.is_finite()
    return True


def _render_field(value, *, int_suffix: bool = True) -> str:
    t = type(value)
    if t is _FLOAT:
        return _REPR(value)
    if t is _STR:
        return f'"{_escape_string_field(value)}"'
    if t is _INT:
        return f'{value}i' if int_suffix else str(value)
    if t is _TIMESTAMP_MICROS:
        return f'{int(value)}t' if int_suffix else str(int(value))
    if t is _BOOL:
        return 'true' if value else 'false'
    if t is _DECIMAL:
        return format(value, 'f')
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, _TIMESTAMP_MICROS):
        return f'{int(value)}t' if int_suffix else str(int(value))
    if isinstance(value, _INT):
        return f'{value}i' if int_suffix else str(value)
    if isinstance(value, _FLOAT):
        return _REPR(value)
    if isinstance(value, _DECIMAL):
        return format(value, 'f')
    if isinstance(value, _STR):
        return f'"{_escape_string_field(value)}"'
    raise TypeError(f'cannot render {type(value).__name__} as a line-protocol field: {value!r}')


def encode(measurement: str, tags: dict, fields: dict, timestamp: int, *, dialect: str = QUESTDB) -> str:
    if dialect == QUESTDB:
        search = _CLEAN_KEY_BACKSLASH
        backslash = True
        int_suffix = True
    elif dialect == INFLUXDB:
        search = _CLEAN_KEY_NO_BACKSLASH
        backslash = False
        int_suffix = False
    else:
        raise ValueError(f'unknown line protocol dialect {dialect!r}, expected one of {_DIALECTS}')

    isfinite = _ISFINITE
    ts_micros = _TIMESTAMP_MICROS
    dec_type = _DECIMAL
    str_type = _STR
    int_type = _INT
    float_type = _FLOAT
    str_clean = _CLEAN_STRING_FIELD

    # Render fields first so empty or all-non-finite inputs return '' without touching measurement/tags.
    field_parts = []
    f_append = field_parts.append
    has_field = False
    for key, value in fields.items():
        t = type(value)
        if t is float_type:
            if not isfinite(value):
                continue
            rv = _REPR(value)
        elif t is str_type:
            rv = f'"{value}"' if (value.isalnum() or str_clean(value) is None) else f'"{_escape_string_field(value)}"'
        elif t is int_type:
            rv = f'{value}i' if int_suffix else str(value)
        elif t is ts_micros:
            iv = int(value)
            rv = f'{iv}t' if int_suffix else str(iv)
        elif t is dec_type:
            if not value.is_finite():
                continue
            rv = format(value, 'f')
        elif t is _BOOL:
            rv = 'true' if value else 'false'
        elif value is None:
            continue
        elif isinstance(value, float_type):
            if not isfinite(value):
                continue
            rv = _REPR(value)
        elif isinstance(value, dec_type):
            if not value.is_finite():
                continue
            rv = format(value, 'f')
        else:
            rv = _render_field(value, int_suffix=int_suffix)
        ek = key if (key.isalnum() or search(key) is None) else _escape_key(key, backslash=backslash)
        if has_field:
            f_append(f',{ek}={rv}')
        else:
            f_append(f'{ek}={rv}')
            has_field = True

    if not has_field:
        return ''

    m_search = _CLEAN_MEASUREMENT_BACKSLASH if backslash else _CLEAN_MEASUREMENT_NO_BACKSLASH
    m = measurement if (measurement.isalnum() or m_search(measurement) is None) else _escape_measurement(measurement, backslash=backslash)
    out = [m]
    append = out.append
    if tags:
        for key, value in tags.items():
            if value is None or not key:
                continue
            sval = value if type(value) is str_type else str(value)
            if not sval:
                continue
            ek = key if (key.isalnum() or search(key) is None) else _escape_key(key, backslash=backslash)
            ev = sval if (sval.isalnum() or search(sval) is None) else _escape_key(sval, backslash=backslash)
            append(f',{ek}={ev}')

    append(' ')
    out.extend(field_parts)
    append(' ')
    append(str(timestamp))
    return ''.join(out)
