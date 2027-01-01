"""Walking along the money: look up accounts outward from the stolen transfer until it is all found."""
import asyncio
from dataclasses import asdict

from app.city.clock import parse
from app.city.client import CityError
from app.core.ids import bank_of
from app.core.trace import CASH, Frozen, Trace, Transfer, beyond, is_end, trace
from app.graphs.context import Context
from app.store import db

MAX_ROUNDS = 12


def from_record(t: dict) -> Transfer:
    """One transfer as the city tells it when asked for it by id."""
    return Transfer(t["ref"], parse(t["at"]), t["amount"], t["from_account"] or beyond(t["from_bank"]),
                    t["to_account"] or beyond(t["to_bank"]))


def from_listing(account_id: str, t: dict) -> Transfer:
    """One transfer seen from an account. At a bank that is not connected, the other side is hidden."""
    bank = t["other_bank"]
    other = CASH if bank == CASH else t.get("other") or beyond(bank)
    source, target = (account_id, other) if t["dir"] == "OUT" else (other, account_id)
    return Transfer(t["ref"], parse(t["at"]), t["amount"], source, target)


async def transfer_record(ctx: Context, ref: str) -> dict | None:
    """A transfer never changes, so it is read once in a run. None if it does not exist."""
    known = await db.row("SELECT ref, at, amount, memo, from_account, from_bank, to_account, to_bank FROM transfers"
                         " WHERE run_uid = %s AND ref = %s", ctx.run.uid, ref)
    if known:
        return {**known, "at": known["at"].isoformat()}
    try:
        told = await ctx.run.city.transfer(ctx.run.run_id, ref)
    except CityError as error:
        if error.status == 404:
            return None
        raise
    await db.run(
        "INSERT INTO transfers (run_uid, ref, at, amount, from_account, from_bank, to_account, to_bank, memo)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        ctx.run.uid, told["ref"], parse(told["at"]), told["amount"], told.get("from_account"), told["from_bank"],
        told.get("to_account"), told["to_bank"], told.get("memo") or "")
    return {k: told.get(k) for k in ("ref", "at", "amount", "memo", "from_account", "from_bank", "to_account", "to_bank")}


async def walk(ctx: Context, disputed: list[dict], freezes: list[dict]) -> tuple[Trace, dict[str, dict], dict[str, list[dict]]]:
    """Returns the trace, and the account and the transfers of every account the money touched."""
    refs = [t["ref"] for t in disputed]
    transfers = [from_record(t) for t in disputed]
    accounts: dict[str, dict] = {}
    listings: dict[str, list[dict]] = {}
    frozen = [Frozen(f["account_id"], f["amount"], parse(f["active_at"]), f["ended_at"] and parse(f["ended_at"]))
              for f in freezes if f["active_at"]]
    found = trace(transfers, refs, frozen)
    for _ in range(MAX_ROUNDS):
        new = {e.target for e in found.edges if not is_end(e.target)} - set(listings)
        if not new:
            break
        results = await asyncio.gather(*(look_at(ctx, a) for a in sorted(new)))
        for account_id, (account, listing) in zip(sorted(new), results):
            accounts[account_id], listings[account_id] = account, listing
            transfers += [from_listing(account_id, t) for t in listing]
        found = trace(transfers, refs, frozen, {i: a["balance"] for i, a in accounts.items() if "balance" in a})
    return found, accounts, listings


async def look_at(ctx: Context, account_id: str, fresh: bool = False) -> tuple[dict, list[dict]]:
    account, listing = await asyncio.gather(ctx.account(account_id, fresh), ctx.transfers(account_id, fresh))
    return account, listing


def trace_to_json(found: Trace) -> dict:
    data = asdict(found)
    data["edges"] = [{**e, "at": e["at"].isoformat()} for e in data["edges"]]
    data["accounts"] = sorted({e.target for e in found.edges if not is_end(e.target)})
    data["banks"] = sorted({bank_of(a) for a in data["accounts"]})
    return data
