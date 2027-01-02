# cython: language_level=3, freethreading_compatible=True
'''
Copyright (C) 2017-2026 Bryant Moscon - bmoscon@gmail.com

Please see the LICENSE file for the terms and conditions
associated with this software.
'''
cimport cython
from decimal import Decimal

from cpython.dict cimport PyDict_Check, PyDict_New, PyDict_SetItem
from cpython.number cimport PyNumber_Float
from cpython.object cimport PyObject_Str
from cpython.ref cimport PyTypeObject
from cpython.tuple cimport PyTuple_GET_ITEM, PyTuple_GET_SIZE, PyTuple_CheckExact

from cryptofeed.defines import BID, ASK
from order_book import OrderBook as _OrderBook


cdef extern from "Python.h":
    bint PyUnicode_CheckExact(object o)
    PyTypeObject* Py_TYPE(object o)


cdef extern from *:
    """
    static CYTHON_INLINE PyObject* _fast_nb_float(PyObject *o) {
        if (PyFloat_CheckExact(o)) {
            Py_INCREF(o);
            return o;
        }
        PyNumberMethods *nm = Py_TYPE(o)->tp_as_number;
        if (nm != NULL && nm->nb_float != NULL) {
            PyObject *res = nm->nb_float(o);
            if (res != Py_NotImplemented) {
                return res;
            }
            Py_DECREF(res);
        }
        return PyNumber_Float(o);
    }
    """
    object _fast_nb_float(object o)


_DECIMAL_TYPE = Decimal
_STR_TYPE = str
_FLOAT_TYPE = float


cdef extern from *:
    """
    #ifdef CYTHON_WITHOUT_ASSERTIONS
    #define _COMPILED_WITH_ASSERTIONS 0
    #else
    #define _COMPILED_WITH_ASSERTIONS 1
    #endif
    """
    cdef bint _COMPILED_WITH_ASSERTIONS
COMPILED_WITH_ASSERTIONS = _COMPILED_WITH_ASSERTIONS


cdef dict convert_none_values(d: dict, s: str):
    for key, value in d.items():
        if value is None:
            d[key] = s
    return d


@cython.freelist(128)
cdef class Trade:
    cdef readonly str exchange
    cdef readonly str symbol
    cdef readonly object price
    cdef readonly object amount
    cdef readonly str side
    cdef readonly str id
    cdef readonly str type
    cdef readonly double timestamp
    cdef readonly object raw  # can be dict or list

    def __init__(self, exchange, symbol, side, amount, price, timestamp, id=None, type=None, raw=None):
        assert isinstance(price, Decimal)
        assert isinstance(amount, Decimal)

        self.exchange = exchange
        self.symbol = symbol
        self.side = side
        self.amount = amount
        self.price = price
        self.timestamp = timestamp
        self.id = id
        self.type = type
        self.raw = raw

    @staticmethod
    def from_dict(data: dict) -> Trade:
        return Trade(
            data['exchange'],
            data['symbol'],
            data['side'],
            Decimal(data['amount']),
            Decimal(data['price']),
            data['timestamp'],
            id=data['id'],
            type=data['type']
        )

    cpdef dict to_dict(self, numeric_type=None, none_to=False):
        if numeric_type is None:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'side': self.side, 'amount': self.amount, 'price': self.price, 'id': self.id, 'type': self.type, 'timestamp': self.timestamp}
        else:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'side': self.side, 'amount': numeric_type(self.amount), 'price': numeric_type(self.price), 'id': self.id, 'type': self.type, 'timestamp': self.timestamp}
        return data if not none_to else convert_none_values(data, none_to)

    def __repr__(self):
        return f"exchange: {self.exchange} symbol: {self.symbol} side: {self.side} amount: {self.amount} price: {self.price} id: {self.id} type: {self.type} timestamp: {self.timestamp}"

    def __eq__(self, cmp):
        return self.exchange == cmp.exchange and self.symbol == cmp.symbol and self.price == cmp.price and self.amount == cmp.amount and self.side == cmp.side and self.id == cmp.id and self.timestamp == cmp.timestamp

    def __hash__(self):
        return hash(self.__repr__())


cdef class Ticker:
    cdef readonly str exchange
    cdef readonly str symbol
    cdef readonly object bid
    cdef readonly object ask
    cdef readonly object timestamp
    cdef readonly object raw

    def __init__(self, exchange, symbol, bid, ask, timestamp, raw=None):
        assert isinstance(bid, Decimal)
        assert isinstance(ask, Decimal)
        assert timestamp is None or isinstance(timestamp, float)

        self.exchange = exchange
        self.symbol = symbol
        self.bid = bid
        self.ask = ask
        self.timestamp = timestamp
        self.raw = raw

    @staticmethod
    def from_dict(data: dict) -> Ticker:
        return Ticker(
            data['exchange'],
            data['symbol'],
            Decimal(data['bid']),
            Decimal(data['ask']),
            data['timestamp']
        )

    cpdef dict to_dict(self, numeric_type=None, none_to=False):
        if numeric_type is None:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'bid': self.bid, 'ask': self.ask, 'timestamp': self.timestamp}
        else:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'bid': numeric_type(self.bid), 'ask': numeric_type(self.ask), 'timestamp': self.timestamp}
        return data if not none_to else convert_none_values(data, none_to)

    def __repr__(self):
        return f"exchange: {self.exchange} symbol: {self.symbol} bid: {self.bid} ask: {self.ask} timestamp: {self.timestamp}"

    def __eq__(self, cmp):
        return self.exchange == cmp.exchange and self.symbol == cmp.symbol and self.bid == cmp.bid and self.ask == cmp.ask and self.timestamp == cmp.timestamp

    def __hash__(self):
        return hash(self.__repr__())


cdef class Liquidation:
    cdef readonly str exchange
    cdef readonly str symbol
    cdef readonly str side
    cdef readonly object quantity
    cdef readonly object price
    cdef readonly str id
    cdef readonly str status
    cdef readonly object timestamp
    cdef readonly dict raw

    def __init__(self, exchange, symbol, side, quantity, price, id, status, timestamp, raw=None):
        assert isinstance(quantity, Decimal)
        assert isinstance(price, Decimal)
        assert timestamp is None or isinstance(timestamp, float)

        self.exchange = exchange
        self.symbol = symbol
        self.side = side
        self.quantity = quantity
        self.price = price
        self.id = id
        self.status = status
        self.timestamp = timestamp
        self.raw = raw

    @staticmethod
    def from_dict(data: dict) -> Liquidation:
        return Liquidation(
            data['exchange'],
            data['symbol'],
            data['side'],
            Decimal(data['quantity']),
            Decimal(data['price']),
            data['id'],
            data['status'],
            data['timestamp'],
        )

    cpdef dict to_dict(self, numeric_type=None, none_to=False):
        if numeric_type is None:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'side': self.side, 'quantity': self.quantity, 'price': self.price, 'id': self.id, 'status': self.status, 'timestamp': self.timestamp}
        else:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'side': self.side, 'quantity': numeric_type(self.quantity), 'price': numeric_type(self.price), 'id': self.id, 'status': self.status, 'timestamp': self.timestamp}
        return data if not none_to else convert_none_values(data, none_to)

    def __repr__(self):
        return f"exchange: {self.exchange} symbol: {self.symbol} side: {self.side} quantity: {self.quantity} price: {self.price} id: {self.id} status: {self.status} timestamp: {self.timestamp}"

    def __eq__(self, cmp):
        return self.exchange == cmp.exchange and self.symbol == cmp.symbol and self.side == cmp.side and self.quantity == cmp.quantity and self.price == cmp.price and self.id == cmp.id and self.status == cmp.status and self.timestamp == cmp.timestamp

    def __hash__(self):
        return hash(self.__repr__())


cdef class Funding:
    cdef readonly str exchange
    cdef readonly str symbol
    cdef readonly object mark_price
    cdef readonly object rate
    cdef readonly object next_funding_time  # can be missing/None
    cdef readonly object predicted_rate
    cdef readonly double timestamp
    cdef readonly object raw

    def __init__(self, exchange, symbol, mark_price, rate, next_funding_time, timestamp, predicted_rate=None, raw=None):
        assert mark_price is None or isinstance(mark_price, Decimal)
        assert rate is None or isinstance(rate, Decimal)
        assert next_funding_time is None or isinstance(next_funding_time, float)
        assert predicted_rate is None or isinstance(predicted_rate, Decimal)

        self.exchange = exchange
        self.symbol = symbol
        self.mark_price = mark_price
        self.rate = rate
        self.predicted_rate = predicted_rate
        self.next_funding_time = next_funding_time
        self.timestamp = timestamp
        self.raw = raw

    @staticmethod
    def from_dict(data: dict) -> Funding:
        return Funding(
            data['exchange'],
            data['symbol'],
            Decimal(data['mark_price']) if data['mark_price'] else data['mark_price'],
            Decimal(data['rate']) if data['rate'] else data['rate'],
            data['next_funding_time'],
            data['timestamp'],
            predicted_rate=Decimal(data['predicted_rate']) if data['predicted_rate'] else data['predicted_rate'],
        )

    cpdef dict to_dict(self, numeric_type=None, none_to=False):
        if numeric_type is None:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'mark_price': self.mark_price, 'rate': self.rate, 'next_funding_time': self.next_funding_time, 'predicted_rate': self.predicted_rate, 'timestamp': self.timestamp}
        else:
            # every one of these is nullable on the constructor, so every one is guarded - and
            # guarded on `is not None`, not truthiness, or a legitimate zero renders as null
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'mark_price': numeric_type(self.mark_price) if self.mark_price is not None else None, 'rate': numeric_type(self.rate) if self.rate is not None else None, 'next_funding_time': self.next_funding_time, 'predicted_rate': numeric_type(self.predicted_rate) if self.predicted_rate is not None else None, 'timestamp': self.timestamp}
        return data if not none_to else convert_none_values(data, none_to)

    def __repr__(self):
        return f"exchange: {self.exchange} symbol: {self.symbol} mark_price: {self.mark_price} rate: {self.rate} next_funding_time: {self.next_funding_time} predicted_rate: {self.predicted_rate} timestamp: {self.timestamp}"

    def __eq__(self, cmp):
        return self.exchange == cmp.exchange and self.symbol == cmp.symbol and self.mark_price == cmp.mark_price and self.rate == cmp.rate and self.next_funding_time == cmp.next_funding_time and self.predicted_rate == cmp.predicted_rate and self.timestamp == cmp.timestamp

    def __hash__(self):
        return hash(self.__repr__())


cdef class Candle:
    cdef readonly str exchange
    cdef readonly str symbol
    cdef readonly double start
    cdef readonly double stop
    cdef readonly str interval
    cdef readonly object trades  # None or int
    cdef readonly object open
    cdef readonly object close
    cdef readonly object high
    cdef readonly object low
    cdef readonly object volume
    cdef readonly bint closed
    cdef readonly object timestamp  # None or float
    cdef readonly object raw  # dict or list

    def __init__(self, exchange, symbol, start, stop, interval, trades, open, close, high, low, volume, closed, timestamp, raw=None):
        assert trades is None or isinstance(trades, int)
        assert isinstance(open, Decimal)
        assert isinstance(close, Decimal)
        assert isinstance(high, Decimal)
        assert isinstance(low, Decimal)
        assert isinstance(volume, Decimal)
        assert timestamp is None or isinstance(timestamp, float)

        self.exchange = exchange
        self.symbol = symbol
        self.start = start
        self.stop = stop
        self.interval = interval
        self.trades = trades
        self.open = open
        self.close = close
        self.high = high
        self.low = low
        self.volume = volume
        self.closed = closed
        self.timestamp = timestamp
        self.raw = raw

    @staticmethod
    def from_dict(data: dict) -> Candle:
        return Candle(
            data['exchange'],
            data['symbol'],
            data['start'],
            data['stop'],
            data['interval'],
            data['trades'],
            Decimal(data['open']),
            Decimal(data['close']),
            Decimal(data['high']),
            Decimal(data['low']),
            Decimal(data['volume']),
            data['closed'],
            data['timestamp'],
        )

    cpdef dict to_dict(self, numeric_type=None, none_to=False):
        if numeric_type is None:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'start': self.start, 'stop': self.stop, 'interval': self.interval, 'trades': self.trades, 'open': self.open, 'close': self.close, 'high': self.high, 'low': self.low, 'volume': self.volume, 'closed': self.closed, 'timestamp': self.timestamp}
        else:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'start': self.start, 'stop': self.stop, 'interval': self.interval, 'trades': self.trades, 'open': numeric_type(self.open), 'close': numeric_type(self.close), 'high': numeric_type(self.high), 'low': numeric_type(self.low), 'volume': numeric_type(self.volume), 'closed': self.closed, 'timestamp': self.timestamp}
        return data if not none_to else convert_none_values(data, none_to)

    def __repr__(self):
        return f"exchange: {self.exchange} symbol: {self.symbol} start: {self.start} stop: {self.stop} interval: {self.interval} trades: {self.trades} open: {self.open} close: {self.close} high: {self.high} low: {self.low} volume: {self.volume} closed: {self.closed} timestamp: {self.timestamp}"

    def __eq__(self, cmp):
        return self.exchange == cmp.exchange and self.symbol == cmp.symbol and self.start == cmp.start and self.stop == cmp.stop and self.interval == cmp.interval and self.trades == cmp.trades and self.open == cmp.open and self.close == cmp.close and self.high == cmp.high and self.low == cmp.low and self.volume == cmp.volume and self.timestamp == cmp.timestamp

    def __hash__(self):
        return hash(self.__repr__())


cdef class Index:
    cdef readonly str exchange
    cdef readonly str symbol
    cdef readonly object price
    cdef readonly double timestamp
    cdef readonly dict raw

    def __init__(self, exchange, symbol, price, timestamp, raw=None):
        assert isinstance(price, Decimal)

        self.exchange = exchange
        self.symbol = symbol
        self.price = price
        self.timestamp = timestamp
        self.raw = raw

    cpdef dict to_dict(self, numeric_type=None, none_to=False):
        if numeric_type is None:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'price': self.price, 'timestamp': self.timestamp}
        else:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'price': numeric_type(self.price), 'timestamp': self.timestamp}
        return data if not none_to else convert_none_values(data, none_to)

    def __repr__(self):
        return f"exchange: {self.exchange} symbol: {self.symbol} price: {self.price} timestamp: {self.timestamp}"

    def __eq__(self, cmp):
        return self.exchange == cmp.exchange and self.symbol == cmp.symbol and self.price == cmp.price and self.timestamp == cmp.timestamp

    def __hash__(self):
        return hash(self.__repr__())


cdef class OpenInterest:
    cdef readonly str exchange
    cdef readonly str symbol
    cdef readonly object open_interest
    cdef readonly object timestamp
    cdef readonly dict raw

    def __init__(self, exchange, symbol, open_interest, timestamp, raw=None):
        assert isinstance(open_interest, Decimal)
        assert timestamp is None or isinstance(timestamp, float)

        self.exchange = exchange
        self.symbol = symbol
        self.open_interest = open_interest
        self.timestamp = timestamp
        self.raw = raw

    cpdef dict to_dict(self, numeric_type=None, none_to=False):
        if numeric_type is None:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'open_interest': self.open_interest, 'timestamp': self.timestamp}
        else:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'open_interest': numeric_type(self.open_interest), 'timestamp': self.timestamp}
        return data if not none_to else convert_none_values(data, none_to)

    def __repr__(self):
        return f"exchange: {self.exchange} symbol: {self.symbol} open_interest: {self.open_interest} timestamp: {self.timestamp}"

    def __eq__(self, cmp):
        return self.exchange == cmp.exchange and self.symbol == cmp.symbol and self.open_interest == cmp.open_interest and self.timestamp == cmp.timestamp

    def __hash__(self):
        return hash(self.__repr__())


@cython.boundscheck(False)
@cython.wraparound(False)
cdef dict _side_to_str_keys(object side):
    cdef Py_ssize_t n = len(side)
    if n == 0:
        return PyDict_New()
    cdef dict out = PyDict_New()
    cdef object keys = side.keys()
    cdef Py_ssize_t i
    cdef object k, v
    if PyTuple_CheckExact(keys):
        for i in range(n):
            k = <object>PyTuple_GET_ITEM(keys, i)
            v = side[k]
            PyDict_SetItem(out, PyObject_Str(k), v)
        return out
    for k, v in side.items():
        PyDict_SetItem(out, PyObject_Str(k), v)
    return out


@cython.boundscheck(False)
@cython.wraparound(False)
cdef dict _convert_dict_float(dict d):
    cdef dict out = PyDict_New()
    cdef object k, v
    for k, v in d.items():
        PyDict_SetItem(out, k, _fast_nb_float(v))
    return out


@cython.boundscheck(False)
@cython.wraparound(False)
cdef dict _convert_dict_str(dict d):
    cdef dict out = PyDict_New()
    cdef object k, v
    for k, v in d.items():
        if not PyUnicode_CheckExact(v):
            v = PyObject_Str(v)
        PyDict_SetItem(out, k, v)
    return out


@cython.boundscheck(False)
@cython.wraparound(False)
cdef dict _convert_dict_decimal(dict d):
    cdef dict out = PyDict_New()
    cdef object k, v
    for k, v in d.items():
        if Py_TYPE(v) is not <PyTypeObject*>_DECIMAL_TYPE:
            v = Decimal(v)
        PyDict_SetItem(out, k, v)
    return out


@cython.boundscheck(False)
@cython.wraparound(False)
cdef dict _convert_dict_generic(dict d, object numeric_type):
    cdef dict out = PyDict_New()
    cdef object k, v
    for k, v in d.items():
        PyDict_SetItem(out, k, numeric_type(v))
    return out


@cython.boundscheck(False)
@cython.wraparound(False)
cdef dict _side_to_float(object side):
    cdef Py_ssize_t n = len(side)
    if n == 0:
        return PyDict_New()
    cdef dict out = PyDict_New()
    cdef object keys = side.keys()
    cdef Py_ssize_t i
    cdef object k, v
    if PyTuple_CheckExact(keys):
        for i in range(n):
            k = <object>PyTuple_GET_ITEM(keys, i)
            v = side[k]
            k = _fast_nb_float(k)
            if PyDict_Check(v):
                v = _convert_dict_float(v)
            else:
                v = _fast_nb_float(v)
            PyDict_SetItem(out, k, v)
        return out
    for k, v in side.items():
        k = _fast_nb_float(k)
        if PyDict_Check(v):
            v = _convert_dict_float(v)
        else:
            v = _fast_nb_float(v)
        PyDict_SetItem(out, k, v)
    return out


@cython.boundscheck(False)
@cython.wraparound(False)
cdef dict _side_to_decimal_str(object side):
    cdef Py_ssize_t n = len(side)
    if n == 0:
        return PyDict_New()
    cdef dict out = PyDict_New()
    cdef object keys = side.keys()
    cdef Py_ssize_t i
    cdef object k, v
    cdef PyTypeObject* dec_type = <PyTypeObject*>_DECIMAL_TYPE
    if PyTuple_CheckExact(keys):
        for i in range(n):
            k = <object>PyTuple_GET_ITEM(keys, i)
            v = side[k]
            if Py_TYPE(k) is dec_type:
                k = PyObject_Str(k)
            else:
                k = PyObject_Str(Decimal(k))
            if PyDict_Check(v):
                v = _convert_dict_decimal(v)
            elif Py_TYPE(v) is not dec_type:
                v = Decimal(v)
            PyDict_SetItem(out, k, v)
        return out
    for k, v in side.items():
        if Py_TYPE(k) is dec_type:
            k = PyObject_Str(k)
        else:
            k = PyObject_Str(Decimal(k))
        if PyDict_Check(v):
            v = _convert_dict_decimal(v)
        elif Py_TYPE(v) is not dec_type:
            v = Decimal(v)
        PyDict_SetItem(out, k, v)
    return out


@cython.boundscheck(False)
@cython.wraparound(False)
cdef dict _side_to_str(object side):
    cdef Py_ssize_t n = len(side)
    if n == 0:
        return PyDict_New()
    cdef dict out = PyDict_New()
    cdef object keys = side.keys()
    cdef Py_ssize_t i
    cdef object k, v
    if PyTuple_CheckExact(keys):
        for i in range(n):
            k = <object>PyTuple_GET_ITEM(keys, i)
            v = side[k]
            if not PyUnicode_CheckExact(k):
                k = PyObject_Str(k)
            if PyDict_Check(v):
                v = _convert_dict_str(v)
            elif not PyUnicode_CheckExact(v):
                v = PyObject_Str(v)
            PyDict_SetItem(out, k, v)
        return out
    for k, v in side.items():
        if not PyUnicode_CheckExact(k):
            k = PyObject_Str(k)
        if PyDict_Check(v):
            v = _convert_dict_str(v)
        elif not PyUnicode_CheckExact(v):
            v = PyObject_Str(v)
        PyDict_SetItem(out, k, v)
    return out


@cython.boundscheck(False)
@cython.wraparound(False)
cdef dict _side_to_generic(object side, object numeric_type):
    cdef Py_ssize_t n = len(side)
    if n == 0:
        return PyDict_New()
    cdef dict out = PyDict_New()
    cdef object keys = side.keys()
    cdef Py_ssize_t i
    cdef object k, v
    if PyTuple_CheckExact(keys):
        for i in range(n):
            k = <object>PyTuple_GET_ITEM(keys, i)
            v = side[k]
            if PyDict_Check(v):
                v = _convert_dict_generic(v, numeric_type)
            else:
                v = numeric_type(v)
            PyDict_SetItem(out, numeric_type(k), v)
        return out
    for k, v in side.items():
        if PyDict_Check(v):
            v = _convert_dict_generic(v, numeric_type)
        else:
            v = numeric_type(v)
        PyDict_SetItem(out, numeric_type(k), v)
    return out


@cython.boundscheck(False)
@cython.wraparound(False)
cdef dict _book_to_str_keys(object book):
    return {BID: _side_to_str_keys(book.bids), ASK: _side_to_str_keys(book.asks)}


@cython.boundscheck(False)
@cython.wraparound(False)
cdef dict _book_to_float(object book):
    return {BID: _side_to_float(book.bids), ASK: _side_to_float(book.asks)}


@cython.boundscheck(False)
@cython.wraparound(False)
cdef dict _book_to_decimal_str(object book):
    return {BID: _side_to_decimal_str(book.bids), ASK: _side_to_decimal_str(book.asks)}


@cython.boundscheck(False)
@cython.wraparound(False)
cdef dict _book_to_str(object book):
    return {BID: _side_to_str(book.bids), ASK: _side_to_str(book.asks)}


@cython.boundscheck(False)
@cython.wraparound(False)
cdef dict _book_to_generic(object book, object numeric_type):
    return {BID: _side_to_generic(book.bids, numeric_type), ASK: _side_to_generic(book.asks, numeric_type)}


@cython.boundscheck(False)
@cython.wraparound(False)
cdef list _convert_delta_entries(object entries, object numeric_type):
    cdef Py_ssize_t n = len(entries)
    if n == 0:
        return []
    cdef list out = [None] * n
    cdef Py_ssize_t i
    cdef object entry, a, b
    cdef bint is_float = numeric_type is _FLOAT_TYPE
    cdef bint is_str = numeric_type is _STR_TYPE
    cdef bint is_dec = numeric_type is _DECIMAL_TYPE
    cdef PyTypeObject* dec_type = <PyTypeObject*>_DECIMAL_TYPE
    for i, entry in enumerate(entries):
        if PyTuple_CheckExact(entry) and PyTuple_GET_SIZE(entry) == 2:
            a = <object>PyTuple_GET_ITEM(entry, 0)
            b = <object>PyTuple_GET_ITEM(entry, 1)
            if is_float:
                if Py_TYPE(a) is dec_type:
                    a = _fast_nb_float(a)
                if Py_TYPE(b) is dec_type:
                    b = _fast_nb_float(b)
            elif is_str:
                if Py_TYPE(a) is dec_type:
                    a = PyObject_Str(a)
                if Py_TYPE(b) is dec_type:
                    b = PyObject_Str(b)
            elif is_dec:
                pass
            else:
                if Py_TYPE(a) is dec_type:
                    a = numeric_type(a)
                if Py_TYPE(b) is dec_type:
                    b = numeric_type(b)
            out[i] = (a, b)
        else:
            if is_float:
                out[i] = tuple(_fast_nb_float(v) if Py_TYPE(v) is dec_type else v for v in entry)
            elif is_str:
                out[i] = tuple(PyObject_Str(v) if Py_TYPE(v) is dec_type else v for v in entry)
            elif is_dec:
                out[i] = tuple(entry)
            else:
                out[i] = tuple(numeric_type(v) if Py_TYPE(v) is dec_type else v for v in entry)
    return out


@cython.boundscheck(False)
@cython.wraparound(False)
cdef dict _convert_delta(dict book_delta, object numeric_type):
    return {
        BID: _convert_delta_entries(book_delta[BID], numeric_type),
        ASK: _convert_delta_entries(book_delta[ASK], numeric_type),
    }


@cython.boundscheck(False)
@cython.wraparound(False)
cdef bint _books_equal(object book_a, object book_b) except -1:
    if book_a is book_b:
        return True
    cdef object bids_a = book_a.bids
    cdef object asks_a = book_a.asks
    cdef object bids_b = book_b.bids
    cdef object asks_b = book_b.asks
    cdef Py_ssize_t nb = len(bids_a)
    cdef Py_ssize_t na = len(asks_a)
    if nb != len(bids_b) or na != len(asks_b):
        return False
    if nb:
        if bids_a.index(0) != bids_b.index(0):
            return False
        if nb > 1 and bids_a.index(-1) != bids_b.index(-1):
            return False
    if na:
        if asks_a.index(0) != asks_b.index(0):
            return False
        if na > 1 and asks_a.index(-1) != asks_b.index(-1):
            return False
    return bids_a.to_dict() == bids_b.to_dict() and asks_a.to_dict() == asks_b.to_dict()


def _string_keys(book: dict) -> dict:
    return {side: _side_to_str_keys(levels) for side, levels in book.items()}


def _decimal_keys(levels):
    # to_dict() writes price keys as strings, and the book would sort them as text
    if not levels:
        return levels
    cdef dict out = PyDict_New()
    cdef object price, level
    for price, level in levels.items():
        if PyUnicode_CheckExact(price):
            price = Decimal(price)
        PyDict_SetItem(out, price, level)
    return out


cdef class OrderBook:
    cdef readonly str exchange
    cdef readonly str symbol
    cdef readonly object book
    cdef public dict delta
    cdef public object sequence_number
    cdef public object checksum
    cdef public object timestamp
    cdef public object raw  # Can be dict or list

    def __init__(self, exchange, symbol, bids=None, asks=None, max_depth=0, truncate=False, checksum_format=None):
        self.exchange = exchange
        self.symbol = symbol
        self.book = _OrderBook(max_depth=max_depth, checksum_format=checksum_format, max_depth_strict=truncate)
        if bids:
            self.book.bids = bids
        if asks:
            self.book.asks = asks
        self.delta = None
        self.timestamp = None
        self.sequence_number = None
        self.checksum = None
        self.raw = None

    @staticmethod
    def from_dict(data: dict) -> OrderBook:
        ob = OrderBook(data['exchange'], data['symbol'], bids=_decimal_keys(data['book'][BID]), asks=_decimal_keys(data['book'][ASK]))
        ob.timestamp = data['timestamp']
        if 'delta' in data:
            ob.delta = data['delta']
        return ob

    cpdef dict _delta(self, book_delta: dict, numeric_type):
        return _convert_delta(book_delta, numeric_type)

    def to_dict(self, delta=False, numeric_type=None, none_to=False) -> dict:
        with cython.critical_section(self):
            book = self.book
            book_delta = self.delta
            timestamp = self.timestamp
            sequence_number = self.sequence_number
            checksum = self.checksum

        assert sequence_number is None or isinstance(sequence_number, int)
        assert checksum is None or isinstance(checksum, (str, int))
        assert timestamp is None or isinstance(timestamp, float)

        if delta:
            if numeric_type is None or not book_delta:
                data = {'exchange': self.exchange, 'symbol': self.symbol, 'delta': book_delta, 'timestamp': timestamp}
            else:
                data = {'exchange': self.exchange, 'symbol': self.symbol, 'delta': _convert_delta(book_delta, numeric_type), 'timestamp': timestamp}
            return data if not none_to else convert_none_values(data, none_to)

        if numeric_type is None:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'book': _book_to_str_keys(book), 'delta': book_delta, 'timestamp': timestamp}
            return data if not none_to else convert_none_values(data, none_to)

        if numeric_type is _FLOAT_TYPE:
            book_dict = _book_to_float(book)
        elif numeric_type is _DECIMAL_TYPE:
            book_dict = _book_to_decimal_str(book)
        elif numeric_type is _STR_TYPE:
            book_dict = _book_to_str(book)
        else:
            book_dict = _book_to_generic(book, numeric_type)

        data = {'exchange': self.exchange, 'symbol': self.symbol, 'book': book_dict, 'delta': _convert_delta(book_delta, numeric_type) if book_delta else None, 'timestamp': timestamp}
        return data if not none_to else convert_none_values(data, none_to)

    def __repr__(self):
        with cython.critical_section(self):
            timestamp = self.timestamp
        return f"exchange: {self.exchange} symbol: {self.symbol} book: {self.book} timestamp: {timestamp}"

    def __eq__(self, cmp):
        if not isinstance(cmp, OrderBook):
            return NotImplemented
        with cython.critical_section(self):
            book = self.book
            book_delta = self.delta
            timestamp = self.timestamp
            sequence_number = self.sequence_number
            checksum = self.checksum
        return (
            self.exchange == cmp.exchange
            and self.symbol == cmp.symbol
            and timestamp == cmp.timestamp
            and sequence_number == cmp.sequence_number
            and checksum == cmp.checksum
            and book_delta == cmp.delta
            and _books_equal(book, cmp.book)
        )

    def __hash__(self):
        return hash(self.__repr__())


cdef class L1Book:
    cdef readonly str exchange
    cdef readonly str symbol
    cdef readonly object bid_price
    cdef readonly object bid_size
    cdef readonly object ask_price
    cdef readonly object ask_size
    cdef readonly double timestamp
    cdef readonly dict raw

    def __init__(self, exchange, symbol, bid_price, bid_size, ask_price, ask_size, timestamp, raw=None):
        assert isinstance(bid_price, Decimal)
        assert isinstance(bid_size, Decimal)
        assert isinstance(ask_price, Decimal)
        assert isinstance(ask_size, Decimal)

        self.exchange = exchange
        self.symbol = symbol
        self.bid_price = bid_price
        self.bid_size = bid_size
        self.ask_price = ask_price
        self.ask_size = ask_size
        self.timestamp = timestamp
        self.raw = raw

    cpdef dict to_dict(self, numeric_type=None, none_to=False):
        if numeric_type is None:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'bid_price': self.bid_price, 'bid_size': self.bid_size, 'ask_price': self.ask_price, 'ask_size': self.ask_size, 'timestamp': self.timestamp}
        else:
            data = {'exchange': self.exchange, 'symbol': self.symbol, 'bid_price': numeric_type(self.bid_price), 'bid_size': numeric_type(self.bid_size), 'ask_price': numeric_type(self.ask_price), 'ask_size': numeric_type(self.ask_size), 'timestamp': self.timestamp}
        return data if not none_to else convert_none_values(data, none_to)

    def __repr__(self):
        return f'exchange: {self.exchange} symbol: {self.symbol} bid_price: {self.bid_price} bid_size: {self.bid_size}, ask_price: {self.ask_price} ask_size: {self.ask_size} timestamp: {self.timestamp}'

    def __eq__(self, cmp):
        return self.exchange == cmp.exchange and self.symbol == cmp.symbol and self.bid_price == cmp.bid_price and self.bid_size == cmp.bid_size and self.ask_price == cmp.ask_price and self.ask_size == cmp.ask_size and self.timestamp == cmp.timestamp

    def __hash__(self):
        return hash(self.__repr__())
