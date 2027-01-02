'''
Copyright (C) 2017-2026 Bryant Moscon - bmoscon@gmail.com

Please see the LICENSE file for the terms and conditions
associated with this software.
'''
from collections import defaultdict
from cryptofeed.symbols import Symbol, Symbols
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Dict, Tuple

from cryptofeed import _json as json

from cryptofeed.connection import AsyncConnection, RestEndpoint, Routes, WebsocketEndpoint
from cryptofeed.defines import BID, ASK, BUY, CANDLES, PHEMEX, L2_BOOK, SELL, SPOT, TRADES, PERPETUAL
from cryptofeed.feed import Feed
from cryptofeed.types import OrderBook, Trade, Candle

LOG = logging.getLogger(__name__)


class Phemex(Feed):
    id = PHEMEX
    keepalive_interval = 5.0
    PING_ID = 2

    async def keepalive(self, conn: AsyncConnection):
        await conn.write(json.dumps({'id': self.PING_ID, 'method': 'server.ping', 'params': []}))

    websocket_endpoints = [WebsocketEndpoint('wss://ws.phemex.com', sandbox='wss://testnet-api.phemex.com/ws', limit=20)]
    rest_endpoints = [RestEndpoint('https://api.phemex.com', routes=Routes('/exchange/public/cfg/v2/products'))]
    price_scale = {}
    api_version = {}
    candle_interval_map = {'1m': 60, '5m': 300, '15m': 900, '30m': 1800, '1h': 3600, '4h': 14400, '1d': 86400, '1w': 604800, '1M': 2592000, '1Q': 7776000, '1Y': 31104000}
    valid_candle_intervals = tuple(candle_interval_map)

    websocket_channels = {
        L2_BOOK: 'orderbook.subscribe',
        TRADES: 'trade.subscribe',
        CANDLES: 'kline.subscribe',
    }
    v2_websocket_channels = {
        L2_BOOK: 'orderbook_p.subscribe',
        TRADES: 'trade_p.subscribe',
        CANDLES: 'kline_p.subscribe',
    }

    @classmethod
    def timestamp_normalize(cls, ts: float) -> float:
        return ts / 1_000_000_000.0

    @classmethod
    def _parse_symbol_data(cls, data: dict) -> Tuple[Dict, Dict]:
        ret = {}
        info = defaultdict(dict)
        value_scales = {currency['currency']: 10 ** currency['valueScale'] for currency in data['data']['currencies']}

        for entry in data['data']['products']:
            if entry['status'] != 'Listed':
                continue
            stype = entry['type'].lower()
            if "perpetual" in stype:    # can be "perpetualv2" or "perpetualpilot"
                stype = PERPETUAL
            base, quote = entry['displaySymbol'].split("/")
            s = Symbol(base.strip(), quote.strip(), type=stype)
            ret[s.normalized] = entry['symbol']
            # spot carries the tick with its currency attached, like '0.01 USDT'
            info['tick_size'][s.normalized] = entry['tickSize'] if 'tickSize' in entry else Decimal(entry['quoteTickSize'].split()[0])
            info['instrument_type'][s.normalized] = stype

            if stype == PERPETUAL and 'priceScale' not in entry:
                info['api_version'][s.normalized] = 2
            else:
                info['api_version'][s.normalized] = 1
                info['price_scale'][s.normalized] = 10 ** entry.get('priceScale', 8)
                # for spot - sizes, trade amounts and candle volumes are scaled by valueScale
                info['size_scale'][s.normalized] = value_scales[entry['baseCurrency']] if stype == SPOT else 1
        return ret, info

    def _apply_symbol_mapping(self):
        super()._apply_symbol_mapping()
        info = Symbols.get(self.id)[1]
        self.price_scale = {symbol: int(scale) for symbol, scale in info.get('price_scale', {}).items()}
        self.size_scale = {symbol: int(scale) for symbol, scale in info.get('size_scale', {}).items()}
        self.api_version = {symbol: int(version) for symbol, version in info.get('api_version', {}).items()}

    def _subscription_resolved(self):
        # Phemex only allows 5 connections, with 20 subscriptions per connection, check we arent over the limit
        if sum(map(len, self.subscription.values())) > 100:
            raise ValueError(f"{self.id} only allows a maximum of 100 symbol/channel subscriptions")

    def __reset(self, conn: AsyncConnection):
        if self.std_channel_to_exchange(L2_BOOK) in conn.subscription:
            for pair in conn.subscription[self.std_channel_to_exchange(L2_BOOK)]:
                std_pair = self.exchange_symbol_to_std_symbol(pair)

                if std_pair in self._l2_book:
                    del self._l2_book[std_pair]

    async def _l2_update(self, symbol: str, levels: dict, snapshot: bool, ts: float, timestamp: float):
        if snapshot:
            delta = None
            self._l2_book[symbol] = OrderBook(
                self.id,
                symbol,
                max_depth=self.max_depth,
                bids={price: amount for price, amount in levels[BID] if amount},
                asks={price: amount for price, amount in levels[ASK] if amount},
            )
        else:
            if symbol not in self._l2_book:
                return
            delta = {BID: [], ASK: []}
            book = self._l2_book[symbol].book
            for side in (ASK, BID):
                for price, amount in levels[side]:
                    if amount == 0:
                        # for some unknown reason deletes can be repeated in book updates
                        if price in book[side]:
                            del book[side][price]
                            delta[side].append((price, 0))
                    else:
                        book[side][price] = amount
                        delta[side].append((price, amount))

        await self.book_callback(L2_BOOK, self._l2_book[symbol], timestamp, timestamp=ts, delta=delta)

    async def _book(self, msg: dict, timestamp: float):
        """
        v1 - prices are integers scaled by priceScale, sizes are contracts (inverse) or scaled base
        quantities (spot)

        {
            'book': {
                'asks': [],
                'bids': [
                    [345475000, 14340]
                ]
            },
            'depth': 30,
            'sequence': 9047872983,
            'symbol': 'BTCUSD',
            'timestamp': 1625329629283990943,
            'type': 'incremental'
        }
        """
        symbol = self.exchange_symbol_to_std_symbol(msg['symbol'])
        scale = Decimal(self.price_scale[symbol])
        size_scale = Decimal(self.size_scale[symbol])
        levels = {BID: [], ASK: []}
        for key, side in (('asks', ASK), ('bids', BID)):
            levels[side] = [(Decimal(price) / scale, Decimal(amount) / size_scale) for price, amount in msg['book'][key]]

        await self._l2_update(symbol, levels, msg['type'] == 'snapshot', self.timestamp_normalize(msg['timestamp']), timestamp)

    async def _book_p(self, msg: dict, timestamp: float):
        """
        v2 - prices and sizes are decimal strings, no scaling. A size of 0 is a delete, as in v1

        {
            'depth': 30,
            'dts': 1786993351156470977,
            'mts': 1786993351155679251,
            'orderbook_p': {
                'asks': [['64276.6', '0'], ['64280', '0.093']],
                'bids': [['64270.6', '0.233']]
            },
            'sequence': 12903876710,
            'symbol': 'BTCUSDC',
            'timestamp': 1786993351151333998,
            'type': 'incremental'
        }
        """
        symbol = self.exchange_symbol_to_std_symbol(msg['symbol'])
        levels = {BID: [], ASK: []}
        for key, side in (('asks', ASK), ('bids', BID)):
            levels[side] = [(Decimal(price), Decimal(amount)) for price, amount in msg['orderbook_p'][key]]

        await self._l2_update(symbol, levels, msg['type'] == 'snapshot', self.timestamp_normalize(msg['timestamp']), timestamp)

    async def _trades(self, msg: dict, symbol: str, trades: list, timestamp: float):
        if msg.get('type') == 'snapshot':
            trades = self.trade_watermark.batch(trades, symbol=symbol)
        else:
            trades = self.trade_watermark.live(trades)
        for t in trades:
            await self.callback(TRADES, t, timestamp)

    async def _trade(self, msg: dict, timestamp: float):
        """
        {
            'sequence': 9047166781,
            'symbol': 'BTCUSD',
            'trades': [
                [1625326381255067545, 'Buy', 345890000, 323]
            ],
            'type': 'incremental'
        }
        """
        symbol = self.exchange_symbol_to_std_symbol(msg['symbol'])
        scale = Decimal(self.price_scale[symbol])
        size_scale = Decimal(self.size_scale[symbol])
        trades = [
            Trade(
                self.id,
                symbol,
                BUY if side == 'Buy' else SELL,
                Decimal(amount) / size_scale,
                Decimal(price) / scale,
                self.timestamp_normalize(ts),
                raw=msg
            )
            for ts, side, price, amount in reversed(msg['trades'])
        ]
        await self._trades(msg, symbol, trades, timestamp)

    async def _trade_p(self, msg: dict, timestamp: float):
        """
        {
            'dts': 1786993352252547133,
            'mts': 1786993352250748663,
            'sequence': 66288983930,
            'symbol': 'BTCUSDT',
            'trades_p': [
                [1786993352243530151, 'Sell', '64320.1', '0.006']
            ],
            'type': 'incremental'
        }
        """
        symbol = self.exchange_symbol_to_std_symbol(msg['symbol'])
        trades = [
            Trade(
                self.id,
                symbol,
                BUY if side == 'Buy' else SELL,
                Decimal(amount),
                Decimal(price),
                self.timestamp_normalize(ts),
                raw=msg
            )
            for ts, side, price, amount in reversed(msg['trades_p'])
        ]
        await self._trades(msg, symbol, trades, timestamp)

    async def _candles(self, msg: dict, symbol: str, candles: list, timestamp: float):
        if msg.get('type') == 'snapshot':
            candles = self.candle_watermark.batch(candles, symbol=symbol, interval=self.candle_interval)
        else:
            candles = self.candle_watermark.live(candles)
        for c in candles:
            if c.closed or not self.candle_closed_only:
                await self.callback(CANDLES, c, timestamp)

    def _candle_stop(self, start: int) -> int:
        months = {'1M': 1, '1Q': 3, '1Y': 12}.get(self.candle_interval)
        if months is None:
            return start + self.candle_interval_map[self.candle_interval]
        # monthly, quarterly and yearly bars follow the calendar in UTC
        opened = datetime.fromtimestamp(start, tz=timezone.utc)
        years, month = divmod(opened.month - 1 + months, 12)
        return int(opened.replace(year=opened.year + years, month=month + 1).timestamp())

    async def _candle(self, msg: dict, timestamp: float):
        """
        {
            'kline': [
                [1625332980, 60, 346285000, 346300000, 346390000, 346300000, 346390000, 49917, 144121225]
            ],
            'sequence': 9048385626,
            'symbol': 'BTCUSD',
            'type': 'incremental'
        }
        """
        symbol = self.exchange_symbol_to_std_symbol(msg['symbol'])
        scale = Decimal(self.price_scale[symbol])
        size_scale = Decimal(self.size_scale[symbol])
        newest = max((entry[0] for entry in msg['kline']), default=None)

        candles = []
        for entry in msg['kline']:
            ts, _, _, open, high, low, close, volume, _ = entry
            candles.append(Candle(
                self.id,
                symbol,
                ts,
                self._candle_stop(ts),
                self.candle_interval,
                None,
                Decimal(open) / scale,
                Decimal(close) / scale,
                Decimal(high) / scale,
                Decimal(low) / scale,
                Decimal(volume) / size_scale,
                ts < newest,
                None
            ))
        await self._candles(msg, symbol, candles, timestamp)

    async def _candle_p(self, msg: dict, timestamp: float):
        """
        {
            'dts': 1786993345047502771,
            'kline_p': [
                [1786993320, 60, '64341.6', '64340', '64340', '64320.1', '64320.1', '0.926', '59569.074']
            ],
            'mts': 1786993345045242907,
            'sequence': 66288980129,
            'symbol': 'BTCUSDT',
            'type': 'incremental'
        }
        """
        symbol = self.exchange_symbol_to_std_symbol(msg['symbol'])
        newest = max((entry[0] for entry in msg['kline_p']), default=None)

        candles = []
        for entry in msg['kline_p']:
            ts, _, _, open, high, low, close, volume, _ = entry
            candles.append(Candle(
                self.id,
                symbol,
                ts,
                self._candle_stop(ts),
                self.candle_interval,
                None,
                Decimal(open),
                Decimal(close),
                Decimal(high),
                Decimal(low),
                Decimal(volume),
                ts < newest,
                None
            ))
        await self._candles(msg, symbol, candles, timestamp)

    async def message_handler(self, msg: str, conn: AsyncConnection, timestamp: float):
        msg = json.loads(msg, parse_float=Decimal)

        if msg.get('id') == self.PING_ID and not msg.get('error'):
            # {'error': None, 'id': PING_ID, 'result': {'status': 'success'}}
            return
        elif 'id' in msg and msg['id'] == 1 and not msg['error']:
            pass
        elif 'book' in msg:
            await self._book(msg, timestamp)
        elif 'orderbook_p' in msg:
            await self._book_p(msg, timestamp)
        elif 'trades' in msg:
            await self._trade(msg, timestamp)
        elif 'trades_p' in msg:
            await self._trade_p(msg, timestamp)
        elif 'kline' in msg:
            await self._candle(msg, timestamp)
        elif 'kline_p' in msg:
            await self._candle_p(msg, timestamp)
        elif 'result' in msg:
            if 'error' in msg and msg['error'] is not None:
                LOG.warning("%s: Error from exchange %s", conn.uuid, msg)
                return
            else:
                LOG.warning("%s: Unhandled 'result' message: %s", conn.uuid, msg)
        else:
            LOG.warning("%s: Invalid message type %s", conn.uuid, msg)

    def _method(self, channel: str, symbol: str) -> str:
        std_channel = self.exchange_channel_to_std(channel)
        if self.api_version.get(self.exchange_symbol_to_std_symbol(symbol)) == 2:
            return self.v2_websocket_channels[std_channel]
        return channel

    async def subscribe(self, conn: AsyncConnection):
        self.__reset(conn)

        for chan, symbols in conn.subscription.items():
            for sym in symbols:
                msg = {"id": 1, "method": self._method(chan, sym), "params": [sym]}
                if self.exchange_channel_to_std(chan) == CANDLES:
                    msg['params'] = [sym, self.candle_interval_map[self.candle_interval]]
                LOG.debug(f"{conn.uuid}: Sending subscribe request to public channel: {msg}")
                await conn.write(json.dumps(msg))
