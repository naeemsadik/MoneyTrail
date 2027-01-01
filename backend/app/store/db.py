"""The database pool and three small helpers. All SQL is plain psycopg."""
import contextlib
from pathlib import Path
from typing import Any, AsyncIterator

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.config import settings

pool = AsyncConnectionPool(
    settings.database_url, min_size=2, max_size=20, open=False, 
    kwargs={"row_factory": dict_row, "options": "-c timezone=Asia/Dhaka"}   # every time we show is city time
)


async def open_pool() -> None:
    await pool.open(wait=True, timeout=60)
    async with pool.connection() as conn:
        await conn.execute(Path(__file__).with_name("schema.sql").read_text(encoding="utf-8"))


@contextlib.asynccontextmanager
async def tx() -> AsyncIterator[AsyncConnection]:
    """One transaction: commits at the end, rolls back on any error."""
    async with pool.connection() as conn:
        yield conn


async def rows(sql: str, *args: Any) -> list[dict]:
    async with pool.connection() as conn:
        return await (await conn.execute(sql, args)).fetchall()


async def row(sql: str, *args: Any) -> dict | None:
    async with pool.connection() as conn:
        return await (await conn.execute(sql, args)).fetchone()


async def run(sql: str, *args: Any) -> int:
    async with pool.connection() as conn:
        return (await conn.execute(sql, args)).rowcount


async def lock(conn: AsyncConnection, *parts: str) -> None:
    """A lock that lives until the transaction ends. Never hold one over a network call."""
    await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", ("|".join(parts),))
