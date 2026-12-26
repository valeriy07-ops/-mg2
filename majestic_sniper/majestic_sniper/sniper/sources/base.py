from __future__ import annotations

from typing import Protocol

from ..models import SourceResult, Watch


class Source(Protocol):
    name: str

    async def fetch(self, watches: list[Watch], server: str) -> SourceResult: ...
