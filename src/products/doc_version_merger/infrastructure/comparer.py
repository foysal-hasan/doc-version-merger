"""Compares versions in a child process, because some documents take very long to compare."""

from __future__ import annotations

from typing import Any

from foundation.infrastructure.limited import LimitedProcess
from products.doc_version_merger.application.ports import Texts

FUNCTION = "products.doc_version_merger.domain.merging:compare"


class ChildProcessComparer:
    def __init__(self) -> None:
        self._process = LimitedProcess(seconds=60)

    async def compare(self, texts: Texts) -> list[dict[str, Any]]:
        return await self._process.run(FUNCTION, {"base": texts.base, "a": texts.a, "b": texts.b})
