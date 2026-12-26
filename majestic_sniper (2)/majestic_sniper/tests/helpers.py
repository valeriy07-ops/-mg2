import asyncio

from sniper.config import load_config
from sniper.db import Database
from sniper.engine import Engine
from sniper.models import SourceResult


class FakeNotifier:
    def __init__(self):
        self.sent = []

    async def send(self, text):
        self.sent.append(text)


class FakeSource:
    name = "fake"

    def __init__(self, result):
        self.result = result

    async def fetch(self, items, server):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def make_engine(result=None, db=None, **over):
    cfg = load_config("/nonexistent.json")
    cfg.update(over)
    db = db or Database(":memory:")
    n = FakeNotifier()
    return Engine(cfg, db, [FakeSource(result or SourceResult())], n), db, n


def run(coro):
    return asyncio.run(coro)
