'''
Copyright (C) 2017-2026 Bryant Moscon - bmoscon@gmail.com

Please see the LICENSE file for the terms and conditions
associated with this software.
'''
from collections import defaultdict
from cryptofeed.symbols import Symbol, str_to_symbol
import logging
from decimal import Decimal
from typing import Dict, List, Tuple, Union
from datetime import datetime as dt

from cryptofeed import _json as json

from cryptofeed.connection import AsyncConnection, RestEndpoint, Routes, WebsocketEndpoint, WSAsyncConn
from cryptofeed.defines import BID, ASK, BUY, BYBIT, CANDLES, FUNDING, L2_BOOK, LIQUIDATIONS, SELL, TRADES, OPEN_INTEREST, INDEX, FUTURES, PERPETUAL, SPOT, TICKER
from cryptofeed.feed import Feed
from cryptofeed.types import OrderBook, Trade, Index, OpenInterest, Funding, Candle, Liquidation, Ticker

LOG = logging.getLogger(__name__)


DERIVATIVE_TYPES = (FUTURES, PERPETUAL)


def _is_linear(symbol) -> bool:
    """A linear contract settles in the quote currency - USDT or USDC on Bybit."""
    return symbol.type in DERIVATIVE_TYPES and symbol.quote != 'USD'


def _is_inverse(symbol) -> bool:
    """An inverse contract is coin-margined and quoted in USD: BTCUSD, not BTCUSDT."""
    return symbol.type in DERIVATIVE_TYPES and symbol.quote == 'USD'


class Bybit(Feed):
    id = BYBIT
    provides_sequence_number = True
    websocket_channels = {
        L2_BOOK: '',  # Assigned in self.subscribe
        TRADES: 'publicTrade',
        INDEX: 'index',
        OPEN_INTEREST: 'open_interest',
        FUNDING: 'funding',
        CANDLES: 'kline',
        LIQUIDATIONS: 'allLiquidation',
        TICKER: 'tickers'
    }

    _derivative_channels = (websocket_channels[L2_BOOK], websocket_channels[TRADES], websocket_channels[INDEX],
                            websocket_channels[OPEN_INTEREST], websocket_channels[FUNDING],
                            websocket_channels[CANDLES], websocket_channels[LIQUIDATIONS], websocket_channels[TICKER])
    websocket_endpoints = [
        WebsocketEndpoint('wss://stream.bybit.com/v5/public/linear', instrument_filter=_is_linear, channel_filter=_derivative_channels, sandbox='wss://stream-testnet.bybit.com/v5/public/linear', options={'compression': None}),
        WebsocketEndpoint('wss://stream.bybit.com/v5/public/inverse', instrument_filter=_is_inverse, channel_filter=_derivative_channels, sandbox='wss://stream-testnet.bybit.com/v5/public/inverse', options={'compression': None}),
        # note the trailing comma - ('TYPE', (SPOT)) is a substring test against the string 'spot'
        WebsocketEndpoint('wss://stream.bybit.com/v5/public/spot', instrument_filter=('TYPE', (SPOT,)), channel_filter=(websocket_channels[L2_BOOK], websocket_channels[TRADES], websocket_channels[CANDLES], websocket_channels[TICKER]), sandbox='wss://stream-testnet.bybit.com/v5/public/spot', options={'compression': None}),
    ]
    rest_endpoints = [
        RestEndpoint('https://api.bybit.com', routes=Routes(['/v5/market/instruments-info?&category=linear&status=Trading&limit=1000', '/v5/market/instruments-info?&category=inverse&status=Trading&limit=1000', '/v5/market/instruments-info?&category=spot&status=Trading&limit=1000']))
    ]
    valid_candle_intervals = {'1m', '3m', '5m', '15m', '30m', '1h', '2h', '4h', '6h', '1d', '1w', '1M'}
    candle_interval_map = {'1m': '1', '3m': '3', '5m': '5', '15m': '15', '30m': '30', '1h': '60', '2h': '120', '4h': '240', '6h': '360', '1d': 'D', '1w': 'W', '1M': 'M'}

    # a public connection may not have more than 21,000 characters of "args"
    # (https://bybit-exchange.github.io/docs/v5/ws/connect). connect() splits larger subscriptions
    max_args_chars = 21000

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._candle_pending = set()
        # Bybit sends delta updates for futures, which might not include some values if they haven't changed.
        # https://bybit-exchange.github.io/docs/v5/websocket/public/ticker
        # The merged state of each connection's symbols: conn.uuid -> symbol -> fields
        self.tickers = {}
        # conn.uuid -> req_id -> args of the subscribe requests not yet answered, so a refusal names its topics
        self._req_args = {}

    @classmethod
    def timestamp_normalize(cls, ts: Union[int, str, dt]) -> float:
        if isinstance(ts, int):
            return ts / 1000.0
        if isinstance(ts, str):
            ts = dt.fromisoformat(ts)
        return ts.timestamp()

    def _apply_symbol_mapping(self):
        super()._apply_symbol_mapping()
        self._spot_symbols = {venue.replace('/', ''): std for venue, std in self.exchange_symbol_mapping.items() if '/' in venue}

    def _std_symbol(self, symbol: str, market: str) -> str:
        self._ensure_symbol_mapping()
        return self._spot_symbols[symbol] if market == 'spot' else self.exchange_symbol_to_std_symbol(symbol)

    @classmethod
    def _parse_symbol_data(cls, data: dict) -> Tuple[Dict, Dict]:
        ret = {}
        info = defaultdict(dict)

        for msg in data:
            if isinstance(msg['result'], dict):
                for symbol in msg['result']['list']:
                    contract_type = symbol.get('contractType')
                    if not contract_type:
                        stype = SPOT
                    elif contract_type in ('LinearPerpetual', 'InversePerpetual'):
                        stype = PERPETUAL
                    elif contract_type in ('LinearFutures', 'InverseFutures'):
                        stype = FUTURES
                    else:
                        cls.unsupported_category('contractType', contract_type)
                        continue

                    base = symbol['baseCoin']
                    quote = symbol['quoteCoin']

                    expiry = None

                    if stype is FUTURES:
                        if '-' in symbol['symbol']:
                            # linear futures carry the date in the symbol: BTCUSDT-14AUG26
                            expiry = symbol['symbol'].split('-')[-1]
                        elif symbol.get('deliveryTime', '0') != '0':
                            # inverse futures do not (BTCUSDU26), so take the delivery timestamp.
                            # Without this they reached Symbol() with no expiry and it raised.
                            expiry = int(symbol['deliveryTime']) / 1000

                    s = Symbol(base, quote, type=stype, expiry_date=expiry)

                    # Bybit spot and USDT perps share the same symbol name, so
                    # here it is formed using the base and quote coins, separated
                    # by a slash. This is consistent with the UI.
                    # https://bybit-exchange.github.io/docs/v5/enum#symbol
                    if stype == SPOT:
                        ret[s.normalized] = f'{base}/{quote}'
                    elif stype == PERPETUAL and symbol['symbol'].endswith('PERP'):
                        ret[s.normalized] = symbol['symbol']
                    elif stype == PERPETUAL:
                        ret[s.normalized] = f'{base}{quote}'
                    elif stype == FUTURES:
                        ret[s.normalized] = symbol['symbol']

                    info['tick_size'][s.normalized] = Decimal(symbol['priceFilter']['tickSize'])
                    info['instrument_type'][s.normalized] = stype

        return ret, info

    def __reset(self, conn: AsyncConnection):
        if self.std_channel_to_exchange(L2_BOOK) in conn.subscription:
            for pair in conn.subscription[self.std_channel_to_exchange(L2_BOOK)]:
                std_pair = self.exchange_symbol_to_std_symbol(pair)

                if std_pair in self._l2_book:
                    del self._l2_book[std_pair]

        self.tickers.pop(conn.uuid, None)

    async def _candle(self, msg: dict, timestamp: float, market: str):
        """
        {
            "topic": "kline.5.BTCPERP",
            "data": [
                {
                    "start": 1671187800000,
                    "end": 1671188099999,
                    "interval": "5",
                    "open": "16991",
                    "close": "16980.5",
                    "high": "16991",
                    "low": "16980.5",
                    "volume": "2.501",
                    "turnover": "42493.2305",
                    "confirm": false,
                    "timestamp": 1671187815755
                }
            ],
            "ts": 1671187815755,
            "type": "snapshot"
        }
        """
        symbol = self._std_symbol(msg['topic'].split(".")[-1], market)

        ts = int(msg['ts'])

        candles = [Candle(self.id,
                          symbol,
                          self.timestamp_normalize(entry['start']),
                          self.timestamp_normalize(entry['end']),
                          self.candle_interval,
                          None,
                          Decimal(entry['open']),
                          Decimal(entry['close']),
                          Decimal(entry['high']),
                          Decimal(entry['low']),
                          Decimal(entry['volume']),
                          entry['confirm'],
                          self.timestamp_normalize(ts),
                          raw=entry)
                   for entry in msg['data']]

        if symbol in self._candle_pending:
            self._candle_pending.discard(symbol)
            candles = self.candle_watermark.batch(candles, symbol=symbol, interval=self.candle_interval)
        else:
            candles = self.candle_watermark.live(candles)

        for c in candles:
            if c.closed or not self.candle_closed_only:
                await self.callback(CANDLES, c, timestamp)

    async def _liquidation(self, msg: dict, timestamp: float):
        '''
        {
            "topic": "allLiquidation.ROSEUSDT",
            "type": "snapshot",
            "ts": 1739502303204,
            "data": [
                {
                    "T": 1739502302929,
                    "s": "ROSEUSDT",
                    "S": "Sell",          # side of the liquidated position
                    "v": "20000",         # executed size
                    "p": "0.04499"        # bankruptcy price
                }
            ]
        }
        '''
        for entry in msg['data']:
            liq = Liquidation(
                self.id,
                self.exchange_symbol_to_std_symbol(entry['s']),
                SELL if entry['S'] == 'Buy' else BUY,
                Decimal(entry['v']),
                Decimal(entry['p']),
                None,
                None,
                self.timestamp_normalize(entry['T']),
                raw=entry
            )
            await self.callback(LIQUIDATIONS, liq, timestamp)

    async def message_handler(self, msg: str, conn, timestamp: float):

        msg = json.loads(msg, parse_float=Decimal)

        # Bybit spot and USDT perps share the same symbol name, so to help to distinguish spot pairs from USDT perps,
        # pick the market from the WebSocket address URL and pass it to the functions.
        # 'linear' - futures, perpetual, 'spot' - spot
        market = conn.address.split('/')[-1]
        if "success" in msg:
            args = self._req_args.get(conn.uuid, {}).pop(msg.get('req_id'), None)
            if msg['success']:
                if msg['op'] == 'subscribe':
                    # {"success": true, "ret_msg": "","op": "subscribe","conn_id": "cejreassvfrsfvb9v1a0-2m"}
                    LOG.debug("%s: Subscribed to channel.", conn.uuid)
                else:
                    LOG.warning("%s: Unhandled 'successs' message received", conn.uuid)
            elif args:
                LOG.error("%s: Error from exchange %s, topics of the refused request: %s", conn.uuid, msg, ', '.join(args))
            else:
                LOG.error("%s: Error from exchange %s", conn.uuid, msg)
        elif msg["topic"].startswith('publicTrade'):
            await self._trade(msg, timestamp, market)
        elif market == 'spot' and msg['topic'].startswith('orderbook.1.'):
            await self._spot_ticker(msg, timestamp)
        elif msg["topic"].startswith('orderbook'):
            await self._book(msg, timestamp, market)
        elif msg['topic'].startswith('kline'):
            await self._candle(msg, timestamp, market)
        elif msg['topic'].startswith('allLiquidation'):
            await self._liquidation(msg, timestamp)
        elif msg['topic'].startswith('tickers'):
            await self._ticker_open_interest_funding_index(msg, timestamp, conn, market)
        else:
            LOG.warning("%s: Unhandled message type %s", conn.uuid, msg)

    def connect(self):
        ret = []

        for conn, subscribe, handler in super().connect():
            ret.append((conn, subscribe, handler))
            if isinstance(conn, WSAsyncConn):
                conn.subscription, *rest = self._split_args(conn.subscription)
                ret.extend((WSAsyncConn(conn.address, self.id, subscription=sub, **conn.ws_kwargs), subscribe, handler) for sub in rest)

        return ret

    def _split_args(self, subscription: dict) -> List[dict]:
        per_pair = {}

        for chan, pairs in subscription.items():
            for pair in pairs:
                per_pair.setdefault(pair, {})[chan] = [pair]

        size = {pair: sum(len(arg) + 4 for args in self._subscribe_args(sub) for arg in args) for pair, sub in per_pair.items()}
        if sum(size.values()) <= self.max_args_chars:
            return [subscription]

        parts = [set()]
        used = 0

        for pair, chars in size.items():
            if parts[-1] and used + chars > self.max_args_chars:
                parts.append(set())
                used = 0
            parts[-1].add(pair)
            used += chars

        return [{chan: [pair for pair in pairs if pair in part] for chan, pairs in subscription.items() if not part.isdisjoint(pairs)} for part in parts]

    def _subscribe_args(self, subscription: dict) -> List[List[str]]:
        ticker_channels = {self.websocket_channels[c] for c in (TICKER, OPEN_INTEREST, FUNDING, INDEX)}
        requests = []
        tickers_pairs = set()
        for chan, pairs in subscription.items():
            if chan in ticker_channels:
                tickers_pairs.update(pairs)
        if tickers_pairs:
            args = [f"orderbook.1.{pair.replace('/', '')}" if '/' in pair else f"tickers.{pair}" for pair in sorted(tickers_pairs)]
            # spot rejects a subscribe request with more than 10 args
            requests.extend(args[start:start + 10] for start in range(0, len(args), 10))

        for chan, pairs in subscription.items():
            if chan in ticker_channels:
                continue
            std_chan = self.exchange_channel_to_std(chan)
            for pair in pairs:
                sym = str_to_symbol(self.exchange_symbol_to_std_symbol(pair))
                if sym.type == SPOT:
                    pair = pair.replace('/', '')

                if std_chan == CANDLES:
                    topic = f"{self.websocket_channels[CANDLES]}.{self.candle_interval_map[self.candle_interval]}.{pair}"
                elif std_chan == L2_BOOK:
                    topic = f"orderbook.200.{pair}"
                else:
                    topic = f"{chan}.{pair}"

                requests.append([topic])

        return requests

    async def subscribe(self, connection: AsyncConnection):
        self.__reset(connection)
        candles = self.websocket_channels[CANDLES]
        self._candle_pending.update(self.exchange_symbol_to_std_symbol(pair) for pair in connection.subscription.get(candles, []))
        sent = self._req_args[connection.uuid] = {}

        for req_id, args in enumerate(self._subscribe_args(connection.subscription), 1):
            sent[str(req_id)] = args
            await connection.write(json.dumps({"req_id": str(req_id), "op": "subscribe", "args": args}))

    async def _trade(self, msg: dict, timestamp: float, market: str):
        """
        {
        "topic": "publicTrade.BTCUSDT",
        "type": "snapshot",
        "ts": 1672304486868,
        "data": [
            {
                "T": 1672304486865,
                "s": "BTCUSDT",
                "S": "Buy",
                "v": "0.001",
                "p": "16578.50",
                "L": "PlusTick",
                "i": "20f43950-d8dd-5b31-9112-a178eb6023af",
                "BT": false}]}
        """
        data = msg['data']
        if isinstance(data, list):
            for trade in data:
                ts = int(trade['T']) if isinstance(trade['T'], str) else trade['T']

                t = Trade(
                    self.id,
                    self._std_symbol(trade['s'], market),
                    BUY if trade['S'] == 'Buy' else SELL,
                    Decimal(trade['v']),
                    Decimal(trade['p']),
                    self.timestamp_normalize(ts),
                    id=trade['i'],
                    raw=trade
                )
                await self.callback(TRADES, t, timestamp)

    async def _book(self, msg: dict, timestamp: float, market: str):
        '''
        {
            "topic": "orderbook.50.BTCUSDT",
            "type": "snapshot",
            "ts": 1672304484978,
            "data": {
                "s": "BTCUSDT",
                "b": [
                    ...,
                    [
                        "16493.50",
                        "0.006"
                    ],
                    [
                        "16493.00",
                        "0.100"
                    ]
                ],
                "a": [
                    [
                        "16611.00",
                        "0.029"
                    ],
                    [
                        "16612.00",
                        "0.213"
                    ],
                    ...,
                ],
            "u": 18521288,
            "seq": 7961638724
            }
            "cts": 1672304484976
        }
        '''
        pair = self._std_symbol(msg['topic'].split('.')[-1], market)
        update_type = msg['type']
        data = msg['data']
        delta = {BID: [], ASK: []}

        if update_type == 'snapshot':
            delta = None
            self._l2_book[pair] = OrderBook(self.id, pair, max_depth=self.max_depth)
        elif pair not in self._l2_book:
            return

        for key, update in data.items():
            side = BID if key == 'b' else ASK
            if key == 'a' or key == 'b':
                for price, size in update:
                    price = Decimal(price)
                    size = Decimal(size)
                    if delta is not None:
                        delta[side].append((price, size))

                    if size == 0:
                        if price in self._l2_book[pair].book[side]:
                            del self._l2_book[pair].book[side][price]
                    else:
                        self._l2_book[pair].book[side][price] = size

        await self.book_callback(L2_BOOK, self._l2_book[pair], timestamp, timestamp=self.timestamp_normalize(int(msg['ts'])), raw=msg, delta=delta, sequence_number=data.get('u'))

    async def _spot_ticker(self, msg: dict, timestamp: float):
        '''
        {
            "topic": "orderbook.1.BTCUSDT",
            "ts": 1672304484978,
            "type": "snapshot",
            "data": {
                "s": "BTCUSDT",
                "b": [["16493.50", "0.006"]],
                "a": [["16611.00", "0.029"]],
                "u": 18521288,
                "seq": 7961638724
            },
            "cts": 1672304484976
        }
        '''
        data = msg['data']
        if not data.get('b') or not data.get('a'):
            return

        t = Ticker(
            self.id,
            self._std_symbol(data['s'], 'spot'),
            Decimal(data['b'][0][0]),
            Decimal(data['a'][0][0]),
            self.timestamp_normalize(int(msg['ts'])),
            raw=msg
        )
        await self.callback(TICKER, t, timestamp)

    async def _ticker_open_interest_funding_index(self, msg: dict, timestamp: float, conn: AsyncConnection, market: str):
        '''
        {
            "topic": "tickers.BTCUSDT",
            "type": "snapshot",
            "data": {
                "symbol": "BTCUSDT",
                "tickDirection": "PlusTick",
                "price24hPcnt": "0.017103",
                "lastPrice": "17216.00",
                "prevPrice24h": "16926.50",
                "highPrice24h": "17281.50",
                "lowPrice24h": "16915.00",
                "prevPrice1h": "17238.00",
                "markPrice": "17217.33",
                "indexPrice": "17227.36",
                "openInterest": "68744.761",
                "openInterestValue": "1183601235.91",
                "turnover24h": "1570383121.943499",
                "volume24h": "91705.276",
                "nextFundingTime": "1673280000000",
                "fundingRate": "-0.000212",
                "bid1Price": "17215.50",
                "bid1Size": "84.489",
                "ask1Price": "17216.00",
                "ask1Size": "83.020"
            },
            "cs": 24987956059,
            "ts": 1673272861686
        }
        '''

        update_type = msg['type']
        update = msg['data']
        symbol = self._std_symbol(update['symbol'], market)
        pair = self.std_symbol_to_exchange_symbol(symbol)
        snapshot = update_type == 'snapshot'
        changed = update.keys()

        tickers = self.tickers.setdefault(conn.uuid, {})
        if snapshot or symbol not in tickers:
            tickers[symbol] = dict(update)
        else:
            tickers[symbol].update(update)

        update = dict(tickers[symbol])

        if self.websocket_channels[TICKER] in conn.subscription and pair in conn.subscription[self.websocket_channels[TICKER]] and (snapshot or not changed.isdisjoint(('bid1Price', 'bid1Size', 'ask1Price', 'ask1Size'))) and update.get('bid1Price') and update.get('ask1Price'):
            t = Ticker(
                self.id,
                symbol,
                Decimal(update['bid1Price']),
                Decimal(update['ask1Price']),
                self.timestamp_normalize(int(msg['ts'])),
                raw=update
            )
            await self.callback(TICKER, t, timestamp)

        if (self.websocket_channels[FUNDING] in conn.subscription and pair in conn.subscription[self.websocket_channels[FUNDING]] and (snapshot or not changed.isdisjoint(('markPrice', 'fundingRate', 'nextFundingTime'))) and 'markPrice' in update and update.get('fundingRate')):
            f = Funding(
                self.id,
                symbol,
                Decimal(update['markPrice']),
                Decimal(update['fundingRate']),
                self.timestamp_normalize(int(update['nextFundingTime'])) if update.get('nextFundingTime') else None,
                self.timestamp_normalize(int(msg['ts'])),
                None,
                raw=update
            )
            await self.callback(FUNDING, f, timestamp)

        if self.websocket_channels[OPEN_INTEREST] in conn.subscription and pair in conn.subscription[self.websocket_channels[OPEN_INTEREST]] and (snapshot or not changed.isdisjoint(('openInterest', 'singleOpenInterest'))) and 'openInterest' in update:
            o = OpenInterest(
                self.id,
                symbol,
                Decimal(update.get('singleOpenInterest') or update['openInterest']),
                self.timestamp_normalize(int(msg['ts'])),
                raw=update
            )

            await self.callback(OPEN_INTEREST, o, timestamp)

        if self.websocket_channels[INDEX] in conn.subscription and pair in conn.subscription[self.websocket_channels[INDEX]] and (snapshot or 'indexPrice' in changed) and 'indexPrice' in update:
            i = Index(
                self.id,
                symbol,
                Decimal(update['indexPrice']),
                self.timestamp_normalize(int(msg['ts'])),
                raw=update
            )

            await self.callback(INDEX, i, timestamp)
