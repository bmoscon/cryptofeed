'''
Copyright (C) 2017-2026 Bryant Moscon - bmoscon@gmail.com

Please see the LICENSE file for the terms and conditions
associated with this software.
'''
import logging
from decimal import Decimal
from typing import Dict, Tuple, Union
from collections import OrderedDict, defaultdict

from cryptofeed import _json as json

from cryptofeed.connection import AsyncConnection, RestEndpoint, Routes, WebsocketEndpoint, WSAsyncConn
from cryptofeed.exceptions import MissingSequenceNumber, UnsupportedSymbol
from cryptofeed.defines import BID, ASK, BUY, CANDLES, COINBASE, L2_BOOK, SELL, TICKER, TRADES
from cryptofeed.feed import Feed
from cryptofeed.symbols import Symbol, Symbols
from cryptofeed.types import Candle, OrderBook, Ticker, Trade

LOG = logging.getLogger(__name__)


class Coinbase(Feed):
    id = COINBASE
    websocket_endpoints = [WebsocketEndpoint('wss://advanced-trade-ws.coinbase.com', options={'compression': None})]
    rest_endpoints = [RestEndpoint('https://api.coinbase.com/api/v3/brokerage', routes=Routes('/market/products', l2book='/market/product_book?product_id={}&limit={}'))]

    websocket_channels = {
        L2_BOOK: 'level2',
        TRADES: 'market_trades',
        TICKER: 'ticker',
        CANDLES: 'candles',
    }
    request_limit = 10
    valid_candle_intervals = {'5m'}
    candle_interval_map = {'5m': 300}
    l2_products_per_connection = 30
    trade_id_window = 1000

    @classmethod
    def _parse_symbol_data(cls, data: list) -> Tuple[Dict, Dict]:
        ret = {}
        info = defaultdict(dict)

        for entry in data['products']:
            if entry['status'] != 'online':
                continue
            sym = Symbol(entry['base_currency_id'], entry['quote_currency_id'])
            if entry.get('alias'):
                info['alias'][sym.normalized] = entry['alias']
                continue

            info['tick_size'][sym.normalized] = entry['quote_increment']
            info['instrument_type'][sym.normalized] = sym.type
            ret[sym.normalized] = entry['product_id']
        return ret, info

    def std_symbol_to_exchange_symbol(self, symbol: Union[str, Symbol]) -> str:
        try:
            return super().std_symbol_to_exchange_symbol(symbol)
        except UnsupportedSymbol as e:
            if isinstance(symbol, Symbol):
                symbol = symbol.normalized

            book = Symbols.get(self.id)[1].get('alias', {}).get(symbol) if Symbols.populated(self.id) else None
            if book is None:
                raise

            raise UnsupportedSymbol(f'{e}: Coinbase serves it from the {book} book and delivers its data as {book} - subscribe to {book} instead') from None

    def __init__(self, callbacks=None, candle_grace: float = 60.0, **kwargs):
        """
        candle_grace: float
            seconds after candle interval before its considered closed. Coinbase sends no close flag
        """
        super().__init__(callbacks=callbacks, **kwargs)
        self.candle_grace = candle_grace
        self._sequence_num = {}
        self._candles = {}
        self._acks_pending = {}
        self._empty_snapshots = {}
        self._trade_ids = defaultdict(OrderedDict)

    def _check_subscriptions(self, acked: dict, conn: AsyncConnection):
        uuid = getattr(conn, 'uuid', None)
        pending = self._acks_pending.get(uuid)

        if not pending:
            return

        if pending > 1:
            self._acks_pending[uuid] = pending - 1
            return

        del self._acks_pending[uuid]

        aliases = Symbols.get(self.id)[1].get('alias', {}) if Symbols.populated(self.id) else {}
        missing = defaultdict(list)

        for channel, products in conn.subscription.items():
            served = set(acked.get(channel, ()))
            left = tuple(f'{product} (served as {aliases[product]})' if product in aliases else product
                         for product in products if product not in served)
            if left:
                missing[left].append(channel)

        if missing:
            LOG.warning('%s: %s: the venue did not acknowledge %s - it sends no data under these product ids', self.id, uuid, '; '.join(f"{', '.join(products)} on {', '.join(channels)}" for products, channels in missing.items()))

    def _check_sequence_num(self, msg: dict, conn: AsyncConnection) -> bool:
        sequence = msg.get('sequence_num')
        uuid = getattr(conn, 'uuid', None)
        if sequence is None or uuid is None:
            return True
        last = self._sequence_num.get(uuid)
        if last is not None and sequence <= last:
            LOG.warning('%s: %s sequence went backwards, %d after %d - ignoring per exchange docs', self.id, uuid, sequence, last)
            return False
        self._sequence_num[uuid] = sequence
        if last is not None and sequence != last + 1:
            raise MissingSequenceNumber(f"{self.id}: expected sequence number {last + 1}, got {sequence}")
        return True


    def _parse_snapshot(self, symbol: str, data) -> OrderBook:
        pricebook = json.loads(data, parse_float=Decimal)['pricebook']
        bids = {Decimal(level['price']): Decimal(level['size']) for level in pricebook['bids']}
        asks = {Decimal(level['price']): Decimal(level['size']) for level in pricebook['asks']}
        book = OrderBook(self.id, symbol, max_depth=self.max_depth, bids=bids, asks=asks)
        book.timestamp = self.timestamp_normalize(pricebook['time']) if pricebook.get('time') else None
        book.raw = pricebook
        return book

    def _note_trade_ids(self, trades: list):
        for t in trades:
            ids = self._trade_ids[t.symbol]
            ids[t.id] = None
            if len(ids) > self.trade_id_window:
                ids.popitem(last=False)

    async def _trade_update(self, event: dict, timestamp: float, uuid: str):
        '''
        {
            'trade_id': '43736593',
            'side': 'BUY' or 'SELL',
            'size': '0.01235647',
            'price': '8506.26000000',
            'product_id': 'BTC-USD',
            'time': '2018-05-21T00:26:05.585000Z'
        }

        'side' is the maker side of the trade but we report the taker side
        '''
        trades = []
        for msg in event['trades']:
            side = SELL if msg.get('side') == 'BUY' else BUY if msg.get('side') == 'SELL' else None
            if side is None:
                LOG.warning('%s: unexpected market_trades side %r for %s trade %s - skipping', self.id, msg.get('side'), msg.get('product_id'), msg.get('trade_id'))
                continue

            trades.append(Trade(
                self.id,
                self.exchange_symbol_to_std_symbol(msg['product_id']),
                side,
                Decimal(msg['size']),
                Decimal(msg['price']),
                self.timestamp_normalize(msg['time']),
                id=str(msg['trade_id']),
                type='market',
                raw=msg
            ))

        trades = list({(t.symbol, t.id): t for t in trades if t.id not in self._trade_ids[t.symbol]}.values())
        if event['type'] == 'snapshot':
            if not event['trades']:
                self._empty_snapshots.setdefault(uuid, set()).add(TRADES)
            first = {t.symbol for t in trades if self.trade_watermark.get(t.symbol) is None}
            fresh = self.trade_watermark.batch(trades)
            history = sorted((t for t in trades if t.symbol in first), key=lambda t: (t.timestamp, len(t.id), t.id))
            self._note_trade_ids(history + [t for t in fresh if t.symbol not in first])
            trades = fresh
        else:
            trades = self.trade_watermark.live(trades, sort=True)
            self._note_trade_ids(trades)

        for t in trades:
            await self.callback(TRADES, t, timestamp)

    async def _ticker_update(self, msg: dict, timestamp: float, ts: str):
        '''
        {
            'type': 'ticker',
            'product_id': 'BTC-USD',
            'price': '65093.36',
            'volume_24_h': '2860.31872502',
            'low_24_h': '64675.22', 'high_24_h': '65252.99',
            'low_52_w': '57717.55', 'high_52_w': '126296',
            'price_percent_chg_24_h': '0.09772441285005',
            'best_bid': '65093.36', 'best_ask': '65093.37',
            'best_bid_quantity': '0.15298222', 'best_ask_quantity': '0.19057584'
        }
        '''
        t = Ticker(
            self.id,
            self.exchange_symbol_to_std_symbol(msg['product_id']),
            Decimal(msg['best_bid']),
            Decimal(msg['best_ask']),
            self.timestamp_normalize(ts),
            raw=msg
        )
        await self.callback(TICKER, t, timestamp)

    def _candle(self, symbol: str, start: float, msg: dict, ts: float, closed: bool) -> Candle:
        '''
        {
            'start': '1786269300',
            'high': '64836.04', 'low': '64799.98',
            'open': '64804.5', 'close': '64832.31',
            'volume': '3.70089188',
            'product_id': 'BTC-USD'
        }
        '''
        return Candle(
            self.id,
            symbol,
            start,
            start + self.candle_interval_map[self.candle_interval] - 1,
            self.candle_interval,
            None,
            Decimal(msg['open']),
            Decimal(msg['close']),
            Decimal(msg['high']),
            Decimal(msg['low']),
            Decimal(msg['volume']),
            closed,
            ts,
            raw=msg
        )

    async def _candle_update(self, event: dict, timestamp: float, ts: str, uuid: str):
        ts = self.timestamp_normalize(ts)
        closes = self.candle_interval_map[self.candle_interval] + self.candle_grace
        rows = [(self.exchange_symbol_to_std_symbol(msg['product_id']), float(msg['start']), msg) for msg in event['candles']]

        if event.get('type') == 'snapshot' and not rows:
            self._empty_snapshots.setdefault(uuid, set()).add(CANDLES)
        elif event.get('type') == 'snapshot':
            closed = [self._candle(symbol, start, msg, ts, True) for symbol, start, msg in rows if start + closes <= ts]
            for c in self.candle_watermark.batch(closed, symbol=rows[0][0], interval=self.candle_interval):
                await self.callback(CANDLES, c, timestamp)
            rows = [row for row in rows if row[1] + closes > ts]

        held = self._candles.setdefault(uuid, {})
        for symbol, start, msg in rows:
            mark = self.candle_watermark.get(symbol, self.candle_interval)
            if mark is None or start > mark:
                held[symbol, start] = (msg, ts)
        await self._close_candles(uuid, ts, timestamp)

        if not self.candle_closed_only:
            candles = [self._candle(symbol, start, msg, ts, False) for symbol, start, msg in rows if (symbol, start) in held]
            for c in self.candle_watermark.live(candles):
                await self.callback(CANDLES, c, timestamp)

    async def _close_candles(self, uuid: str, ts: float, timestamp: float):
        closes = self.candle_interval_map[self.candle_interval] + self.candle_grace
        held = self._candles.get(uuid, {})
        ended = [key for key in held if key[1] + closes <= ts]

        if not ended:
            return

        candles = [self._candle(symbol, start, *held.pop((symbol, start)), True) for symbol, start in ended]
        for c in self.candle_watermark.live(candles):
            await self.callback(CANDLES, c, timestamp)

    async def _pair_level2_snapshot(self, msg: dict, timestamp: float, ts: str):
        pair = self.exchange_symbol_to_std_symbol(msg['product_id'])
        bids, asks = {}, {}

        for update in msg['updates']:
            side = bids if update['side'] == 'bid' else asks
            side[Decimal(update['price_level'])] = Decimal(update['new_quantity'])
        if pair not in self._l2_book:
            self._l2_book[pair] = OrderBook(self.id, pair, max_depth=self.max_depth, bids=bids, asks=asks)
        else:
            self._l2_book[pair].book.bids = bids
            self._l2_book[pair].book.asks = asks

        await self.book_callback(L2_BOOK, self._l2_book[pair], timestamp, timestamp=self.timestamp_normalize(ts), raw=msg)

    async def _pair_level2_update(self, msg: dict, timestamp: float, ts: str):
        pair = self.exchange_symbol_to_std_symbol(msg['product_id'])
        if pair not in self._l2_book:
            return

        book = self._l2_book[pair].book
        delta = {BID: [], ASK: []}
        for update in msg['updates']:
            side = BID if update['side'] == 'bid' else ASK
            price = Decimal(update['price_level'])
            amount = Decimal(update['new_quantity'])

            if amount == 0:
                if price in book[side]:
                    del book[side][price]
                    delta[side].append((price, 0))
            else:
                book[side][price] = amount
                delta[side].append((price, amount))

        await self.book_callback(L2_BOOK, self._l2_book[pair], timestamp, timestamp=self.timestamp_normalize(ts), raw=msg, delta=delta)

    async def message_handler(self, msg: str, conn: AsyncConnection, timestamp: float):
        msg = json.loads(msg, parse_float=Decimal)
        if not self._check_sequence_num(msg, conn):
            return
        uuid = getattr(conn, 'uuid', None)
        if msg.get('type') == 'error':
            LOG.error('%s: %s: the venue refused a request: %s', self.id, uuid, msg.get('message'))
            return
        if 'channel' in msg and 'events' in msg:
            for event in msg['events']:
                if msg['channel'] == 'market_trades':
                    if event.get('type') in ('update', 'snapshot'):
                        await self._trade_update(event, timestamp, uuid)
                    else:
                        LOG.warning('%s: unexpected market_trades event type %r', self.id, event.get('type'))
                elif msg['channel'] == 'l2_data':
                    if event.get('type') == 'update':
                        await self._pair_level2_update(event, timestamp, msg['timestamp'])
                    elif event.get('type') == 'snapshot':
                        await self._pair_level2_snapshot(event, timestamp, msg['timestamp'])
                elif msg['channel'] == 'ticker':
                    for ticker in event['tickers']:
                        await self._ticker_update(ticker, timestamp, msg['timestamp'])
                elif msg['channel'] == 'candles':
                    await self._candle_update(event, timestamp, msg['timestamp'], uuid)
                elif msg['channel'] == 'heartbeats':
                    if self._candles.get(uuid):
                        await self._close_candles(uuid, self.timestamp_normalize(msg['timestamp']), timestamp)
                elif msg['channel'] == 'subscriptions':
                    self._check_subscriptions(event.get('subscriptions') or {}, conn)
                else:
                    LOG.warning("%s: Invalid message type %s", self.id, msg)

    def connect(self):
        ret = []
        level2, size = self.websocket_channels[L2_BOOK], self.l2_products_per_connection
        for conn, subscribe, handler in super().connect():
            ret.append((conn, subscribe, handler))
            products = conn.subscription.get(level2, [])
            if len(products) > size:
                conn.subscription = {chan: products[:size] if chan == level2 else pairs for chan, pairs in conn.subscription.items()}
                ret.extend((WSAsyncConn(conn.address, self.id, subscription={level2: products[start:start + size]}, **conn.ws_kwargs), subscribe, handler)
                           for start in range(size, len(products), size))
        return ret

    async def subscribe(self, conn: AsyncConnection):
        uuid = getattr(conn, 'uuid', None)

        for product in conn.subscription.get(self.websocket_channels[L2_BOOK], ()):
            self._l2_book.pop(self.exchange_symbol_to_std_symbol(product), None)

        self._sequence_num.pop(uuid, None)
        self._candles.pop(uuid, None)
        for channel in self._empty_snapshots.pop(uuid, ()):
            for product in conn.subscription.get(self.websocket_channels[channel], ()):
                symbol = self.exchange_symbol_to_std_symbol(product)
                if channel == TRADES:
                    self.trade_watermark.batch([], symbol=symbol)
                else:
                    self.candle_watermark.batch([], symbol=symbol, interval=self.candle_interval)
        all_pairs = list()

        async def _subscribe(chan: str, product_ids: list):
            params = {"type": "subscribe",
                      "product_ids": product_ids,
                      "channel": chan
                      }
            await conn.write(json.dumps(params))

        self._acks_pending[uuid] = sum(1 for products in conn.subscription.values() if products) + 1
        for channel in conn.subscription:
            all_pairs += conn.subscription[channel]
            await _subscribe(channel, conn.subscription[channel])

        all_pairs = list(dict.fromkeys(all_pairs))
        await _subscribe('heartbeats', all_pairs)
