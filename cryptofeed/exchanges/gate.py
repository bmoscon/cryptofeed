'''
Copyright (C) 2017-2026 Bryant Moscon - bmoscon@gmail.com

Please see the LICENSE file for the terms and conditions
associated with this software.
'''
import asyncio
from collections import defaultdict
import logging
from decimal import Decimal
import time
from typing import Dict, Tuple

from cryptofeed import _json as json

from cryptofeed.connection import AsyncConnection, RestEndpoint, Routes, WebsocketEndpoint
from cryptofeed.defines import BID, ASK, CANDLES, GATE, L2_BOOK, TICKER, TRADES, BUY, SELL
from cryptofeed.exceptions import MissingSequenceNumber
from cryptofeed.feed import Feed
from cryptofeed.symbols import Symbol
from cryptofeed.types import OrderBook, Trade, Ticker, Candle
from cryptofeed.util.snapshots import SnapshotSync
from cryptofeed.util.time import timedelta_str_to_sec


LOG = logging.getLogger(__name__)


class Gate(SnapshotSync, Feed):
    id = GATE
    provides_sequence_number = True
    validates_sequence_number = True
    MAX_STALE_SNAPSHOTS = 3
    SNAPSHOT_DEPTH = 100
    OBU_DEPTHS = (50, 400)
    websocket_endpoints = [WebsocketEndpoint('wss://api.gateio.ws/ws/v4/', options={'compression': None})]
    rest_endpoints = [RestEndpoint('https://api.gateio.ws', routes=Routes('/api/v4/spot/currency_pairs', l2book='/api/v4/spot/order_book?currency_pair={}&limit={}&with_id=true'))]

    candle_interval_map = {'10s': '10s', '1m': '1m', '5m': '5m', '15m': '15m', '30m': '30m', '1h': '1h', '4h': '4h', '8h': '8h', '1d': '1d', '3d': '3d', '1w': '7d'}
    valid_candle_intervals = set(candle_interval_map)
    websocket_channels = {
        L2_BOOK: 'spot.order_book_update',
        TRADES: 'spot.trades',
        TICKER: 'spot.tickers',
        CANDLES: 'spot.candlesticks'
    }

    @classmethod
    def _parse_symbol_data(cls, data: dict) -> Tuple[Dict, Dict]:
        ret = {}
        info = {'instrument_type': {}}

        for entry in data:
            if entry["trade_status"] != "tradable":
                continue
            s = Symbol(entry['base'], entry['quote'])
            ret[s.normalized] = entry['id']
            info['instrument_type'][s.normalized] = s.type
        return ret, info


    def __init__(self, obu_depth=None, **kwargs):
        """
        obu_depth: int or None
            50 or 400: keep the L2 book from the spot.obu channel at that many levels a side. Its first push on
            each subscription is the whole book, so no REST snapshot is requested; a gap in its update ids restarts
            the connection, and the resubscription pushes each book whole again. None (the default) keeps
            spot.order_book_update, started from a REST snapshot.
        """
        if obu_depth is not None and obu_depth not in self.OBU_DEPTHS:
            raise ValueError(f"obu_depth must be one of {self.OBU_DEPTHS} or None, not {obu_depth}")
        self.obu_depth = obu_depth
        super().__init__(**kwargs)
        self._sync_init()

    def _reset(self):
        self._cancel_syncs()
        self._l2_book = {}
        self.last_update_id = {}
        self.forced = defaultdict(bool)
        self.stale_snapshots = defaultdict(int)
        self._open_candles = {}

    async def _ticker(self, msg: dict, timestamp: float):
        """
        {
            'time': 1618876417,
            'channel': 'spot.tickers',
            'event': 'update',
            'result': {
                'currency_pair': 'BTC_USDT',
                'last': '55636.45',
                'lowest_ask': '55634.06',
                'highest_bid': '55634.05',
                'change_percentage': '-0.7634',
                'base_volume': '1138.9062880772',
                'quote_volume': '63844439.342660318028',
                'high_24h': '63736.81',
                'low_24h': '50986.18'
            }
        }
        """
        t = Ticker(
            self.id,
            self.exchange_symbol_to_std_symbol(msg['result']['currency_pair']),
            Decimal(msg['result']['highest_bid']),
            Decimal(msg['result']['lowest_ask']),
            float(msg['time']),
            raw=msg
        )
        await self.callback(TICKER, t, timestamp)

    async def _trades(self, msg: dict, timestamp: float):
        """
        {
            "time": 1606292218,
            "channel": "spot.trades",
            "event": "update",
            "result": {
                "id": 309143071,
                "create_time": 1606292218,
                "create_time_ms": "1606292218213.4578",
                "side": "sell",
                "currency_pair": "GT_USDT",
                "amount": "16.4700000000",
                "price": "0.4705000000"
            }
        }
        """
        t = Trade(
            self.id,
            self.exchange_symbol_to_std_symbol(msg['result']['currency_pair']),
            SELL if msg['result']['side'] == 'sell' else BUY,
            Decimal(msg['result']['amount']),
            Decimal(msg['result']['price']),
            float(msg['result']['create_time_ms']) / 1000,
            id=str(msg['result']['id']),
            raw=msg
        )
        await self.callback(TRADES, t, timestamp)

    def _snapshot_url(self, symbol: str) -> str:
        return self.rest_endpoints[0].route('l2book', self.sandbox).format(symbol, self.SNAPSHOT_DEPTH)

    def _book_subscription(self, symbol: str) -> list:
        if self.obu_depth:
            return [f'ob.{symbol}.{self.obu_depth}']
        return [symbol, '100ms']

    def _parse_snapshot(self, symbol: str, data) -> OrderBook:
        """
        {
            "id": 2679059670,
            "current": 1623898993123,   ms timestamp the snapshot was generated
            "update": 1623898993121,    ms timestamp of the book's last change
            "asks": [[price, amount], [...], ...],
            "bids": [[price, amount], [...], ...]
        }
        """
        data = json.loads(data, parse_float=Decimal)
        book = OrderBook(self.id, symbol, max_depth=self.max_depth)
        book.book.bids = {Decimal(price): Decimal(amount) for price, amount in data['bids']}
        book.book.asks = {Decimal(price): Decimal(amount) for price, amount in data['asks']}
        book.sequence_number = data['id']
        book.timestamp = float(data['current']) / 1000
        book.raw = data
        return book

    def _covered(self, sequence: int, msg: dict) -> bool:
        return msg['result']['u'] <= sequence

    def _bridges(self, sequence: int, msg: dict) -> bool:
        return msg['result'].get('full') or msg['result']['U'] <= sequence + 1 <= msg['result']['u']

    def _start_book(self, std_pair: str, book: OrderBook):
        self._l2_book[std_pair] = book
        self.last_update_id[std_pair] = book.sequence_number
        # spot.obu's whole-book push is exact at its id, so its next update must follow it with no overlap
        self.forced[std_pair] = bool(self.obu_depth)

    async def _apply_buffered(self, pair: str, msg: dict, timestamp: float, conn):
        await self._process_l2_book(msg, timestamp, conn)

    def _check_update_id(self, pair: str, msg: dict) -> Tuple[bool, bool]:
        skip_update = False
        forced = not self.forced[pair]

        if forced and msg['u'] <= self.last_update_id[pair]:
            skip_update = True
        elif forced and msg['U'] <= self.last_update_id[pair] + 1 <= msg['u']:
            self.last_update_id[pair] = msg['u']
            self.forced[pair] = True
            self.stale_snapshots.pop(pair, None)
        elif not forced and self.last_update_id[pair] + 1 == msg['U']:
            self.last_update_id[pair] = msg['u']
        elif forced:
            self.stale_snapshots[pair] += 1
            if self.stale_snapshots[pair] > self.MAX_STALE_SNAPSHOTS:
                raise MissingSequenceNumber(f'{self.id}: {pair} snapshot is still behind the update stream after {self.MAX_STALE_SNAPSHOTS} attempts')
            LOG.warning('%s: %s snapshot (%d) is behind the update stream (%d-%d), snapshotting again', self.id, pair, self.last_update_id[pair], msg['U'], msg['u'])

            self._l2_book.pop(pair, None)
            self.last_update_id.pop(pair, None)
            self.forced[pair] = False
            skip_update = True
        else:
            raise MissingSequenceNumber(f"{self.id}: sequence number failure, resetting")

        return skip_update

    async def _process_l2_book(self, msg: dict, timestamp: float, conn=None):
        """
        {
            'time': 1618961347,
            'channel': 'spot.order_book_update',
            'event': 'update',
            'result': {
                't': 1618961347345,   ms timestamp
                'full': True,         only on a full depth push, which replaces the book
                'l': '100',           depth level
                'e': 'depthUpdate',   ignore
                'E': 1618961347,      deprecated timestamp
                's': 'BTC_USDT',      symbol
                'U': 2679731734,      start of update seq no
                'u': 2679731743,      end of update seq no
                'b': [['56444.4', '0.01'], ['56080.11', '0']],
                'a': [['56447.57', '0.1252'], ['56448.44', '0'], ['56467.28', '0'], ['56470.74', '0']]
            }
        }
        """
        pair = msg['result']['s'].split('.')[1] if self.obu_depth else msg['result']['s']
        symbol = self.exchange_symbol_to_std_symbol(pair)
        if symbol not in self._l2_book and not (self.obu_depth and msg['result'].get('full')):
            if not self.obu_depth:
                self._buffer_update(pair, symbol, msg, conn, timestamp)
            # on spot.obu the book's whole push comes with its (re)subscription
            return

        ts = msg['result']['t'] / 1000
        if msg['result'].get('full'):
            book = OrderBook(self.id, symbol, max_depth=self.max_depth)
            book.book.bids = {Decimal(price): Decimal(amount) for price, amount in msg['result'].get('b', [])}
            book.book.asks = {Decimal(price): Decimal(amount) for price, amount in msg['result'].get('a', [])}
            book.sequence_number = msg['result']['u']
            self._start_book(symbol, book)
            await self.book_callback(L2_BOOK, book, timestamp, timestamp=ts, raw=msg, sequence_number=book.sequence_number)
            return

        skip_update = self._check_update_id(symbol, msg['result'])
        if skip_update:
            return

        delta = {BID: [], ASK: []}

        for s, side in (('b', BID), ('a', ASK)):
            # spot.obu leaves out a side with no change, and pushes some updates with neither
            for update in msg['result'].get(s, []):
                price = Decimal(update[0])
                amount = Decimal(update[1])

                if amount == 0:
                    if price in self._l2_book[symbol].book[side]:
                        del self._l2_book[symbol].book[side][price]
                        delta[side].append((price, amount))
                else:
                    self._l2_book[symbol].book[side][price] = amount
                    delta[side].append((price, amount))

        await self.book_callback(L2_BOOK, self._l2_book[symbol], timestamp, delta=delta, timestamp=ts, raw=msg)

    async def _candle(self, candle: Candle, timestamp: float):
        key = (candle.symbol, candle.interval)
        candles = [candle]
        held = self._open_candles.get(key)

        if held is not None and held.start < candle.start:
            del self._open_candles[key]
            candles.append(Candle(held.exchange, held.symbol, held.start, held.stop, held.interval, held.trades, held.open, held.close, held.high, held.low, held.volume, True, held.timestamp, raw=held.raw))

        for c in self.candle_watermark.live(candles):
            held = self._open_candles.get(key)

            if c.closed:
                if held is not None and held.start == c.start:
                    del self._open_candles[key]
            elif held is None or held.start <= c.start:
                self._open_candles[key] = c

            if c.closed or not self.candle_closed_only:
                await self.callback(CANDLES, c, timestamp)

    async def _candles(self, msg: dict, timestamp: float):
        """
        {
            'time': 1619092863,
            'channel': 'spot.candlesticks',
            'event': 'update',
            'result': {
                't': '1619092860',
                'v': '1154.64627',
                'c': '54992.64',
                'h': '54992.64',
                'l': '54976.29',
                'o': '54976.29',
                'n': '1m_BTC_USDT',
                'a': '0.02099',
                'w': False - window closed
            }
        }
        """
        interval, symbol = msg['result']['n'].split('_', 1)
        interval = self.normalize_candle_interval[interval]
        c = Candle(
            self.id,
            self.exchange_symbol_to_std_symbol(symbol),
            float(msg['result']['t']),
            float(msg['result']['t']) + timedelta_str_to_sec(interval) - 0.1,
            interval,
            None,
            Decimal(msg['result']['o']),
            Decimal(msg['result']['c']),
            Decimal(msg['result']['h']),
            Decimal(msg['result']['l']),
            Decimal(msg['result']['a']),
            bool(msg['result'].get('w')),
            float(msg['time']),
            raw=msg
        )
        await self._candle(c, timestamp)

    async def message_handler(self, msg: str, conn, timestamp: float):
        msg = json.loads(msg, parse_float=Decimal)
        if self._ready:
            await self._install_snapshots(conn)
        await self._handle(msg, conn, timestamp)
        if self._syncing:
            await asyncio.sleep(0)

    async def _handle(self, msg: dict, conn, timestamp: float):
        if "error" in msg:
            if msg['error'] is None:
                pass
            else:
                LOG.warning("%s: Error received from exchange - %s", self.id, msg)
        if msg['event'] == 'subscribe':
            return
        elif 'channel' in msg:
            _, channel = msg['channel'].split('.')
            if channel == 'tickers':
                await self._ticker(msg, timestamp)
            elif channel == 'trades':
                await self._trades(msg, timestamp)
            elif channel in ('order_book_update', 'obu'):
                await self._process_l2_book(msg, timestamp, conn)
            elif channel == 'candlesticks':
                await self._candles(msg, timestamp)
            else:
                LOG.warning("%s: Unhandled message type %s", self.id, msg)
        else:
            LOG.warning("%s: Invalid message type %s", self.id, msg)

    async def subscribe(self, conn: AsyncConnection):
        self._reset()
        for chan in self.subscription:
            symbols = self.subscription[chan]
            nchan = self.exchange_channel_to_std(chan)
            if nchan in {L2_BOOK, CANDLES}:
                for symbol in symbols:
                    await conn.write(json.dumps(
                        {
                            "time": int(time.time()),
                            "channel": 'spot.obu' if nchan == L2_BOOK and self.obu_depth else chan,
                            "event": 'subscribe',
                            "payload": self._book_subscription(symbol) if nchan == L2_BOOK else [self.candle_interval_map[self.candle_interval], symbol],
                        }
                    ))
            else:
                await conn.write(json.dumps(
                    {
                        "time": int(time.time()),
                        "channel": chan,
                        "event": 'subscribe',
                        "payload": symbols,
                    }
                ))
