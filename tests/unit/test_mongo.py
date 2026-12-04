import asyncio
from decimal import Decimal

import bson
import pytest
from pymongo.errors import ConnectionFailure

from cryptofeed.backends.backend import RetryPolicy
from cryptofeed.backends.mongo import BookMongo
from cryptofeed.defines import ASK, BID
from cryptofeed.types import OrderBook


pytestmark = pytest.mark.unit


class _StubClient:
    async def close(self):
        pass


class _FlakyCollection:
    def __init__(self):
        self.attempts = 0
        self.inserted = []

    async def insert_many(self, docs, ordered=False):
        self.attempts += 1
        for i, doc in enumerate(docs):
            doc.setdefault('_id', f'id-{i}')
        if self.attempts == 1:
            raise ConnectionFailure('transient disconnect')
        self.inserted.extend(docs)


async def test_book_mongo_retries_snapshot_and_delta_batch():
    collection = _FlakyCollection()
    backend = BookMongo(
        'testdb',
        retry=RetryPolicy(max_attempts=3, base=0.0, jitter=False),
        batch_interval=0.01,
    )
    backend.client = _StubClient()
    backend.collection_handle = collection

    snapshot = OrderBook('COINBASE', 'BTC-USD', bids={Decimal('100.5'): Decimal('2')}, asks={Decimal('101.0'): Decimal('3')})
    snapshot.timestamp = 1700000000.0

    delta = OrderBook('COINBASE', 'BTC-USD', bids={Decimal('100.5'): Decimal('4')}, asks={Decimal('101.0'): Decimal('3')})
    delta.timestamp = 1700000001.0
    delta.delta = {BID: [(Decimal('100.5'), Decimal('4'))], ASK: []}

    async with asyncio.TaskGroup() as tg:
        backend.start_writer(tg, name='test.book_mongo.retry')
        await backend(snapshot, 1700000000.5)
        await backend(delta, 1700000001.5)
        await backend.stop()

    assert collection.attempts == 2
    assert backend.stats.written == 2
    assert backend.stats.retries == 1
    assert backend.stats.dropped_failed == 0
    assert [doc['_id'] for doc in collection.inserted] == ['id-0', 'id-1']
    assert [doc['delta'] for doc in collection.inserted] == [False, True]
    assert bson.decode(collection.inserted[0]['bid']) == {'100.5': '2'}
    assert bson.decode(collection.inserted[1]['bid']) == {'100.5': '4'}
