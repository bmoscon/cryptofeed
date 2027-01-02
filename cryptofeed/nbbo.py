'''
Copyright (C) 2017-2026 Bryant Moscon - bmoscon@gmail.com

Please see the LICENSE file for the terms and conditions
associated with this software.
'''
from cryptofeed.callback import Callback


class _SymbolNBBO:
    __slots__ = (
        'bids',
        'asks',
        'best_bid_ex',
        'best_bid',
        'best_ask_ex',
        'best_ask',
        'last_bid',
        'last_ask',
        'last_bid_ex',
        'last_ask_ex',
        'has_last',
    )

    def __init__(self, bids: dict, asks: dict):
        self.bids = bids
        self.asks = asks
        self.best_bid_ex = None
        self.best_bid = None
        self.best_ask_ex = None
        self.best_ask = None
        self.last_bid = None
        self.last_ask = None
        self.last_bid_ex = None
        self.last_ask_ex = None
        self.has_last = False


class NBBO(Callback):
    def __init__(self, callback, symbols):
        self.bids = {symbol: {} for symbol in symbols}
        self.asks = {symbol: {} for symbol in symbols}
        self._states = {symbol: _SymbolNBBO(self.bids[symbol], self.asks[symbol]) for symbol in symbols}

        self.last_update = {}

        super(NBBO, self).__init__(callback)

    @staticmethod
    def _update_bid(st: _SymbolNBBO, exchange, side) -> bool:
        if side:
            quote = side.index(0)
            price = quote[0]
            st.bids[exchange] = quote
            best_bid = st.best_bid
            if best_bid is None or price > best_bid[0]:
                st.best_bid_ex = exchange
                st.best_bid = quote
                return True
            if price == best_bid[0]:
                if exchange == st.best_bid_ex:
                    st.best_bid = quote
                else:
                    # Preserve first-inserted tie-breaking semantics of max().
                    for ex, q in st.bids.items():
                        if q[0] == price:
                            st.best_bid_ex = ex
                            st.best_bid = q
                            break
                return True
            if exchange == st.best_bid_ex:
                it = iter(st.bids.items())
                best_ex, best_quote = next(it)
                for ex, q in it:
                    if q[0] > best_quote[0]:
                        best_ex = ex
                        best_quote = q
                st.best_bid_ex = best_ex
                st.best_bid = best_quote
                return True
            return False

        if st.bids.pop(exchange, None) is not None and st.best_bid_ex == exchange:
            if not st.bids:
                st.best_bid_ex = None
                st.best_bid = None
            else:
                it = iter(st.bids.items())
                best_ex, best_quote = next(it)
                for ex, q in it:
                    if q[0] > best_quote[0]:
                        best_ex = ex
                        best_quote = q
                st.best_bid_ex = best_ex
                st.best_bid = best_quote
            return True
        return False

    @staticmethod
    def _update_ask(st: _SymbolNBBO, exchange, side) -> bool:
        if side:
            quote = side.index(0)
            price = quote[0]
            st.asks[exchange] = quote
            best_ask = st.best_ask
            if best_ask is None or price < best_ask[0]:
                st.best_ask_ex = exchange
                st.best_ask = quote
                return True
            if price == best_ask[0]:
                if exchange == st.best_ask_ex:
                    st.best_ask = quote
                else:
                    # Preserve first-inserted tie-breaking semantics of min().
                    for ex, q in st.asks.items():
                        if q[0] == price:
                            st.best_ask_ex = ex
                            st.best_ask = q
                            break
                return True
            if exchange == st.best_ask_ex:
                it = iter(st.asks.items())
                best_ex, best_quote = next(it)
                for ex, q in it:
                    if q[0] < best_quote[0]:
                        best_ex = ex
                        best_quote = q
                st.best_ask_ex = best_ex
                st.best_ask = best_quote
                return True
            return False

        if st.asks.pop(exchange, None) is not None and st.best_ask_ex == exchange:
            if not st.asks:
                st.best_ask_ex = None
                st.best_ask = None
            else:
                it = iter(st.asks.items())
                best_ex, best_quote = next(it)
                for ex, q in it:
                    if q[0] < best_quote[0]:
                        best_ex = ex
                        best_quote = q
                st.best_ask_ex = best_ex
                st.best_ask = best_quote
            return True
        return False

    def _update(self, book):
        st = self._states[book.symbol]
        self._update_bid(st, book.exchange, book.book.bids)
        self._update_ask(st, book.exchange, book.book.asks)

        bid = st.best_bid
        ask = st.best_ask
        if bid is None or ask is None:
            return None

        return bid, ask, st.best_bid_ex, st.best_ask_ex

    async def __call__(self, book, receipt_timestamp: float):
        symbol = book.symbol
        st = self._states[symbol]
        exchange = book.exchange

        bid_changed = self._update_bid(st, exchange, book.book.bids)
        ask_changed = self._update_ask(st, exchange, book.book.asks)

        bid = st.best_bid
        ask = st.best_ask
        if bid is None or ask is None:
            if st.has_last:
                # A later valid NBBO is a new quote, even if its prices match the old one.
                st.has_last = False
                st.last_bid = None
                st.last_ask = None
            return

        bid_ex = st.best_bid_ex
        ask_ex = st.best_ask_ex

        # only write updates when a best bid / best ask changes
        if st.has_last:
            if not bid_changed and not ask_changed:
                return
            if st.last_bid == bid and st.last_ask == ask and st.last_bid_ex == bid_ex and st.last_ask_ex == ask_ex:
                return

        st.has_last = True
        st.last_bid = bid
        st.last_ask = ask
        st.last_bid_ex = bid_ex
        st.last_ask_ex = ask_ex
        await self.callback(symbol, bid[0], bid[1], ask[0], ask[1], bid_ex, ask_ex)
