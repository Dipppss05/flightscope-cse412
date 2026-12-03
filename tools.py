"""The three tools the FlightScope LLM agent can call (designed in Phase 1):

    get_database_schema()          -> tables, columns, keys, constraints, value meanings
    execute_sql(query)             -> rows from PostgreSQL (read-only, SELECT only)
    verify_result(query, result)   -> verification status + list of issues
"""
import datetime as dt
import decimal
import re
from contextlib import closing

from db import get_conn

MAX_ROWS = 200          # row limit applied to every agent query
ROWS_SENT_TO_LLM = 40   # rows echoed back to the model (the UI shows all rows)

TABLES = ["airline", "airport", "aircraft", "flight", "delay", "cancellation"]

FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|copy|vacuum|"
    r"call|do|lock|set|reset|refresh|comment|merge|execute|prepare|listen|notify|"
    r"pg_sleep|pg_read_file|pg_terminate_backend|dblink)\b",
    re.IGNORECASE,
)

DOMAIN_NOTES = """
Meaning of values:
- flight.status is one of: 'Scheduled', 'On Time', 'Delayed', 'Cancelled', 'Diverted'.
- delay.delay_category is one of: 'Carrier', 'Weather', 'NAS', 'Security', 'Late Aircraft'.
- delay.delay_minutes is the length of one recorded delay (a flight can have several delay rows;
  use SUM per flight for a flight's total delay, AVG over delay rows for average delay).
- Departure delay can also be computed as EXTRACT(EPOCH FROM (actual_departure - scheduled_departure))/60.
- cancellation.reason_code (US DOT): 'A' = Carrier, 'B' = Weather, 'C' = National Air System, 'D' = Security.
- Every cancellation row belongs to exactly one flight (flight_id is UNIQUE).
- flight.origin_airport_id and flight.dest_airport_id both reference airport (join airport twice).
- airline.iata_code examples: 'AA' American Airlines, 'WN' Southwest Airlines.
- airport.iata_code examples: 'PHX' Phoenix, 'LAX' Los Angeles.
- Times are TIMESTAMPTZ; flight_date is a DATE.
- The dataset is synthetic operational data built for the course project.
"""


# ---------------------------------------------------------------- helpers
def _jsonable(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, dt.timedelta):
        return str(v)
    return v


def _clean_query(query: str) -> str:
    q = re.sub(r"--[^\n]*", " ", query or "")        # strip -- comments
    q = re.sub(r"/\*.*?\*/", " ", q, flags=re.S)      # strip /* */ comments
    q = q.strip().rstrip(";").strip()
    return q


def check_read_only(query: str):
    """Return (ok, cleaned_query_or_error_message)."""
    q = _clean_query(query)
    if not q:
        return False, "Empty query."
    if ";" in q:
        return False, "Only one SQL statement is allowed."
    if not re.match(r"^(select|with)\b", q, re.IGNORECASE):
        return False, "Only SELECT queries are allowed."
    m = FORBIDDEN.search(re.sub(r"'[^']*'", "''", q))   # ignore words inside string literals
    if m:
        return False, f"Keyword '{m.group(0).upper()}' is not allowed in a read-only query."
    return True, q


# ---------------------------------------------------------------- tool 1
def get_database_schema() -> dict:
    """Describe tables, columns, keys and CHECK constraints straight from the PostgreSQL catalog."""
    with closing(get_conn(readonly=True)) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT c.table_name, c.column_name, c.data_type, c.is_nullable
            FROM information_schema.columns c
            WHERE c.table_schema = 'public' AND c.table_name = ANY(%s)
            ORDER BY c.table_name, c.ordinal_position
            """,
            (TABLES,),
        )
        cols = cur.fetchall()
        cur.execute(
            """
            SELECT rel.relname, con.contype, pg_get_constraintdef(con.oid)
            FROM pg_constraint con
            JOIN pg_class rel ON rel.oid = con.conrelid
            JOIN pg_namespace ns ON ns.oid = rel.relnamespace
            WHERE ns.nspname = 'public' AND rel.relname = ANY(%s)
            ORDER BY rel.relname, con.contype
            """,
            (TABLES,),
        )
        cons = cur.fetchall()
        cur.execute("SELECT MIN(flight_date), MAX(flight_date), COUNT(*) FROM flight")
        dmin, dmax, nflights = cur.fetchone()
        conn.rollback()

    tables = {t: {"columns": [], "primary_key": None, "foreign_keys": [], "checks": [], "unique": []} for t in TABLES}
    for t, col, typ, nullable in cols:
        tables[t]["columns"].append(f"{col} {typ}{'' if nullable == 'YES' else ' NOT NULL'}")
    kind = {"p": "primary_key", "f": "foreign_keys", "c": "checks", "u": "unique"}
    for t, ctype, definition in cons:
        key = kind.get(ctype)
        if key == "primary_key":
            tables[t][key] = definition
        elif key:
            tables[t][key].append(definition)

    return {
        "tables": tables,
        "data_range": {"first_flight_date": str(dmin), "last_flight_date": str(dmax), "flight_rows": nflights},
        "notes": DOMAIN_NOTES.strip(),
    }


# ---------------------------------------------------------------- tool 2
def execute_sql(query: str, state: dict | None = None) -> dict:
    """Run a read-only SELECT through the read-only role, with timeout and row limit."""
    ok, q = check_read_only(query)
    if not ok:
        result = {"status": "error", "error": q}
        if state is not None:
            state["results"][_clean_query(query)] = result
        return result

    try:
        with closing(get_conn(readonly=True)) as conn, conn.cursor() as cur:
            cur.execute(q)
            columns = [c.name for c in cur.description]
            rows = cur.fetchmany(MAX_ROWS + 1)
            conn.rollback()
        truncated = len(rows) > MAX_ROWS
        rows = [[_jsonable(v) for v in r] for r in rows[:MAX_ROWS]]
        result = {
            "status": "ok",
            "columns": columns,
            "row_count": len(rows),
            "truncated": truncated,
            "rows": rows,
        }
    except Exception as e:  # SQL error -> returned to the agent so it can fix the query
        diag = getattr(e, "diag", None)
        msg = diag.message_primary if diag is not None and diag.message_primary else str(e)
        result = {"status": "error", "error": msg.strip()}

    if state is not None:
        state["results"][q] = result
        state["last_sql"] = q
        state["last_result"] = result

    # What the LLM sees: the same thing, but only the first rows
    to_llm = dict(result)
    if result.get("status") == "ok" and len(result["rows"]) > ROWS_SENT_TO_LLM:
        to_llm["rows"] = result["rows"][:ROWS_SENT_TO_LLM]
        to_llm["note"] = f"Only the first {ROWS_SENT_TO_LLM} rows are shown to you; the user sees all {result['row_count']}."
    return to_llm


# ---------------------------------------------------------------- tool 3
def verify_result(query: str, result: dict | None = None, state: dict | None = None) -> dict:
    """Check a query and the result execute_sql produced for it.

    The app keeps the real result of every execute_sql call, so the check runs on what
    PostgreSQL actually returned (not on something the model re-typed)."""
    q = _clean_query(query)
    if state is not None and q in state["results"]:
        result = state["results"][q]
    if not result:
        return {"status": "error", "issues": ["This query has not been executed yet. Call execute_sql first."]}
    if result.get("status") == "error":
        return {"status": "error", "issues": [f"The query failed: {result.get('error', '').rstrip('.')}. Fix the SQL and try again."]}

    issues, warnings = [], []
    cols, rows = result["columns"], result["rows"]

    if result["row_count"] == 0:
        issues.append(
            "The query returned 0 rows. Check spelling/case of names (use ILIKE or IATA codes), "
            "the date range of the data, and whether the filters are too strict. If the filters are "
            "correct, the honest answer is that no records match."
        )
    if result.get("truncated"):
        warnings.append(f"Result was cut at {MAX_ROWS} rows; consider aggregating or adding LIMIT.")
    if len(set(cols)) != len(cols):
        warnings.append("Duplicate column names in the result; use aliases.")
    for i, c in enumerate(cols):
        values = [r[i] for r in rows]
        if rows and all(v is None for v in values):
            warnings.append(f"Column '{c}' is NULL in every row - check the join or filter (fine for e.g. actual times of cancelled flights).")
        if re.search(r"delay|minute", c, re.I):
            nums = [v for v in values if isinstance(v, (int, float))]
            if any(v < 0 for v in nums):
                warnings.append(f"Column '{c}' has negative values; delays should normally be positive.")
        if re.search(r"pct|percent|rate", c, re.I):
            nums = [v for v in values if isinstance(v, (int, float))]
            if any(v > 100 or v < 0 for v in nums):
                warnings.append(f"Column '{c}' has values outside 0-100.")
    if rows and len(rows) != len({tuple(map(str, r)) for r in rows}):
        warnings.append("Some rows are exact duplicates; a join may be multiplying rows (consider GROUP BY / DISTINCT).")
    if re.search(r"\bavg\s*\(", q, re.I) and re.search(r"\bjoin\s+delay\b", q, re.I) and re.search(r"\bjoin\s+cancellation\b", q, re.I):
        warnings.append("Joining delay and cancellation together can double-count rows; aggregate them separately.")

    status = "fail" if issues else ("warning" if warnings else "pass")
    return {
        "status": status,
        "row_count": result["row_count"],
        "columns": cols,
        "issues": issues + warnings,
        "advice": "Revise the SQL and run it again." if issues else "Result looks valid; answer the user.",
    }
