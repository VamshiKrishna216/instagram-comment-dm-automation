from contextlib import contextmanager
from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


class Database:
    def __init__(self, url):
        self.pool = ConnectionPool(
            url, min_size=0, max_size=4, timeout=5, open=False,
            max_idle=90, kwargs={"row_factory": dict_row, "connect_timeout": 5,
                                "prepare_threshold": None},
        )

    @contextmanager
    def transaction(self):
        with self.pool.connection() as con:
            yield con

    def initialize(self):
        with self.transaction() as con:
            con.execute("SELECT pg_advisory_xact_lock(61709101)")
            con.execute(Path(__file__).resolve().parents[1].joinpath("schema.sql").read_text())
