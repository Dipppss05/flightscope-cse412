"""FlightScope LLM agent: a small hand-written agent loop over Gemini function calling.

User question -> Gemini -> tool call(s) -> PostgreSQL -> tool result -> Gemini -> ... -> answer
"""
import os
import time
from dataclasses import dataclass, field

from google import genai
from google.genai import types

import tools

DEFAULT_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")
MAX_STEPS = 10

SYSTEM_PROMPT = """You are FlightScope, a flight-analytics assistant. You answer questions about
airlines, airports, aircraft, flights, delays and cancellations stored in a PostgreSQL database.

You never invent data. You only learn facts by calling tools:
1. get_database_schema() - call it first for every new question, so you use real table/column names.
2. execute_sql(query) - run ONE PostgreSQL SELECT statement (read-only; writes are rejected).
3. verify_result(query) - after every execute_sql, verify the result of that same query.
   If the status is "fail", fix the SQL and try again (at most 3 attempts).

SQL guidelines:
- Join airport twice for routes (origin and destination), e.g. o.iata_code = 'PHX', d.iata_code = 'LAX'.
- Match airlines/airports by IATA code or with ILIKE on the name.
- For month words like "July" use the year from the data range returned by get_database_schema.
  "Last month" means the latest month in the data; say which month you used.
- Give readable column aliases, round averages with ROUND(x::numeric, 2), and ORDER BY the main measure.
- Add LIMIT for "top N" questions.

Final answer (after a passing verification):
- 2-5 sentences in plain English with the key numbers. The app already shows the table and the SQL,
  so do not repeat the whole table or the SQL.
- If you made an assumption (e.g. which month "last month" is), state it in one short sentence.
- If the question cannot be answered from this database, say so and suggest a related question it can answer.
"""

FUNCTION_DECLARATIONS = [
    types.FunctionDeclaration(
        name="get_database_schema",
        description="Returns the FlightScope database schema: tables, columns with types, primary keys, "
        "foreign keys, CHECK constraints, the date range of the data, and the meaning of coded values.",
    ),
    types.FunctionDeclaration(
        name="execute_sql",
        description="Executes one read-only PostgreSQL SELECT query and returns columns and rows "
        "(max 200 rows, 5 second timeout) or an error message.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={"query": types.Schema(type=types.Type.STRING, description="A single PostgreSQL SELECT statement.")},
            required=["query"],
        ),
    ),
    types.FunctionDeclaration(
        name="verify_result",
        description="Verifies the result that execute_sql returned for a query: checks for errors, empty "
        "results, all-NULL columns, duplicate rows and out-of-range values. Returns pass, warning or fail with issues.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "query": types.Schema(type=types.Type.STRING, description="The exact SQL query that was executed."),
                "result_summary": types.Schema(type=types.Type.STRING, description="Optional short summary of the result."),
            },
            required=["query"],
        ),
    ),
]


@dataclass
class Step:
    tool: str
    args: dict
    output: dict
    seconds: float


@dataclass
class AgentResult:
    answer: str
    steps: list = field(default_factory=list)
    sql: str | None = None
    result: dict | None = None
    error: str | None = None


def _dispatch(name: str, args: dict, state: dict) -> dict:
    if name == "get_database_schema":
        return tools.get_database_schema()
    if name == "execute_sql":
        return tools.execute_sql(args.get("query", ""), state=state)
    if name == "verify_result":
        return tools.verify_result(args.get("query", ""), state=state)
    return {"status": "error", "error": f"Unknown tool {name}"}


def run_agent(question: str, api_key: str, model: str = DEFAULT_MODEL, history=None, on_event=None) -> AgentResult:
    """Run the agent loop for one user question.

    history: optional list of (question, answer) pairs from earlier turns, for follow-up questions."""
    log = on_event or (lambda text: print(text, flush=True))
    # 60 s per request, and no silent retry loops on rate limits
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=60_000, retry_options=types.HttpRetryOptions(attempts=1)),
    )
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        tools=[types.Tool(function_declarations=FUNCTION_DECLARATIONS)],
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )

    contents = []
    for q, a in (history or [])[-3:]:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text=q)]))
        contents.append(types.Content(role="model", parts=[types.Part.from_text(text=a)]))
    contents.append(types.Content(role="user", parts=[types.Part.from_text(text=question)]))

    state = {"results": {}, "last_sql": None, "last_result": None}
    steps: list[Step] = []

    for step_no in range(1, MAX_STEPS + 1):
        log(f"Step {step_no}: waiting for Gemini ({model})...")
        t0 = time.time()
        response = client.models.generate_content(model=model, contents=contents, config=config)
        log(f"Gemini replied in {time.time() - t0:.1f}s")
        calls = response.function_calls or []

        if not calls:  # the model answered in text -> done
            return AgentResult(
                answer=(response.text or "").strip() or "I could not produce an answer.",
                steps=steps,
                sql=state["last_sql"],
                result=state["last_result"],
            )

        # keep the model's turn (includes thought signatures) and answer each tool call
        contents.append(response.candidates[0].content)
        reply_parts = []
        for call in calls:
            args = dict(call.args or {})
            t0 = time.time()
            log(f"Calling tool `{call.name}`")
            output = _dispatch(call.name, args, state)
            steps.append(Step(call.name, args, output, round(time.time() - t0, 2)))
            reply_parts.append(types.Part.from_function_response(name=call.name, response=output))
        contents.append(types.Content(role="user", parts=reply_parts))

    return AgentResult(
        answer="I stopped after too many steps without a verified answer. Try rephrasing the question.",
        steps=steps,
        sql=state["last_sql"],
        result=state["last_result"],
        error="max_steps",
    )
