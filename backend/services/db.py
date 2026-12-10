import re
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg


class Connection:
    def __init__(self, connection):
        self.connection = connection

    @staticmethod
    def query(sql):
        return re.sub(r"%s", lambda match: f"${sql[:match.start()].count('%s') + 1}", sql)

    async def execute(self, sql, params=()):
        await self.connection.execute(self.query(sql), *params)

    async def executemany(self, sql, rows):
        await self.connection.executemany(self.query(sql), rows)

    async def one(self, sql, params=()):
        row = await self.connection.fetchrow(self.query(sql), *params)
        return dict(row) if row is not None else None

    async def all(self, sql, params=()):
        return [dict(row) for row in await self.connection.fetch(self.query(sql), *params)]


class Database:
    def __init__(self, url=None, hyperdrive=None):
        self.url = url
        self.hyperdrive = hyperdrive

    @asynccontextmanager
    async def transaction(self):
        options = {"timeout": 5, "command_timeout": 8, "statement_cache_size": 0}
        if self.hyperdrive is not None:
            hd = self.hyperdrive
            options.update(host=hd.host, port=int(hd.port), user=hd.user, password=hd.password,
                           database=hd.database, ssl=False)
        connection = await asyncpg.connect(self.url, **options)
        try:
            async with connection.transaction():
                yield Connection(connection)
        finally:
            await connection.close(timeout=5)

    async def initialize(self):
        async with self.transaction() as con:
            await con.execute("SELECT pg_advisory_xact_lock(61709101)")
            await con.execute(Path(__file__).resolve().parents[1].joinpath("schema.sql").read_text())
