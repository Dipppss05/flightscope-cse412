"""Database helpers for FlightScope.

Two connections are used:
  * DATABASE_URL          - normal app user (forms that INSERT / UPDATE / DELETE)
  * READONLY_DATABASE_URL - read-only role used by the LLM agent's execute_sql tool
"""
import decimal
import os
from contextlib import closing

import pandas as pd
import psycopg2
from dotenv import load_dotenv

load_dotenv()

ADMIN_URL = os.getenv("DATABASE_URL", "postgresql://localhost:5432/flightscope")
READONLY_URL = os.getenv("READONLY_DATABASE_URL", ADMIN_URL)


def get_conn(readonly: bool = False):
    """Open a new connection. Read-only connections also get a 5 s statement timeout."""
    if readonly:
        conn = psycopg2.connect(READONLY_URL, options="-c statement_timeout=5000")
        conn.set_session(readonly=True, autocommit=False)
        return conn
    return psycopg2.connect(ADMIN_URL)


def query_df(sql: str, params=None) -> pd.DataFrame:
    """Run a SELECT and return a DataFrame."""
    with closing(get_conn()) as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        cols = [c.name for c in cur.description]
        df = pd.DataFrame(cur.fetchall(), columns=cols)
    # PostgreSQL NUMERIC arrives as Decimal; convert to float so charts treat it as a number
    for c in df.columns:
        if df[c].dtype == object and df[c].map(lambda v: isinstance(v, decimal.Decimal)).any():
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def query_one(sql: str, params=None):
    with closing(get_conn()) as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def execute(statements):
    """Run one or more (sql, params) pairs in a single transaction.
    Returns the rowcount of each statement. Rolls back on any error."""
    if isinstance(statements, tuple):
        statements = [statements]
    with closing(get_conn()) as conn:
        try:
            counts = []
            with conn.cursor() as cur:
                for sql, params in statements:
                    cur.execute(sql, params)
                    counts.append(cur.rowcount)
            conn.commit()
            return counts
        except Exception:
            conn.rollback()
            raise


def friendly_error(e: Exception) -> str:
    """Turn a psycopg2 error into a short readable message."""
    diag = getattr(e, "diag", None)
    if diag is not None and diag.message_primary:
        msg = diag.message_primary
        if diag.constraint_name:
            msg += f" (constraint: {diag.constraint_name})"
        return msg
    return str(e).strip()
