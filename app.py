"""FlightScope - LLM-agent flight analytics on PostgreSQL (CSE 412, Group 31)

Run:  streamlit run app.py
"""
import datetime as dt
import os

import pandas as pd
import streamlit as st

import db
from db import friendly_error, query_df, query_one

st.set_page_config(page_title="FlightScope", page_icon="✈️", layout="wide")

st.markdown(
    """
    <style>
      .block-container {padding-top: 2rem; max-width: 1250px;}
      .fs-sub {color: #6b7280; margin-top: -0.6rem; margin-bottom: 1.2rem;}
      .fs-step {font-size: 0.85rem; color: #6b7280;}
      div[data-testid="stMetricValue"] {font-size: 1.7rem;}
    </style>
    """,
    unsafe_allow_html=True,
)

STATUSES = ["Scheduled", "On Time", "Delayed", "Cancelled", "Diverted"]
DELAY_CATEGORIES = ["Carrier", "Weather", "NAS", "Security", "Late Aircraft"]
REASONS = {"A": "A - Carrier", "B": "B - Weather", "C": "C - National Air System", "D": "D - Security"}

PHASE1_QUESTIONS = [
    "Which airlines had the highest average delays in July?",
    "Show me flights from Phoenix to Los Angeles that were delayed by more than 30 minutes.",
    "Which airports had the most cancelled flights last month?",
    "Compare the average departure delays of American Airlines and Southwest Airlines.",
    "What are the most common reasons for flight cancellations?",
    "Which routes usually have the highest delays?",
    "Show me the five airports with the best on-time performance.",
]


# ------------------------------------------------------------------ cached lookups
@st.cache_data(ttl=600)
def airlines() -> pd.DataFrame:
    return query_df("SELECT airline_id, iata_code, name FROM airline ORDER BY name")


@st.cache_data(ttl=600)
def airports() -> pd.DataFrame:
    return query_df("SELECT airport_id, iata_code, name, city FROM airport ORDER BY iata_code")


@st.cache_data(ttl=600)
def date_range():
    return query_one("SELECT MIN(flight_date), MAX(flight_date) FROM flight")


def airport_label(row):
    return f"{row.iata_code} - {row.city}"


def show_sql(sql: str, label="SQL used"):
    with st.expander(label):
        st.code(sql.strip(), language="sql")


def table(df: pd.DataFrame, height="auto"):
    st.dataframe(df, hide_index=True, width="stretch", height=height)


def flight_card(flight_id: int):
    """Small summary of one flight, used on the Manage Data page."""
    df = query_df(
        """
        SELECT f.flight_id, al.iata_code || ' ' || f.flight_number AS flight, f.flight_date,
               o.iata_code || ' → ' || d.iata_code AS route, f.status,
               COALESCE((SELECT SUM(delay_minutes) FROM delay WHERE flight_id = f.flight_id), 0) AS total_delay_min,
               (SELECT reason_code FROM cancellation WHERE flight_id = f.flight_id) AS cancel_reason
        FROM flight f
        JOIN airline al ON al.airline_id = f.airline_id
        JOIN airport o  ON o.airport_id  = f.origin_airport_id
        JOIN airport d  ON d.airport_id  = f.dest_airport_id
        WHERE f.flight_id = %s
        """,
        (flight_id,),
    )
    if df.empty:
        st.warning(f"No flight with ID {flight_id}.")
        return None
    table(df)
    return df.iloc[0]


# ------------------------------------------------------------------ page: dashboard
def page_dashboard():
    st.title("✈️ FlightScope")
    st.markdown('<div class="fs-sub">Flight performance analytics powered by PostgreSQL and an LLM agent</div>', unsafe_allow_html=True)

    counts = query_one(
        """
        SELECT (SELECT COUNT(*) FROM flight), (SELECT COUNT(*) FROM airline), (SELECT COUNT(*) FROM airport),
               (SELECT COUNT(*) FROM aircraft), (SELECT COUNT(*) FROM delay), (SELECT COUNT(*) FROM cancellation),
               (SELECT ROUND(100.0 * COUNT(*) FILTER (WHERE status = 'On Time')
                       / NULLIF(COUNT(*) FILTER (WHERE status <> 'Scheduled'), 0), 1) FROM flight),
               (SELECT ROUND(AVG(delay_minutes), 1) FROM delay)
        """
    )
    c = st.columns(4)
    c[0].metric("Flights", f"{counts[0]:,}", border=True)
    c[1].metric("Airlines · Airports", f"{counts[1]} · {counts[2]}", border=True)
    c[2].metric("On-time rate", f"{counts[6]}%", border=True)
    c[3].metric("Avg recorded delay", f"{counts[7]} min", border=True)
    c = st.columns(4)
    c[0].metric("Aircraft", f"{counts[3]:,}", border=True)
    c[1].metric("Delay records", f"{counts[4]:,}", border=True)
    c[2].metric("Cancellations", f"{counts[5]:,}", border=True)
    dmin, dmax = date_range()
    c[3].metric("Data covers", f"{dmin:%b %d} – {dmax:%b %d, %Y}", border=True)

    left, right = st.columns(2)
    with left:
        st.subheader("Flights by status")
        df = query_df("SELECT status, COUNT(*) AS flights FROM flight GROUP BY status ORDER BY flights DESC")
        st.bar_chart(df, x="status", y="flights", horizontal=True, sort="-flights", height=280)
    with right:
        st.subheader("Delay minutes by cause")
        df = query_df(
            "SELECT delay_category AS cause, SUM(delay_minutes) AS total_minutes "
            "FROM delay GROUP BY delay_category ORDER BY total_minutes DESC"
        )
        st.bar_chart(df, x="cause", y="total_minutes", horizontal=True, sort="-total_minutes", height=280)

    st.subheader("Monthly flights by status")
    df = query_df(
        """
        SELECT TO_CHAR(DATE_TRUNC('month', flight_date), 'YYYY-MM') AS month, status, COUNT(*) AS flights
        FROM flight GROUP BY 1, 2 ORDER BY 1
        """
    )
    st.bar_chart(df, x="month", y="flights", color="status", horizontal=True, height=260)

    st.info("Use the sidebar: **Ask FlightScope** to ask questions in plain English, **Flight Search** to browse "
            "flights, **Analytics** for ready-made reports, and **Manage Data** to add, update or delete records.")


# ------------------------------------------------------------------ page: agent
def page_agent():
    st.title("🤖 Ask FlightScope")
    st.markdown('<div class="fs-sub">Ask a question in plain English. The agent reads the schema, writes SQL, '
                'runs it on PostgreSQL through a read-only tool, verifies the result and explains it.</div>',
                unsafe_allow_html=True)

    api_key = os.getenv("GEMINI_API_KEY") or st.session_state.get("api_key", "")
    with st.sidebar:
        with st.expander("Agent settings", expanded=not api_key):
            st.session_state.api_key = st.text_input("Gemini API key", value=api_key, type="password",
                                                     help="Free key from aistudio.google.com. Can also be set in .env")
            st.session_state.model = st.text_input("Model", value=st.session_state.get("model", os.getenv("GEMINI_MODEL", "gemini-flash-latest")))
            if st.button("Clear conversation"):
                st.session_state.chat = []
    api_key = st.session_state.get("api_key", "")

    st.session_state.setdefault("chat", [])

    st.caption("Try one of the questions from our proposal:")
    cols = st.columns(2)
    clicked = None
    for i, q in enumerate(PHASE1_QUESTIONS):
        if cols[i % 2].button(q, key=f"ex{i}", width="stretch"):
            clicked = q

    for msg in st.session_state.chat:
        render_message(msg)

    question = st.chat_input("Ask about airlines, airports, delays, cancellations...") or clicked
    if not question:
        return
    if not api_key:
        st.error("Add a Gemini API key in the sidebar (Agent settings) or in the .env file first.")
        return

    user_msg = {"role": "user", "content": question}
    st.session_state.chat.append(user_msg)
    render_message(user_msg)

    from agent import run_agent  # imported lazily so the rest of the app works without google-genai

    history = [(m["question"], m["content"]) for m in st.session_state.chat if m["role"] == "assistant" and not m.get("error")]
    with st.chat_message("assistant", avatar="✈️"):
        with st.status("Agent working: asking Gemini...", expanded=True) as status:
            def on_event(text):
                status.update(label=f"Agent working: {text}")
                st.write(text)
            try:
                res = run_agent(question, api_key, st.session_state.get("model") or "gemini-flash-latest", history,
                                on_event=on_event)
                msg = {"role": "assistant", "question": question, "content": res.answer, "sql": res.sql,
                       "result": res.result, "steps": res.steps, "error": res.error}
                status.update(label="Done", state="complete", expanded=False)
            except Exception as e:
                msg = {"role": "assistant", "question": question, "content": f"The LLM request failed: {e}",
                       "sql": None, "result": None, "steps": [], "error": str(e)}
                status.update(label="Failed", state="error")
    st.session_state.chat.append(msg)
    st.rerun()


def render_message(msg):
    if msg["role"] == "user":
        with st.chat_message("user"):
            st.markdown(msg["content"])
        return
    with st.chat_message("assistant", avatar="✈️"):
        st.markdown(msg["content"])
        result = msg.get("result")
        if result and result.get("status") == "ok" and result["rows"]:
            df = pd.DataFrame(result["rows"], columns=result["columns"])
            table(df, height=min(38 * (len(df) + 1) + 4, 360))
        if msg.get("sql"):
            show_sql(msg["sql"], "SQL generated by the agent")
        if msg.get("steps"):
            with st.expander(f"Agent trace ({len(msg['steps'])} tool calls)"):
                for i, s in enumerate(msg["steps"], 1):
                    out = s.output
                    if s.tool == "get_database_schema":
                        summary = f"{len(out.get('tables', {}))} tables, data {out.get('data_range', {}).get('first_flight_date')} → {out.get('data_range', {}).get('last_flight_date')}"
                    elif s.tool == "execute_sql":
                        summary = (f"{out.get('row_count')} rows" if out.get("status") == "ok" else f"error: {out.get('error')}")
                    else:
                        summary = f"{out.get('status', '').upper()}" + (f" – {'; '.join(out['issues'])}" if out.get("issues") else "")
                    st.markdown(f"**{i}. `{s.tool}`** · {summary} <span class='fs-step'>({s.seconds}s)</span>", unsafe_allow_html=True)
                    if s.tool in ("execute_sql", "verify_result") and s.args.get("query"):
                        st.code(s.args["query"], language="sql")


# ------------------------------------------------------------------ page: flight search
def page_search():
    st.title("🔎 Flight Search")
    st.markdown('<div class="fs-sub">Filter flights by airline, route, date and status.</div>', unsafe_allow_html=True)

    al, ap = airlines(), airports()
    ap_opts = {airport_label(r): r.airport_id for r in ap.itertuples()}
    al_opts = {f"{r.iata_code} - {r.name}": r.airline_id for r in al.itertuples()}
    dmin, dmax = date_range()

    with st.container(border=True):
        c = st.columns(3)
        sel_al = c[0].multiselect("Airline", list(al_opts))
        origin = c[1].selectbox("From", ["Any"] + list(ap_opts))
        dest = c[2].selectbox("To", ["Any"] + list(ap_opts))
        c = st.columns(3)
        dates = c[0].date_input("Dates", (dmin, dmax), min_value=dmin, max_value=dmax)
        sel_st = c[1].multiselect("Status", STATUSES)
        fno = c[2].text_input("Flight number contains")

    where, params = ["TRUE"], []
    if sel_al:
        where.append("f.airline_id = ANY(%s)"); params.append([al_opts[a] for a in sel_al])
    if origin != "Any":
        where.append("f.origin_airport_id = %s"); params.append(ap_opts[origin])
    if dest != "Any":
        where.append("f.dest_airport_id = %s"); params.append(ap_opts[dest])
    if isinstance(dates, (list, tuple)) and len(dates) == 2:
        where.append("f.flight_date BETWEEN %s AND %s"); params += [dates[0], dates[1]]
    if sel_st:
        where.append("f.status = ANY(%s)"); params.append(sel_st)
    if fno.strip():
        where.append("f.flight_number ILIKE %s"); params.append(f"%{fno.strip()}%")

    sql = f"""
        SELECT f.flight_id, al.iata_code || ' ' || f.flight_number AS flight, f.flight_date,
               o.iata_code AS origin, d.iata_code AS dest,
               TO_CHAR(f.scheduled_departure AT TIME ZONE o.timezone, 'HH24:MI') AS sched_dep_local,
               TO_CHAR(f.actual_departure   AT TIME ZONE o.timezone, 'HH24:MI') AS actual_dep_local,
               TO_CHAR(f.scheduled_arrival  AT TIME ZONE d.timezone, 'HH24:MI') AS sched_arr_local,
               f.status, COALESCE(dl.total_delay, 0) AS total_delay_min, ac.tail_number
        FROM flight f
        JOIN airline al ON al.airline_id = f.airline_id
        JOIN airport o  ON o.airport_id  = f.origin_airport_id
        JOIN airport d  ON d.airport_id  = f.dest_airport_id
        LEFT JOIN aircraft ac ON ac.aircraft_id = f.aircraft_id
        LEFT JOIN (SELECT flight_id, SUM(delay_minutes) AS total_delay FROM delay GROUP BY flight_id) dl
               ON dl.flight_id = f.flight_id
        WHERE {' AND '.join(where)}
        ORDER BY f.flight_date, f.scheduled_departure
        LIMIT 500
    """
    df = query_df(sql, params)
    st.markdown(f"**{len(df)} flight(s)** found" + (" (showing first 500)" if len(df) == 500 else ""))
    table(df, height=380)
    show_sql(sql)

    if not df.empty:
        st.subheader("Flight details")
        fid = st.selectbox("Pick a flight", df["flight_id"],
                           format_func=lambda i: f"#{i} · " + " · ".join(map(str, df.loc[df.flight_id == i, ["flight", "flight_date", "origin", "dest"]].iloc[0])))
        c1, c2 = st.columns(2)
        with c1:
            info = query_df(
                """
                SELECT al.name AS airline, f.flight_number, f.flight_date, o.name AS origin, d.name AS destination,
                       ac.tail_number, ac.manufacturer || ' ' || ac.model AS aircraft, ac.capacity, f.status
                FROM flight f JOIN airline al ON al.airline_id = f.airline_id
                JOIN airport o ON o.airport_id = f.origin_airport_id JOIN airport d ON d.airport_id = f.dest_airport_id
                LEFT JOIN aircraft ac ON ac.aircraft_id = f.aircraft_id WHERE f.flight_id = %s
                """, (int(fid),))
            st.dataframe(info.T.rename(columns={0: "value"}).astype(str), width="stretch")
        with c2:
            st.markdown("**Delay records**")
            table(query_df("SELECT delay_id, delay_category, delay_minutes, recorded_at FROM delay WHERE flight_id = %s ORDER BY delay_id", (int(fid),)))
            canc = query_df("SELECT reason_code, cancelled_at FROM cancellation WHERE flight_id = %s", (int(fid),))
            if not canc.empty:
                st.markdown(f"**Cancelled** – reason {REASONS[canc.reason_code[0]]} at {canc.cancelled_at[0]}")


# ------------------------------------------------------------------ page: analytics
def page_analytics():
    st.title("📊 Analytics")
    st.markdown('<div class="fs-sub">Ready-made reports for the questions in our proposal. Each one shows the SQL it runs.</div>', unsafe_allow_html=True)

    tabs = st.tabs(["Airline delays by month", "Route delays", "Compare airlines", "Cancellations by airport",
                    "Cancellation reasons", "Worst routes", "Best on-time airports"])
    al, ap = airlines(), airports()

    with tabs[0]:
        months = query_df("SELECT DISTINCT TO_CHAR(flight_date, 'YYYY-MM') AS m FROM flight ORDER BY 1")["m"].tolist()
        m = st.selectbox("Month", months, index=0)
        sql = """
            SELECT a.name AS airline, COUNT(d.delay_id) AS delay_count, ROUND(AVG(d.delay_minutes), 2) AS avg_delay_minutes
            FROM airline a JOIN flight f ON a.airline_id = f.airline_id JOIN delay d ON f.flight_id = d.flight_id
            WHERE TO_CHAR(f.flight_date, 'YYYY-MM') = %s
            GROUP BY a.name ORDER BY avg_delay_minutes DESC
        """
        df = query_df(sql, (m,))
        c1, c2 = st.columns([3, 2])
        c1.bar_chart(df, x="airline", y="avg_delay_minutes", horizontal=True, sort="-avg_delay_minutes", height=380)
        with c2:
            table(df)
        show_sql(sql)

    with tabs[1]:
        opts = {airport_label(r): r.iata_code for r in ap.itertuples()}
        keys = list(opts)
        c = st.columns(3)
        o = c[0].selectbox("Origin", keys, index=next((i for i, k in enumerate(keys) if k.startswith("PHX")), 0))
        d = c[1].selectbox("Destination", keys, index=next((i for i, k in enumerate(keys) if k.startswith("LAX")), 1))
        mins = c[2].slider("Delayed more than (minutes)", 0, 180, 30, 5)
        sql = """
            SELECT f.flight_id, f.flight_number, f.flight_date, a.name AS airline, SUM(dl.delay_minutes) AS total_delay_minutes
            FROM flight f JOIN airline a ON f.airline_id = a.airline_id
            JOIN airport o ON f.origin_airport_id = o.airport_id JOIN airport ds ON f.dest_airport_id = ds.airport_id
            JOIN delay dl ON f.flight_id = dl.flight_id
            WHERE o.iata_code = %s AND ds.iata_code = %s
            GROUP BY f.flight_id, f.flight_number, f.flight_date, a.name
            HAVING SUM(dl.delay_minutes) > %s
            ORDER BY f.flight_date
        """
        df = query_df(sql, (opts[o], opts[d], mins))
        st.markdown(f"**{len(df)} flight(s)** from {opts[o]} to {opts[d]} delayed more than {mins} minutes")
        table(df)
        show_sql(sql)

    with tabs[2]:
        names = al["name"].tolist()
        c = st.columns(2)
        a1 = c[0].selectbox("Airline 1", names, index=names.index("American Airlines") if "American Airlines" in names else 0)
        a2 = c[1].selectbox("Airline 2", names, index=names.index("Southwest Airlines") if "Southwest Airlines" in names else 1)
        sql = """
            SELECT a.name AS airline,
                   COUNT(DISTINCT f.flight_id) AS flights,
                   COUNT(d.delay_id) AS delay_count,
                   ROUND(AVG(d.delay_minutes), 2) AS avg_delay_minutes,
                   ROUND(AVG(EXTRACT(EPOCH FROM (f.actual_departure - f.scheduled_departure)) / 60)::numeric, 2) AS avg_departure_delay_min,
                   ROUND(100.0 * COUNT(DISTINCT f.flight_id) FILTER (WHERE f.status = 'On Time')
                         / NULLIF(COUNT(DISTINCT f.flight_id) FILTER (WHERE f.status <> 'Scheduled'), 0), 1) AS on_time_pct
            FROM airline a JOIN flight f ON a.airline_id = f.airline_id
            LEFT JOIN delay d ON f.flight_id = d.flight_id
            WHERE a.name IN (%s, %s)
            GROUP BY a.name ORDER BY avg_delay_minutes DESC
        """
        df = query_df(sql, (a1, a2))
        table(df)
        if len(df) == 2:
            st.bar_chart(df, x="airline", y=["avg_delay_minutes", "avg_departure_delay_min"], stack=False, height=280)
        show_sql(sql)

    with tabs[3]:
        months = ["All months"] + query_df("SELECT DISTINCT TO_CHAR(flight_date, 'YYYY-MM') AS m FROM flight ORDER BY 1")["m"].tolist()
        m = st.selectbox("Month ", months, index=len(months) - 1)
        sql = """
            SELECT ap.iata_code AS airport, ap.name AS airport_name, COUNT(c.cancellation_id) AS cancellations
            FROM airport ap JOIN flight f ON ap.airport_id = f.origin_airport_id
            JOIN cancellation c ON f.flight_id = c.flight_id
            WHERE (%s = 'All months' OR TO_CHAR(f.flight_date, 'YYYY-MM') = %s)
            GROUP BY ap.iata_code, ap.name ORDER BY cancellations DESC LIMIT 10
        """
        df = query_df(sql, (m, m))
        c1, c2 = st.columns([3, 2])
        c1.bar_chart(df, x="airport", y="cancellations", sort="-cancellations", height=340)
        with c2:
            table(df)
        show_sql(sql)

    with tabs[4]:
        sql = """
            SELECT c.reason_code,
                   CASE c.reason_code WHEN 'A' THEN 'Carrier' WHEN 'B' THEN 'Weather'
                                      WHEN 'C' THEN 'National Air System' WHEN 'D' THEN 'Security' END AS reason,
                   COUNT(*) AS cancellations,
                   ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1) AS pct_of_total
            FROM cancellation c GROUP BY c.reason_code ORDER BY cancellations DESC
        """
        df = query_df(sql)
        c1, c2 = st.columns([3, 2])
        c1.bar_chart(df, x="reason", y="cancellations", sort="-cancellations", height=300)
        with c2:
            table(df)
        show_sql(sql)

    with tabs[5]:
        min_flights = st.slider("Only routes with at least this many delay records", 1, 10, 3)
        sql = """
            SELECT o.iata_code || ' → ' || ds.iata_code AS route, COUNT(d.delay_id) AS delay_records,
                   ROUND(AVG(d.delay_minutes), 2) AS avg_delay_minutes
            FROM flight f JOIN airport o ON o.airport_id = f.origin_airport_id
            JOIN airport ds ON ds.airport_id = f.dest_airport_id JOIN delay d ON d.flight_id = f.flight_id
            GROUP BY route HAVING COUNT(d.delay_id) >= %s
            ORDER BY avg_delay_minutes DESC LIMIT 10
        """
        df = query_df(sql, (min_flights,))
        c1, c2 = st.columns([3, 2])
        c1.bar_chart(df, x="route", y="avg_delay_minutes", horizontal=True, sort="-avg_delay_minutes", height=340)
        with c2:
            table(df)
        show_sql(sql)

    with tabs[6]:
        n = st.slider("How many airports", 3, 15, 5)
        sql = """
            SELECT ap.iata_code AS airport, ap.city,
                   COUNT(*) AS departures,
                   COUNT(*) FILTER (WHERE f.status = 'On Time') AS on_time,
                   ROUND(100.0 * COUNT(*) FILTER (WHERE f.status = 'On Time') / COUNT(*), 1) AS on_time_pct
            FROM flight f JOIN airport ap ON ap.airport_id = f.origin_airport_id
            WHERE f.status <> 'Scheduled'
            GROUP BY ap.iata_code, ap.city HAVING COUNT(*) >= 20
            ORDER BY on_time_pct DESC, departures DESC LIMIT %s
        """
        df = query_df(sql, (n,))
        c1, c2 = st.columns([3, 2])
        c1.bar_chart(df, x="airport", y="on_time_pct", sort="-on_time_pct", height=320)
        with c2:
            table(df)
        show_sql(sql)


# ------------------------------------------------------------------ page: manage data
def page_manage():
    st.title("🛠️ Manage Data")
    st.markdown('<div class="fs-sub">Add, edit and delete delay records, update flight status and record cancellations. '
                'All database constraints from Phase 2 are enforced.</div>', unsafe_allow_html=True)

    if "flash" in st.session_state:
        kind, text = st.session_state.pop("flash")
        getattr(st, kind)(text)

    fid = int(st.number_input("Flight ID", min_value=1, value=st.session_state.get("manage_fid", 5000), step=1))
    st.session_state.manage_fid = fid
    flight = flight_card(fid)
    if flight is None:
        return

    t1, t2, t3, t4 = st.tabs(["➕ Add delay", "✏️ Edit / delete delay", "🔄 Update status", "⛔ Record cancellation"])

    with t1:
        with st.form("add_delay", clear_on_submit=True):
            c = st.columns(2)
            cat = c[0].selectbox("Delay category", DELAY_CATEGORIES)
            mins = c[1].number_input("Delay minutes", value=45, step=5,
                                     help="Must be greater than 0 (CHECK constraint)")
            mark = st.checkbox("Also set flight status to 'Delayed'", value=True)
            if st.form_submit_button("Insert delay", type="primary"):
                stmts = [("INSERT INTO delay (flight_id, delay_category, delay_minutes) VALUES (%s, %s, %s)", (fid, cat, int(mins)))]
                if mark:
                    stmts.append(("UPDATE flight SET status = 'Delayed' WHERE flight_id = %s AND status <> 'Cancelled'", (fid,)))
                try:
                    db.execute(stmts)
                    st.session_state.flash = ("success", f"Inserted a {int(mins)}-minute {cat} delay for flight {fid}.")
                except Exception as e:
                    st.session_state.flash = ("error", f"Insert rejected by PostgreSQL: {friendly_error(e)}")
                st.rerun()

    with t2:
        delays = query_df("SELECT delay_id, delay_category, delay_minutes, recorded_at FROM delay WHERE flight_id = %s ORDER BY delay_id", (fid,))
        if delays.empty:
            st.info("This flight has no delay records. Add one in the first tab.")
        else:
            table(delays)
            did = st.selectbox("Delay record", delays["delay_id"],
                               format_func=lambda i: f"#{i} · {delays.loc[delays.delay_id == i, 'delay_category'].iloc[0]} · {delays.loc[delays.delay_id == i, 'delay_minutes'].iloc[0]} min")
            row = delays[delays.delay_id == did].iloc[0]
            with st.form("edit_delay"):
                c = st.columns(2)
                new_cat = c[0].selectbox("Category", DELAY_CATEGORIES, index=DELAY_CATEGORIES.index(row.delay_category))
                new_min = c[1].number_input("Minutes", value=int(row.delay_minutes), step=5)
                b1, b2 = st.columns(2)
                save = b1.form_submit_button("Save changes", type="primary", width="stretch")
                delete = b2.form_submit_button("Delete this delay", width="stretch")
            if save:
                try:
                    db.execute(("UPDATE delay SET delay_category = %s, delay_minutes = %s WHERE delay_id = %s", (new_cat, int(new_min), int(did))))
                    st.session_state.flash = ("success", f"Updated delay #{did}.")
                except Exception as e:
                    st.session_state.flash = ("error", f"Update rejected by PostgreSQL: {friendly_error(e)}")
                st.rerun()
            if delete:
                db.execute(("DELETE FROM delay WHERE delay_id = %s", (int(did),)))
                st.session_state.flash = ("success", f"Deleted delay #{did}.")
                st.rerun()

    with t3:
        with st.form("status"):
            new_status = st.selectbox("New status", STATUSES, index=STATUSES.index(flight.status))
            if st.form_submit_button("Update status", type="primary"):
                try:
                    db.execute(("UPDATE flight SET status = %s WHERE flight_id = %s", (new_status, fid)))
                    st.session_state.flash = ("success", f"Flight {fid}: status changed from '{flight.status}' to '{new_status}'.")
                except Exception as e:
                    st.session_state.flash = ("error", f"Update rejected by PostgreSQL: {friendly_error(e)}")
                st.rerun()

    with t4:
        existing = query_df("SELECT cancellation_id, reason_code, cancelled_at FROM cancellation WHERE flight_id = %s", (fid,))
        if not existing.empty:
            st.warning(f"This flight is already cancelled (reason {REASONS[existing.reason_code[0]]}). "
                       "A flight can be cancelled only once (UNIQUE flight_id).")
            table(existing)
            if st.button("Undo cancellation (delete record, set status to Scheduled)"):
                db.execute([("DELETE FROM cancellation WHERE flight_id = %s", (fid,)),
                            ("UPDATE flight SET status = 'Scheduled', actual_departure = NULL, actual_arrival = NULL WHERE flight_id = %s", (fid,))])
                st.session_state.flash = ("success", f"Cancellation for flight {fid} removed.")
                st.rerun()
        with st.form("cancel"):
            reason = st.selectbox("Reason", list(REASONS), format_func=REASONS.get)
            if st.form_submit_button("Cancel flight", type="primary"):
                try:
                    db.execute([
                        ("INSERT INTO cancellation (flight_id, reason_code, cancelled_at) VALUES (%s, %s, NOW())", (fid, reason)),
                        ("UPDATE flight SET status = 'Cancelled' WHERE flight_id = %s", (fid,)),
                    ])
                    st.session_state.flash = ("success", f"Flight {fid} cancelled ({REASONS[reason]}).")
                except Exception as e:
                    st.session_state.flash = ("error", f"Rejected by PostgreSQL: {friendly_error(e)}")
                st.rerun()


# ------------------------------------------------------------------ navigation
PAGES = {
    "🏠 Dashboard": page_dashboard,
    "🤖 Ask FlightScope": page_agent,
    "🔎 Flight Search": page_search,
    "📊 Analytics": page_analytics,
    "🛠️ Manage Data": page_manage,
}

with st.sidebar:
    st.markdown("## ✈️ FlightScope")
    st.caption("CSE 412 · Group 31")
    page = st.radio("Navigate", list(PAGES), label_visibility="collapsed", key="page")
    st.divider()

try:
    PAGES[page]()
except Exception as e:
    import psycopg2
    if isinstance(e, psycopg2.OperationalError):
        st.error(f"Could not reach the database: {friendly_error(e)}")
        st.caption("Check DATABASE_URL in your .env file and that PostgreSQL is running.")
    else:
        st.exception(e)
