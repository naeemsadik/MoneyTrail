"""What every node may use besides the graph state. It is never written to a checkpoint."""
import time
from dataclasses import dataclass, field

from app.city.clock import iso
from app.library.store import Library
from app.runtime.runs import Run


@dataclass
class Lookups:
    """A short memory of account lookups, shared by all cases of a run to spare the rate limit."""
    seconds: float
    _kept: dict[tuple, tuple[float, object]] = field(default_factory=dict)

    async def get(self, key: tuple, read, fresh: bool = False):
        kept = self._kept.get(key)
        if kept and not fresh and time.monotonic() - kept[0] < self.seconds:
            return kept[1]
        value = await read()
        self._kept[key] = (time.monotonic(), value)
        return value

    def forget(self, account_id: str) -> None:
        for kind in ("account", "transfers"):
            self._kept.pop((kind, account_id), None)


@dataclass
class Context:
    run: Run
    library: Library
    lookups: Lookups

    async def account(self, account_id: str, fresh: bool = False) -> dict:
        return await self.lookups.get(
            ("account", account_id), lambda: self.run.city.account(self.run.run_id, account_id), fresh)

    async def transfers(self, account_id: str, fresh: bool = False) -> list[dict]:
        """Everything since the evening began, and as much history as one answer holds."""
        since = iso(self.run.starts_at.replace(hour=0, minute=0))
        return await self.lookups.get(
            ("transfers", account_id), lambda: self.run.city.account_transfers(self.run.run_id, account_id, since), fresh)
