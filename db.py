import itertools
import os
import re
import time

import aiosqlite

import config  # noqa: F401  (загружает .env)

PATH = "starforge.db"
URL = os.getenv("DATABASE_URL", "").strip()   # Postgres на Render; пусто — локальный SQLite
_pool = None


def _pg(sql):
    """Знаки ? из SQLite в $1, $2… для Postgres."""
    number = itertools.count(1)
    return re.sub(r"\?", lambda _: f"${next(number)}", sql)


async def init():
    global _pool
    auto = "BIGSERIAL PRIMARY KEY" if URL else "INTEGER PRIMARY KEY AUTOINCREMENT"
    if URL:
        import asyncpg
        _pool = await asyncpg.create_pool(URL, min_size=1, max_size=3, statement_cache_size=0)
    await run(
        f"""CREATE TABLE IF NOT EXISTS orders (
            id {auto}, user_id BIGINT, username TEXT, kind TEXT, task TEXT,
            budget TEXT, deadline TEXT, status TEXT DEFAULT 'new', price_uah INTEGER, price_usdt TEXT,
            invoice_id TEXT, paid INTEGER DEFAULT 0, paid_by TEXT, created BIGINT)"""
    )


async def run(sql, *args):
    """Выполняет запрос. Возвращает, сколько строк изменено."""
    if URL:
        last = (await _pool.execute(_pg(sql), *args)).split()[-1]
        return int(last) if last.isdigit() else 0
    async with aiosqlite.connect(PATH) as db:
        cur = await db.execute(sql, args)
        await db.commit()
        return cur.rowcount


async def rows(sql, *args):
    if URL:
        return await _pool.fetch(_pg(sql), *args)
    async with aiosqlite.connect(PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(sql, args) as cur:
            return await cur.fetchall()


async def order(oid):
    found = await rows("SELECT * FROM orders WHERE id=?", oid)
    return found[0] if found else None


async def create(user_id, username, kind, task, budget, deadline):
    found = await rows(
        "INSERT INTO orders (user_id, username, kind, task, budget, deadline, created) VALUES (?,?,?,?,?,?,?) "
        "RETURNING id", user_id, username, kind, task, budget, deadline, int(time.time()),
    ) if URL else None
    if URL:
        return found[0]["id"]
    async with aiosqlite.connect(PATH) as db:
        cur = await db.execute(
            "INSERT INTO orders (user_id, username, kind, task, budget, deadline, created) VALUES (?,?,?,?,?,?,?)",
            (user_id, username, kind, task, budget, deadline, int(time.time())))
        await db.commit()
        return cur.lastrowid
