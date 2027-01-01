"""Following the money: a pure function from bank records to "how much is where".

It is computed again from the records every time. There is no running balance that could drift.

Our choice where stolen and own money mix: the stolen money leaves first, because a thief moves it on
quickly. The exception is a small everyday payment that the account's own money covers. Without it, a
bus ticket would count as stolen money and pull an honest shop into the case.
"""
import heapq
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable

CASH = "CASH"
EVERYDAY = 0.15      # a payment below this part of the stolen money there is small


def beyond(bank: str) -> str:
    """An account we cannot see, at a bank that is not connected. The trail ends there."""
    return f"?{bank}"


def is_end(account: str) -> bool:
    return account == CASH or account.startswith("?")


@dataclass(frozen=True)
class Transfer:
    ref: str
    at: datetime
    amount: int
    source: str
    target: str

    def known_sides(self) -> int:
        return sum(not side.startswith("?") for side in (self.source, self.target))


@dataclass(frozen=True)
class Edge:
    """Stolen money that moved along one transfer."""
    ref: str
    at: datetime
    source: str
    target: str
    amount: int   # the whole transfer
    stolen: int   # the stolen part of it


@dataclass
class Trace:
    total: int = 0
    held: dict[str, int] = field(default_factory=dict)   # stolen money in accounts we can name
    edges: list[Edge] = field(default_factory=list)
    lost: int = 0        # taken out as cash
    returned: int = 0    # back in the victim's own account
    unseen: int = 0      # went on to accounts we cannot see

    def refs_into(self, account: str) -> list[str]:
        """The transfers that brought stolen money to this account: the proof for a freeze."""
        return [e.ref for e in self.edges if e.target == account]


def merge(transfers: Iterable[Transfer]) -> list[Transfer]:
    """The same transfer is seen from both accounts. Keep the record that names more sides."""
    best: dict[str, Transfer] = {}
    for transfer in transfers:
        known = best.get(transfer.ref)
        if known is None or transfer.known_sides() > known.known_sides():
            best[transfer.ref] = transfer
    return list(best.values())


@dataclass(frozen=True)
class Frozen:
    """Stolen money that we held in an account. Between `since` and `until` it could not leave."""
    account: str
    amount: int
    since: datetime
    until: datetime | None = None


def trace(transfers: Iterable[Transfer], disputed: Iterable[str], frozen: Iterable[Frozen] = (),
          balances: dict[str, int] | None = None) -> Trace:
    """Where is the money of the disputed transfers now, and how did it get there?

    `balances`: what the accounts hold now, where the bank lets us see it.
    """
    frozen = list(frozen)
    records = merge(transfers)
    # Everything in an account before the first record we have, then kept up to date below.
    inside = {a: now - sum(t.amount * ((t.target == a) - (t.source == a)) for t in records) for a, now in (balances or {}).items()}
    stolen_refs = set(disputed)
    victims = {t.source for t in records if t.ref in stolen_refs}
    held: dict[str, int] = defaultdict(int)
    result = Trace()

    by_time: dict[datetime, list[Transfer]] = defaultdict(list)
    for transfer in records:
        by_time[transfer.at].append(transfer)

    for moment in sorted(by_time):
        for transfer in _in_causal_order(by_time[moment], held, victims, stolen_refs):
            own = inside.get(transfer.source, 0) - held[transfer.source]
            for side, change in ((transfer.source, -transfer.amount), (transfer.target, transfer.amount)):
                if side in inside:
                    inside[side] += change
            if transfer.ref in stolen_refs:
                moved = transfer.amount
                result.total += moved
            elif is_end(transfer.source) or transfer.source in victims:
                continue  # money never comes back out of an end point as stolen money
            else:
                stuck = sum(f.amount for f in frozen if f.account == transfer.source and f.since <= transfer.at
                            and (f.until is None or transfer.at < f.until))
                everyday = transfer.amount < held[transfer.source] * EVERYDAY and transfer.amount <= own
                moved = 0 if everyday else min(max(0, held[transfer.source] - stuck), transfer.amount)
                held[transfer.source] -= moved
            if moved:
                held[transfer.target] += moved
                result.edges.append(
                    Edge(transfer.ref, transfer.at, transfer.source, transfer.target, transfer.amount, moved)
                )

    result.lost = held.pop(CASH, 0)
    result.returned = sum(held.pop(victim, 0) for victim in victims)
    result.unseen = sum(amount for account, amount in held.items() if is_end(account))
    result.held = {a: amount for a, amount in held.items() if amount and not is_end(a)}
    return result


def _in_causal_order(
    group: list[Transfer], held: dict[str, int], victims: set[str], stolen_refs: set[str]
) -> Iterable[Transfer]:
    """Transfers of one minute: the city's ids are not in time order, so order them by cause.

    A transfer waits for the others of that minute that pay into its source account. A loop has
    no first transfer, so it starts where stolen money already lies, and then by id.
    """
    if len(group) == 1:
        yield group[0]
        return

    def waits(transfer: Transfer) -> bool:
        return not (transfer.ref in stolen_refs or is_end(transfer.source) or transfer.source in victims)

    paid_by: dict[str, list[Transfer]] = defaultdict(list)
    for transfer in group:
        if waits(transfer):
            paid_by[transfer.source].append(transfer)
    blocked_by = {
        t.ref: sum(other.target == t.source and other.ref != t.ref for other in group) if waits(t) else 0
        for t in group
    }
    left = {t.ref: t for t in group}
    ready = [ref for ref, count in blocked_by.items() if count == 0]
    heapq.heapify(ready)

    while left:
        if ready:
            ref = heapq.heappop(ready)
            if ref not in left:
                continue
        else:
            ref = min(left, key=lambda r: (held[left[r].source] == 0, r))
        transfer = left.pop(ref)
        yield transfer  # the caller moves the money before we go on
        for follower in paid_by.get(transfer.target, []):
            if follower.ref in left:
                blocked_by[follower.ref] -= 1
                if blocked_by[follower.ref] == 0:
                    heapq.heappush(ready, follower.ref)
