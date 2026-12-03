# FlightScope – LLM-Agent Flight Analytics (CSE 412, Group 31)

FlightScope is a Streamlit web app on a PostgreSQL flight database. You can:

- **Ask FlightScope**: ask questions in plain English. A Gemini agent uses three tools (`get_database_schema`, `execute_sql`, `verify_result`) to answer them from PostgreSQL.
- **Dashboard**: see a database overview with charts.
- **Flight Search**: filter by airline, route, date, status and flight number, and open flight details.
- **Analytics**: run seven ready-made reports, one for each example question in our proposal. Each report shows its SQL.
- **Manage Data**: insert, update and delete delay records, update flight status, and record or undo cancellations.

```
User → Streamlit UI → Gemini agent → tool selection → tools.py → PostgreSQL (read-only role) → result → verify_result → agent → answer
```

## Project files

| File | Purpose |
|---|---|
| `app.py` | Streamlit UI (5 pages) |
| `agent.py` | Gemini function-calling agent loop |
| `tools.py` | The 3 agent tools, including the read-only SQL guard and result verification |
| `db.py` | PostgreSQL connections and helpers |
| `sql/schema.sql` | DDL (6 tables, constraints, 8 indexes) |
| `sql/load_data.sql` | Data (from Phase 2) |
| `sql/create_readonly_user.sql` | Read-only role used by the agent |
| `sql/flightscope_dump.sql` | Full database dump (`pg_dump`) |

## Setup (macOS, PostgreSQL 16)

```bash
# 1. Python packages
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2. Database: skip this step if flightscope already exists
createdb flightscope
psql -d flightscope -f sql/schema.sql
psql -d flightscope -f sql/load_data.sql
#    ...or restore the dump instead:  psql -d flightscope -f sql/flightscope_dump.sql

# 3. Read-only role for the agent
psql -d flightscope -f sql/create_readonly_user.sql

# 4. Config: edit .env with your DB user and Gemini key
cp .env.example .env

# 5. Run
streamlit run app.py
```

Get a free Gemini API key at https://aistudio.google.com/apikey and put it in `.env` as `GEMINI_API_KEY`. You can also paste it in the app sidebar under **Agent settings**.

## Agent safety

`execute_sql` has four layers of protection:

1. It accepts only a single statement that begins with `SELECT` or `WITH`.
2. It rejects write and DDL keywords.
3. It runs as `flightscope_reader`, which has only `SELECT` privileges and `default_transaction_read_only = on`.
4. Queries have a 5-second timeout and a 200-row limit.

`verify_result` checks the real stored result of the query for errors, empty results, all-NULL columns, duplicate rows and out-of-range values. When verification fails, the agent revises its SQL.

## Database dump

```bash
pg_dump -d flightscope --no-owner -f sql/flightscope_dump.sql
```
