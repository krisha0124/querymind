import { $, api, ApiError, chartOrTable, copyText, dataTable, fmt, h, hBarChart, initThemeToggle } from "/static/ui.js";

const EXAMPLES = [
  "Top 5 customers by total spend",
  "Revenue by product category",
  "How many orders were cancelled in each country?",
  "Monthly order count in 2025",
  "Which customers have never placed an order?",
  "Average order value by country, highest first",
];
const HISTORY_KEY = "querymind.history";
const NUMERIC = /^-?\d+(\.\d+)?$/;

const form = $("#ask-form");
const input = $("#question");
const askBtn = $("#ask-btn");
const resultHost = $("#result");

initThemeToggle($("#theme-toggle"));

// ---------------------------------------------------------------- startup
api("/info").then(({ data }) => {
  $("#model-badge").textContent = `${data.model} · read-only`;
}).catch(() => { $("#model-badge").textContent = "API unavailable"; });

api("/schema").then(({ data }) => renderSchema(data)).catch(() => {
  $("#schema").replaceChildren(h("div", { class: "hint error", text: "Could not load the schema." }));
});

$("#examples").append(...EXAMPLES.map((q) => h("button", {
  type: "button", class: "chip", text: q, onclick: () => { input.value = q; ask(); },
})));

form.addEventListener("submit", (e) => { e.preventDefault(); ask(); });
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); ask(); }
});
$("#clear-history").addEventListener("click", () => { localStorage.removeItem(HISTORY_KEY); renderHistory(); });
renderHistory();

// ---------------------------------------------------------------- asking
let inFlight = false;
async function ask() {
  const question = input.value.trim();
  if (!question || inFlight) return;
  inFlight = true;
  askBtn.disabled = true;
  askBtn.replaceChildren(h("span", { class: "spinner", "aria-hidden": "true" }), h("span", { text: "Thinking" }));
  resultHost.classList.add("loading-frame");
  const started = performance.now();
  try {
    const { data } = await api("/query", { method: "POST", body: { question } });
    const seconds = (performance.now() - started) / 1000;
    renderResult(data, seconds);
    pushHistory(question, data.status);
  } catch (err) {
    renderError(err, question);
  } finally {
    inFlight = false;
    askBtn.disabled = false;
    askBtn.replaceChildren(h("span", { class: "btn-label", text: "Ask" }));
    resultHost.classList.remove("loading-frame");
  }
}

// ---------------------------------------------------------------- rendering
const STATUS = {
  ok: { cls: "good", title: "Answered", text: "The query passed every safety check and ran on the read-only connection." },
  blocked: { cls: "critical", title: "Blocked by the injection screen",
    text: "The question looked like an attempt to manipulate the assistant, so it was never sent to the model." },
  refused: { cls: "warning", title: "The model declined",
    text: "The question can't be answered from the available data, or asks for something not allowed." },
  failed: { cls: "critical", title: "No safe query could be produced",
    text: "Every attempt was rejected by the validator or the database, even after feeding the errors back." },
};

function renderResult(data, seconds) {
  const st = STATUS[data.status] || STATUS.failed;
  const cards = [];

  cards.push(h("section", { class: "card" },
    h("div", { class: "result-head" },
      h("div", { class: "question", text: data.question }),
      h("span", { class: `badge ${st.cls}`, text: st.title }),
      h("span", { class: "timing", text: `${seconds.toFixed(1)} s` }),
    ),
    data.status === "ok" ? null : h("div", { class: `banner ${st.cls}`, style: { marginTop: "14px" } },
      h("div", { class: "banner-icon", "aria-hidden": "true", text: st.cls === "warning" ? "!" : "✕" }),
      h("div", {},
        h("strong", { text: st.title }),
        h("span", { class: "muted", text: st.text }),
        data.reasons?.length ? h("div", { class: "reasons" },
          data.reasons.map((r) => h("span", { class: "reason", text: r.replaceAll("_", " ") }))) : null,
      ),
    ),
  ));

  if (data.status === "ok") cards.push(answerCard(data));
  if (data.sql_pretty || data.sql) cards.push(sqlCard(data.sql_pretty || data.sql));
  if (data.attempts?.length > 1 || data.attempts?.some((a) => a.error)) cards.push(attemptsCard(data.attempts));

  resultHost.replaceChildren(h("div", { class: "stack" }, cards));
}

function answerCard(data) {
  const { columns, rows } = data;
  const card = h("section", { class: "card" });
  const head = h("div", { class: "card-head" },
    h("div", {},
      h("h2", { text: "Answer" }),
      h("p", { class: "card-sub", text: `${fmt.int(data.row_count)} row${data.row_count === 1 ? "" : "s"}${data.truncated ? ` · showing the first ${data.row_count} (row limit)` : ""}` }),
    ),
  );
  const controls = h("div", { class: "row" });
  head.append(controls);
  card.append(head);

  if (!rows.length) {
    card.append(h("div", { class: "empty", text: "The query ran but returned no rows." }));
    return card;
  }

  const numericCol = columns.map((_, i) => rows.every((r) => r[i] == null || typeof r[i] === "number" || NUMERIC.test(String(r[i]))));
  const objects = rows.map((r) => Object.fromEntries(columns.map((c, i) => [c, r[i]])));
  const table = () => dataTable(
    columns.map((c, i) => ({ key: c, label: c, numeric: numericCol[i], format: (v) => formatCell(v, numericCol[i]) })),
    objects,
  );

  // A single number gets a hero figure.
  if (rows.length === 1 && columns.length === 1 && numericCol[0]) {
    card.append(h("div", { class: "hero-answer" },
      h("div", { class: "hero", text: formatCell(rows[0][0], true) }),
      h("div", { class: "hero-label", text: humanize(columns[0]) }),
    ));
    return card;
  }

  // label + number with a handful of rows: offer a bar chart.
  const chartable = columns.length === 2 && !numericCol[0] && numericCol[1] && rows.length >= 2 && rows.length <= 30;
  const host = h("div");
  card.append(host);
  controls.append(h("button", { class: "btn sm", type: "button", text: "Download CSV", onclick: () => downloadCsv(columns, rows) }));
  if (chartable) {
    const chartControls = h("div");
    controls.prepend(chartControls);
    chartOrTable(host, chartControls, (el) => {
      const title = h("div", { class: "small muted", style: { marginBottom: "6px" }, text: `${humanize(columns[1])} by ${humanize(columns[0])}` });
      const plot = h("div");
      el.append(title, plot);
      hBarChart(plot, rows.map((r) => ({ label: String(r[0]), value: Number(r[1]) })), {
        format: (v) => (Math.abs(v) >= 10000 ? fmt.compact(v) : fmt.num(v, Number.isInteger(v) ? 0 : 2)),
        ariaLabel: `${humanize(columns[1])} by ${humanize(columns[0])}`,
      });
    }, table);
  } else {
    host.append(table());
  }
  return card;
}

function sqlCard(sql) {
  return h("section", { class: "card" },
    h("div", { class: "card-head" },
      h("div", {}, h("h2", { text: "Generated SQL" }), h("p", { class: "card-sub", text: "Validated and rewritten before it ran" })),
      h("button", { class: "btn sm", type: "button", text: "Copy", onclick: () => copyText(sql) }),
    ),
    h("pre", { class: "code" }, highlightSql(sql)),
  );
}

function attemptsCard(attempts) {
  return h("section", { class: "card" },
    h("div", { class: "card-head" }, h("div", {},
      h("h2", { text: "How it got there" }),
      h("p", { class: "card-sub", text: "Each rejected attempt was sent back to the model with the error" }),
    )),
    h("ol", { class: "attempts" }, attempts.map((a, i) => h("li", {},
      h("span", { class: `step ${a.error ? "err" : "ok"}`, text: String(i + 1) }),
      h("div", {},
        h("div", { text: a.error ? `Attempt ${i + 1} rejected` : `Attempt ${i + 1} succeeded` }),
        a.error ? h("div", { class: "err-text", text: a.error }) : null,
      ),
    ))),
  );
}

function renderError(err, question) {
  const message = err instanceof ApiError ? err.message : "Could not reach the QueryMind API.";
  resultHost.replaceChildren(h("section", { class: "card" },
    h("div", { class: "result-head" }, h("div", { class: "question", text: question })),
    h("div", { class: "banner critical", style: { marginTop: "14px" } },
      h("div", { class: "banner-icon", "aria-hidden": "true", text: "✕" }),
      h("div", {}, h("strong", { text: err.status === 503 ? "The language model is unavailable" : "Something went wrong" }),
        h("span", { class: "muted", text: message })),
    ),
  ));
}

function renderSchema(data) {
  const host = $("#schema");
  const tables = Object.entries(data.tables).sort(([a], [b]) => a.localeCompare(b));
  host.replaceChildren(
    ...tables.map(([name, cols], i) => h("details", { open: i < 2 },
      h("summary", {}, h("span", {}, name, h("span", { class: "muted small", text: `  ${Object.keys(cols).length} columns` }))),
      h("ul", {}, Object.entries(cols).map(([c, t]) => h("li", {}, h("code", { text: c }), h("span", { class: "type", text: t })))),
      ...data.foreign_keys.filter((fk) => fk[0] === name).map((fk) => h("div", { class: "fk", text: `${fk[1]} → ${fk[2]}.${fk[3]}` })),
    )),
    h("div", { class: "hidden-note", text: "Customer emails and phone numbers, and the admin tables, are hidden from the model and blocked by the validator and the database role." }),
  );
}

// ---------------------------------------------------------------- history
function pushHistory(question, status) {
  const items = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]").filter((i) => i.q !== question);
  items.unshift({ q: question, status, at: new Date().toISOString() });
  localStorage.setItem(HISTORY_KEY, JSON.stringify(items.slice(0, 12)));
  renderHistory();
}

function renderHistory() {
  const items = JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]");
  const list = $("#history");
  if (!items.length) { list.replaceChildren(h("li", { class: "empty-hist", text: "Questions you ask appear here." })); return; }
  const dotCls = { ok: "good", refused: "warning", blocked: "critical", failed: "critical" };
  list.replaceChildren(...items.map((i) => h("li", {}, h("button", {
    type: "button", title: `${i.status} · ${fmt.ago(i.at)}`,
    onclick: () => { input.value = i.q; ask(); },
  }, h("span", { class: `dot ${dotCls[i.status] || ""}`, "aria-label": i.status }), h("span", { text: i.q })))));
}

// ---------------------------------------------------------------- utils
function formatCell(v, numeric) {
  if (v == null) return "—";
  if (!numeric) return String(v);
  const n = Number(v);
  return Number.isInteger(n) ? fmt.int(n) : fmt.num(n, 2);
}

function humanize(col) {
  const s = col.replace(/^_col_\d+$/, "value").replaceAll("_", " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function downloadCsv(columns, rows) {
  const esc = (v) => (v == null ? "" : /[",\n]/.test(String(v)) ? `"${String(v).replaceAll('"', '""')}"` : String(v));
  const csv = [columns.map(esc).join(","), ...rows.map((r) => r.map(esc).join(","))].join("\n");
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
  const a = h("a", { href: url, download: "querymind-result.csv" });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const SQL_KW = new Set(("SELECT FROM WHERE GROUP BY ORDER HAVING LIMIT OFFSET JOIN LEFT RIGHT INNER OUTER FULL CROSS ON AS AND OR NOT " +
  "IN IS NULL WITH UNION ALL DISTINCT CASE WHEN THEN ELSE END ASC DESC OVER PARTITION BETWEEN LIKE ILIKE EXISTS FILTER INTERVAL").split(" "));

function highlightSql(sql) {
  const frag = document.createDocumentFragment();
  const re = /('(?:[^']|'')*')|("(?:[^"]|"")*")|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][A-Za-z0-9_]*)(\s*\()?|(\s+|.)/g;
  let m;
  while ((m = re.exec(sql))) {
    const [tok, str, quoted, num, word, paren] = m;
    if (str) frag.append(h("span", { class: "tok-str", text: str }));
    else if (quoted) frag.append(document.createTextNode(quoted));
    else if (num) frag.append(h("span", { class: "tok-num", text: num }));
    else if (word) {
      if (SQL_KW.has(word.toUpperCase())) frag.append(h("span", { class: "tok-kw", text: word }));
      else if (paren) frag.append(h("span", { class: "tok-fn", text: word }));
      else frag.append(document.createTextNode(word));
      if (paren) frag.append(document.createTextNode(paren));
    } else frag.append(document.createTextNode(tok));
  }
  return frag;
}
