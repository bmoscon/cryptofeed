'''
Copyright (C) 2017-2026 Bryant Moscon - bmoscon@gmail.com

Please see the LICENSE file for the terms and conditions
associated with this software.
'''
from collections import defaultdict
import asyncio
import logging
import re
from contextlib import suppress
from typing import Optional

import aiokafka.errors
from aiokafka import AIOKafkaProducer
from aiokafka.errors import InvalidTopicError, KafkaError, KafkaTimeoutError, MessageSizeTooLargeError, ProducerClosed, RecordListTooLargeError
from cryptofeed import _json as json

from cryptofeed.backends.backend import BackendBookCallback, BackendCallback, BackendQueue, PermanentWriteError


LOG = logging.getLogger(__name__)


QUEUE_KWARGS = ('max_depth', 'overflow', 'batch_max', 'batch_interval', 'retry', 'flush_deadline')
PERMANENT_ERRORS = (MessageSizeTooLargeError, RecordListTooLargeError, InvalidTopicError)
RETRIABLE_ERRORS = (KafkaTimeoutError, *dict.fromkeys(error for error in vars(aiokafka.errors).values() if isinstance(error, type) and issubclass(error, KafkaError) and error.retriable))
TOPIC_MAX_LENGTH = 249
LEGAL_TOPIC = re.compile(r'^[A-Za-z0-9._-]+$')


def illegal_topic(name: str) -> Optional[str]:
    """Why `name` can never be a Kafka topic, or None if it can be one."""
    if not name or len(name) > TOPIC_MAX_LENGTH:
        return f'a topic name is 1-{TOPIC_MAX_LENGTH} characters, this one is {len(name)}'
    if name in ('.', '..'):
        return "'.' and '..' are not legal topic names"
    if not LEGAL_TOPIC.match(name):
        return 'a topic name may only contain [A-Za-z0-9._-]'
    return None


def _ack(future):
    if future.cancelled():
        return PermanentWriteError('the acknowledgement was cancelled')

    return future.exception() or True


class KafkaCallback(BackendQueue):
    retryable_exceptions = RETRIABLE_ERRORS

    def __init__(self, key=None, numeric_type=float, none_to=None, **kwargs):
        """
        You can pass configuration options to AIOKafkaProducer as keyword arguments.
        (either individual kwargs, an unpacked dictionary `**config_dict`, or both)
        A full list of configuration parameters can be found at
        https://aiokafka.readthedocs.io/en/stable/api.html#aiokafka.AIOKafkaProducer

        A 'value_serializer' option allows use of other schemas such as Avro, Protobuf etc.
        The default serialization is JSON Bytes

        Example:

            **{'bootstrap_servers': '127.0.0.1:9092',
            'client_id': 'cryptofeed',
            'acks': 1,
            'value_serializer': your_serialization_function}

        (Passing the event loop is already handled)

        The queue options of BackendQueue (max_depth, overflow, batch_max, batch_interval,
        retry, flush_deadline) are accepted here too and go to the queue, not to the producer.
        """
        super().__init__(**{name: kwargs.pop(name) for name in QUEUE_KWARGS if name in kwargs})
        self.producer_config = kwargs
        self.producer = None
        self.key: str = key or self.default_key
        reason = illegal_topic(self.key)

        if reason is not None:
            raise ValueError(f'key {self.key!r} cannot be part of a Kafka topic name: {reason}')

        self.numeric_type = numeric_type
        self.none_to = none_to
        self._checked_topics = set()
        self._illegal_topics = set()
        self._unacked = []

    def _default_serializer(self, to_bytes: dict | str) -> bytes:
        if isinstance(to_bytes, dict):
            return json.dumpb(to_bytes)
        elif isinstance(to_bytes, str):
            return to_bytes.encode()
        else:
            raise TypeError(f'{type(to_bytes)} is not a valid Serialization type')

    async def connect(self):
        if self.producer is not None:
            return
        LOG.info('%s: Configuring AIOKafka with the following parameters: %s', self.__class__.__name__, ', '.join(self.producer_config.keys()))
        producer = AIOKafkaProducer(**self.producer_config)
        try:
            await producer.start()
        except BaseException:
            with suppress(Exception):
                await producer.stop()
            raise

        self.producer = producer
        LOG.info('%s: connected to a cluster containing %d broker(s)', self.__class__.__name__, len(producer.client.cluster.brokers()))

    def topic(self, data: dict) -> str:
        return f"{self.key}-{data['exchange']}-{data['symbol']}"

    def _topic(self, data: dict) -> str:
        name = self.topic(data)
        if name not in self._checked_topics:
            reason = illegal_topic(name)
            if reason is not None:
                error = PermanentWriteError(f'{name!r} is not a legal Kafka topic name: {reason}')

                if name not in self._illegal_topics:
                    self._illegal_topics.add(name)
                    LOG.error('%s: %s - its records are dropped', self.__class__.__name__, error)

                raise error
            self._checked_topics.add(name)
        return name

    def partition_key(self, data: dict) -> Optional[bytes]:
        return None

    def partition(self, data: dict) -> Optional[int]:
        return None

    async def _write_with_retry(self, batch: list):
        legal, illegal = [], None
        for update in batch:
            try:
                self._topic(update)
            except PermanentWriteError as e:
                illegal = e
            else:
                legal.append(update)

        if illegal is not None:
            self._dropped_failed += len(batch) - len(legal)
            self._last_error = f'{type(illegal).__name__}: {illegal}'

        if legal:
            await super()._write_with_retry(legal)
        else:
            self._inflight = []

    async def write_batch(self, batch: list):
        topics = [self._topic(update) for update in batch]
        outcomes = [None] * len(batch)
        pending = list(range(len(batch)))
        handled = PERMANENT_ERRORS + (PermanentWriteError,) + self.retryable_exceptions

        attempts = max(self.retry.max_attempts, 1)

        try:
            for attempt in range(1, attempts + 1):
                await self._send(batch, topics, pending, outcomes)
                fatal = next((outcomes[index] for index in pending if outcomes[index] is not True and not isinstance(outcomes[index], handled)), None)
                if fatal is not None:
                    raise fatal

                pending = [index for index in pending if isinstance(outcomes[index], self.retryable_exceptions)]
                if not pending or attempt == attempts or not any(outcome is True for outcome in outcomes):
                    break

                error = outcomes[pending[0]]
                self._last_error = f'{type(error).__name__}: {error}'
                self._retries += 1
                LOG.warning('%s: kafka rejected %d of %d records (%s), retrying them', self.__class__.__name__, len(pending), len(batch), error)
                await asyncio.sleep(self.retry.delay(attempt))
        except BaseException:
            self._settle(batch, outcomes)
            raise

        written = sum(outcome is True for outcome in outcomes)
        if written == len(batch):
            return None

        rejected = [outcome for outcome in outcomes if outcome is not True]
        if not written:
            error = next((e for e in rejected if isinstance(e, self.retryable_exceptions)), rejected[0])
            if isinstance(error, self.retryable_exceptions + (PermanentWriteError,)):
                raise error
            raise PermanentWriteError(str(error)) from error

        error = rejected[0]
        self._last_error = f'{type(error).__name__}: {error}'
        LOG.error('%s: kafka rejected %d of %d records in batch. First error: %s', self.__class__.__name__, len(rejected), len(batch), error)
        return written, len(rejected)

    async def _send(self, batch: list, topics: list, indices: list, outcomes: list):
        value_serializer = self.producer_config.get('value_serializer')
        key = self.key if self.producer_config.get('key_serializer') else self._default_serializer(self.key)
        lanes = defaultdict(list)
        for index in indices:
            lanes[topics[index]].append(index)

        async def send(topic, lane):
            for position, index in enumerate(lane):
                update = batch[index]
                try:
                    value = update if value_serializer else self._default_serializer(update)
                    message_key = self.partition_key(update)
                    outcomes[index] = await self.producer.send(topic, value, key if message_key is None else message_key, self.partition(update))
                except Exception as e:
                    outcomes[index] = e
                    if isinstance(e, self.retryable_exceptions):
                        for later in lane[position + 1:]:
                            outcomes[later] = e
                        return

        await asyncio.gather(*(send(topic, lane) for topic, lane in lanes.items()))

        futures = [outcomes[index] for index in indices if asyncio.isfuture(outcomes[index])]
        if futures:
            await asyncio.wait(futures)

        for index in indices:
            if asyncio.isfuture(outcomes[index]):
                outcomes[index] = _ack(outcomes[index])

    def _settle(self, batch: list, outcomes: list):
        left = []
        for update, outcome in zip(batch, outcomes):
            if asyncio.isfuture(outcome):
                self._unacked.append(outcome)
            elif outcome is True:
                self._written += 1
            else:
                left.append(update)

        if self._inflight is batch:
            self._inflight = left

    def _settle_unacked(self):
        unacked, self._unacked = self._unacked, []
        dropped = [error for error in (_ack(future) if future.done() else ProducerClosed() for future in unacked) if error is not True]
        self._written += len(unacked) - len(dropped)

        if dropped:
            self._dropped_failed += len(dropped)
            self._last_error = f'{type(dropped[0]).__name__}: {len(dropped)} record(s) not acknowledged before the producer closed'
            LOG.error('%s: %d record(s) handed to the producer were not acknowledged before it closed - counted as dropped, though Kafka may have some of them',
                      self.__class__.__name__, len(dropped))

    async def close(self):
        if self.producer is not None:
            producer, self.producer = self.producer, None
            LOG.info('%s: sending last messages and closing connection', self.__class__.__name__)
            try:
                await producer.stop()
            except BaseException:
                await self._abort(producer)
                raise
            finally:
                self._settle_unacked()

    async def _abort(self, producer):
        tasks = []
        with suppress(Exception):
            sender_task = producer._sender.sender_task
            if sender_task is not None and not sender_task.done():
                frame = sender_task.get_coro().cr_frame
                tasks = [sender_task, *(frame.f_locals.get('tasks', ()) if frame is not None else ())]

            for task in tasks:
                task.cancel()

        with suppress(Exception):
            accumulator = producer._message_accumulator
            queued = [batch for batches in accumulator._batches.values() for batch in batches]
            accumulator._pending_batches.update(batch for batch in queued if batch.retry_count)
            accumulator.fail_all(ProducerClosed())

            for batch in [*queued, *accumulator._pending_batches]:
                if batch._drain_waiter.done() and not batch._drain_waiter.cancelled():
                    batch._drain_waiter.exception()

        with suppress(Exception):
            async with asyncio.timeout(self.CLOSE_TIMEOUT):
                await producer.client.close()
                if tasks:
                    await asyncio.wait(tasks)

        with suppress(Exception):
            for task in tasks:
                if task.done() and not task.cancelled():
                    task.exception()


class TradeKafka(KafkaCallback, BackendCallback):
    default_key = 'trades'


class FundingKafka(KafkaCallback, BackendCallback):
    default_key = 'funding'


class BookKafka(KafkaCallback, BackendBookCallback):
    default_key = 'book'

    def __init__(self, *args, snapshots_only=False, snapshot_interval=1000, **kwargs):
        self.snapshots_only = snapshots_only
        self.snapshot_interval = snapshot_interval
        self.snapshot_count = defaultdict(int)
        super().__init__(*args, **kwargs)


class TickerKafka(KafkaCallback, BackendCallback):
    default_key = 'ticker'


class OpenInterestKafka(KafkaCallback, BackendCallback):
    default_key = 'open_interest'


class LiquidationsKafka(KafkaCallback, BackendCallback):
    default_key = 'liquidations'


class CandlesKafka(KafkaCallback, BackendCallback):
    default_key = 'candles'
