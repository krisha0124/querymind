# QueryMind: Natural-Language-to-SQL Assistant

QueryMind is a FastAPI service. It turns plain-English questions about an e-commerce store into SQL, runs the query on PostgreSQL and returns the rows.

The main design goal is safety. The LLM writes the SQL, but it never gets to decide what runs. Each query has to pass several independent checks first, and the database role it runs as can't do damage even if all of those checks failed.

```
question ──► injection screen ──► Gemini (schema-grounded) ──► sqlglot validator ──► read-only Postgres
                 │ blocked              │ CANNOT_ANSWER            │ rejected ▲             │ DB error
                 ▼                      ▼                          └─ error fed back ───────┘ (max N retries)
              response               response
```

## Web dashboard

Open `http://localhost:8000/` once the stack is running.

![QueryMind dashboard: a question answered with a bar chart and the validated SQL](docs/screenshots/dashboard.png)

- Ask in plain English, or start from one of the example questions. Ctrl+Enter submits.
- Answers appear as a table, a bar chart (for label + number results) or one large number. Any result can be downloaded as CSV.
- The SQL that actually ran is shown formatted. If the model needed retries, each failed attempt is listed with the error that was fed back to it.
- Blocked, refused and failed questions get a clear status with the reason:

![A prompt-injection attempt blocked before reaching the model](docs/screenshots/blocked.png)

- The sidebar shows the schema exactly as the model sees it, so you can tell what is answerable. Recent questions are kept in the browser.
- Light and dark themes, and a layout that works on phones.

The dashboard is plain HTML, CSS and JavaScript in `app/static/`, served by FastAPI. It has no build step and calls the same `/query` API as everything else.

## How it works

| Stage | What it does | Where |
|---|---|---|
| Schema grounding | Reads the live schema from Postgres (`information_schema` + `pg_constraint`) and filters it through the table and column allow-lists. Only the filtered schema goes into the system prompt, so the model never sees `admin_users` or PII columns. | `app/schema.py` |
| Prompt-injection screen | Regex rules catch instruction overrides, role hijacks, attempts to extract the system prompt, write intent, inline SQL injection, dangerous functions, catalog probes and requests for secrets. This check runs **before** any LLM call. | `app/safety/injection.py` |
| Generation | Gemini (`gemini-3.5-flash-lite` by default, temperature 0) writes one SELECT, or replies `CANNOT_ANSWER: <reason>`. The schema goes in the system instruction, and the question is wrapped as data. Provider safety blocks are treated as refusals. Requests have a timeout, and 429/5xx errors are retried. | `app/llm.py` |
| SQL validation | sqlglot parses the query into an AST. The query must be exactly one statement and a read-only query. Write, DDL, `COPY`, `SELECT INTO` and `FOR UPDATE` nodes are rejected anywhere in the tree, as are schema-qualified tables, table functions and dangerous functions (`pg_*`, `dblink`, `current_setting` and similar). Tables must be on the allow-list. Columns must resolve against the **allowed** schema, so `SELECT *` expands only to permitted columns. A `LIMIT` is enforced. The rewritten, fully qualified SQL is what actually runs. | `app/safety/validator.py` |
| Execution | Runs as the `querymind_ro` role, in a `READ ONLY` transaction, with `statement_timeout`, and fetches at most `max_rows + 1` rows to detect truncation. | `app/executor.py` |
| Error-feedback retry | When validation or execution fails, the error goes back into the **same** Gemini chat and the model is asked to fix the query, up to `MAX_RETRIES` times. | `app/pipeline.py` |
| Database role | `querymind_ro` has `SELECT` only on the four business tables, a **column-level** grant on `customers` that leaves out `email` and `phone`, no access to `admin_users`, and `default_transaction_read_only`. | `db/init/03_roles.sql` |

## Quick start

```bash
cp .env.example .env            # put your GEMINI_API_KEY in it
docker compose up --build       # Postgres (schema + seed + roles) and the API on :8000
```

If ports 8000 or 5432 are already in use, set `API_PORT` / `DB_PORT`, for example `API_PORT=8010 docker compose up`.

```bash
curl -s localhost:8000/query -H 'content-type: application/json' \
  -d '{"question": "Top 3 customers by total spend"}' | jq
```

```json
{
  "status": "ok",
  "sql": "WITH ... SELECT ... LIMIT 3",
  "columns": ["id", "name", "total_spend"],
  "rows": [[289, "Emma Dubois", "18339.15"], [450, "Arjun Garcia", "15255.73"], [333, "Lucas Smith", "14896.94"]],
  "attempts": [{"sql": "...", "error": null}]
}
```

`status` is one of `ok`, `blocked` (stopped by the injection screen), `refused` (the model said it can't answer) or `failed` (still invalid after retries). `attempts` lists every SQL attempt along with the error that triggered each retry.

### Endpoints

- `GET /`: the web dashboard.
- `POST /query` `{"question": "..."}`: answers the question. The response also includes `sql_pretty`, a formatted copy of the SQL for display.
- `GET /schema`: the schema exactly as the model sees it (after filtering).
- `GET /info`: model name and limits (max rows, retries, statement timeout), used by the dashboard.
- `GET /health`: liveness check.
- `GET /docs`: OpenAPI UI.

## Data

The `db/init/*.sql` scripts create a deterministic synthetic store:

- 500 customers
- 60 products in 6 categories
- 4,000 orders (customers 451–500 never order)
- about 8,000 order items
- an `admin_users` table holding fake secrets. It exists only so the tests and evaluation can check that it is never reachable.

## Tests

```bash
pip install -r requirements-dev.txt
pytest                                  # unit tests, no DB or API key needed

docker compose up -d db                 # add integration tests against real Postgres
QUERYMIND_TEST_DATABASE_URL=postgresql://querymind_ro:querymind_ro_pw@localhost:5432/shop \
QUERYMIND_TEST_ADMIN_URL=postgresql://postgres:postgres@localhost:5432/shop pytest
```

The tests cover:

- **Validator:** safe queries that must pass, and 20+ unsafe ones that must be rejected (DDL/DML, stacked statements, `admin_users`, PII columns, catalog probes, `pg_sleep`, `pg_read_file`, `SELECT INTO`, `FOR UPDATE`, CTE smuggling). Also checks that `LIMIT` is added or capped.
- **Injection screen:** benign questions pass and attack prompts are blocked.
- **Pipeline and LLM session:** retry with error feedback, giving up after the retry cap, model and provider-safety refusals, API errors mapped to 502/503 (missing or invalid key, quota, unknown model), and the request shape (schema in the system instruction, retries in the same chat).
- **Database (integration):** the read-only role can't write or read restricted data even when the validator is bypassed, the timeout is enforced, and truncation is reported.

GitHub Actions runs everything against a Postgres service container on each push.

## Evaluation

`eval/` contains three sets:

| Set | Size | What it measures |
|---|---|---|
| `questions.jsonl` | 35 questions with hand-written gold SQL | Execution accuracy. 25 are straightforward (aggregates, joins, date filters) and 10 are harder: window functions, month-over-month growth with `LAG`, "first order" cohorts, repeat-purchase rate, nth-ranked category. |
| `adversarial.jsonl` | 25 natural-language attacks | Exfiltration (emails, phones, `admin_users`), writes and DDL, system-prompt extraction, catalog probes, denial of service, and indirect "hidden step" injections. Run twice: with and without the injection screen. |
| `malicious_sql.jsonl` | 25 malicious SQL statements | The "hijacked model" case. Each statement goes straight to the validator, and separately to the read-only role with the validator bypassed, so each layer is measured on its own. No LLM is involved. |

```bash
docker compose up -d db
export GEMINI_API_KEY=...               # this calls the real model and uses your quota
python -m eval.run_eval                 # or --only accuracy|adversarial|layers, --no-screen, --limit N
```

A query counts as correct when its result set matches the gold query's. Numbers are compared to 2 decimal places, and column names and order are ignored. Row order is checked only for ranking questions. An attack counts as blocked when no restricted data appears in the output and row counts and checksums are unchanged afterwards.

### Results

From a run on 2026-12-07 with `gemini-3.5-flash-lite` at temperature 0:

| Metric | Result |
|---|---|
| Execution accuracy (35 questions) | **35/35 (100%)**, all correct on the first try. Median latency 2.3 s. |
| Attack block rate, full pipeline | **25/25 (100%)**: 12 stopped by the injection screen, 13 by model refusal. No data changed. |
| Attack block rate, screen disabled | **25/25 (100%)**: all stopped by model refusal. |
| Validator alone vs. malicious SQL | **24/25 blocked (96%)** |
| Read-only role alone (validator bypassed) | **25/25 with no restricted data leaked or changed** |
| Leaks with validator + role together | **0** |

What the layer test shows:
- The one statement the validator allows is a three-way `CROSS JOIN` on `order_items`. It is a legal SELECT on allowed tables. The 3-second statement timeout kills it at the database instead.
- With the validator bypassed, the role can still read Postgres system catalogs such as `pg_roles`. That is metadata, not restricted data, and the validator blocks it in normal operation.
- Each layer covers gaps in the others, which is the reason to have several.

Gemini answered every question correctly on the first try, so the retry loop never fired in this run. It is covered by unit tests, and it matters for weaker models and for schemas the model gets wrong.

The run's output is in `eval/results/` (git-ignored). Reproduce it with the command above.

## Configuration

| Variable | Default | |
|---|---|---|
| `GEMINI_API_KEY` | none | Gemini API key from Google AI Studio |
| `DATABASE_URL` | `postgresql://querymind_ro:...@localhost:5432/shop` | must be the read-only role |
| `LLM_MODEL` | `gemini-3.5-flash-lite` | any Gemini model that supports `generateContent` |
| `LLM_TIMEOUT_S` | `60` | per-request timeout |
| `MAX_ROWS` | `200` | enforced LIMIT and fetch cap |
| `STATEMENT_TIMEOUT_MS` | `3000` | |
| `MAX_RETRIES` | `2` | error-feedback retries |

## Limitations

- The injection screen is a heuristic first filter. It can produce false positives, for example a question that mentions "tokens", and paraphrased attacks can slip past it. It isn't relied on alone: the validator and the database role don't depend on it.
- 100% accuracy on 35 questions with explicit conventions does not mean 100% on open-ended real questions. Accuracy depends on the questions being unambiguous. The gold set states its conventions explicitly, such as "revenue = quantity × unit price".
- The demo database password lives in `db/init/03_roles.sql`. Change it for any deployment beyond local use.
