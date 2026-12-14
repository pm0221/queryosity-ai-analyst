"""Screen-aware, task-oriented Copilot Agent for Queryosity."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from engine.glossary_manager import (
    add_saved_question,
    delete_glossary_term,
    delete_relationship,
    load_glossary,
    load_relationships,
    upsert_glossary_term,
    upsert_relationship,
)
from engine.llm_client import LLMClient
from engine.schema_engine import DatabaseSchema
from security.sql_guard import check_unsafe_user_intent, validate_sql


@dataclass
class CopilotTurnResult:
    reply: str
    action_type: str = "none"
    action_params: dict[str, Any] = field(default_factory=dict)
    action_applied: bool = False
    action_summary: str = ""
    suggested_next: list[str] = field(default_factory=list)


def get_page_suggestions(
    page: str,
    schema: DatabaseSchema,
    screen_state: dict[str, Any],
) -> list[str]:
    """Return 3-4 contextual suggested prompts tailored to the user's current screen."""
    tables = list(schema.tables.keys())
    sample_tbl = tables[0] if tables else "orders"

    if page == "Overview":
        return [
            f"What insights can I explore in {schema.db_name}?",
            "Take me to Ask Queryosity",
            "Take me to Schema & Glossary",
        ]

    if page == "Ask Queryosity":
        has_result = bool(screen_state.get("latest_result"))
        if has_result:
            valid_vis = screen_state.get("latest_valid_visuals") or []
            alt_vis = next((v for v in valid_vis if v != screen_state.get("latest_visual") and v != "Table"), "Horizontal Bar")
            return [
                "Summarize the key outcome from this chart",
                f"Switch visual to {alt_vis} and toggle legend",
                "Why did this answer get its current Trust Score?",
                "Fix or clean the warning in this result using a safe SELECT query",
            ]
        return [
            f"What questions can I ask about {schema.db_name}?",
            f"Show top records from {sample_tbl}",
            "Open the SQL Workbench so I can write SQL",
        ]

    if page == "SQL Workbench":
        if screen_state.get("workbench_error"):
            return [
                "Fix the SQL error in my editor",
                "Explain why my SQL failed",
                f"Write a clean SELECT query on {sample_tbl}",
            ]
        if screen_state.get("workbench_sql"):
            return [
                "Explain what my SQL query does",
                "Summarize the outcome from my SQL result",
                "Optimize or group this query by category",
            ]
        return [
            f"Write a top-10 SELECT query for {sample_tbl}",
            "Show me how to join the main tables here",
            "Explain the read-only rules in SQL Workbench",
        ]

    if page == "Analysis Notebook":
        nb_cells = screen_state.get("notebook_cells") or []
        executed = [c for c in nb_cells if c.get("status") == "success"]
        if len(executed) >= 2:
            return [
                "Summarize and compare the executed cells in my notebook",
                "Add a follow-up English cell to drill deeper",
                "Suggest a strong final takeaway note for this notebook",
            ]
        return [
            f"Add an English cell to analyze {sample_tbl}",
            f"Add a SQL cell for top 10 rows in {sample_tbl}",
            "Explain how notebook cell context and Compare mode work",
        ]

    if page == "Schema & Glossary":
        t1 = tables[0] if len(tables) >= 1 else "orders"
        t2 = tables[1] if len(tables) >= 2 else "customers"
        return [
            f"Explain how tables in {schema.db_name} connect",
            f"Connect {t1} and {t2} if they share a key",
            "Add a glossary rule for Net Revenue",
            "Why do relationships and glossary rules improve SQL accuracy?",
        ]

    if page == "Saved & Digests":
        return [
            "Which KPIs should go into a Weekly executive digest?",
            "Save a top revenue question to my library",
        ]

    if page == "Security & Audit":
        return [
            "Explain the 3 read-only security layers",
            "Why was the latest blocked entry stopped?",
        ]

    if page == "30-Q Benchmark":
        return [
            "Why does Full Queryosity score higher than Baseline?",
            "What do the 30 benchmark questions test?",
        ]

    return [f"Help me explore {schema.db_name}"]


def build_screen_context_summary(
    page: str,
    db_key: str,
    schema: DatabaseSchema,
    screen_state: dict[str, Any],
) -> str:
    """Build a compact JSON-friendly snapshot of what the user currently sees on screen."""
    tables_summary = {
        t_name: [c["name"] for c in t_info.columns]
        for t_name, t_info in schema.tables.items()
    }
    rels = load_relationships(db_key, schema=schema)
    glossary = load_glossary(db_key)

    snapshot: dict[str, Any] = {
        "current_page": page,
        "active_database": {"key": db_key, "name": schema.db_name},
        "tables_and_columns": tables_summary,
        "active_relationships": [
            f"{r['from_table']}.{r['from_col']} -> {r['to_table']}.{r['to_col']} ({r.get('cardinality', 'Many-to-One')})"
            for r in rels
        ],
        "glossary_terms": glossary,
    }

    if screen_state.get("latest_result"):
        lr = screen_state["latest_result"]
        snapshot["active_chart_or_query_on_screen"] = lr
    if screen_state.get("workbench_sql"):
        snapshot["sql_workbench"] = {
            "editor_sql": screen_state.get("workbench_sql", ""),
            "last_error": screen_state.get("workbench_error", ""),
            "last_result": screen_state.get("workbench_result"),
        }
    if screen_state.get("audit_summary"):
        snapshot["audit_summary"] = screen_state["audit_summary"]
    if screen_state.get("notebook_cells"):
        snapshot["analysis_notebook_cells"] = screen_state["notebook_cells"]

    return json.dumps(snapshot, indent=2, default=str)[:7500]


def run_copilot_turn(
    user_message: str,
    page: str,
    db_key: str,
    schema: DatabaseSchema,
    llm_client: LLMClient,
    screen_state: dict[str, Any],
    copilot_history: list[dict[str, str]] | None = None,
) -> CopilotTurnResult:
    """Process a user request using live screen state and optionally perform a UI/workspace action."""
    msg = (user_message or "").strip()
    if not msg:
        return CopilotTurnResult(reply="Please type a question or task.")

    # Guardrail: Refuse underlying database write/DDL requests even inside Copilot
    ok_intent, block_reason = check_unsafe_user_intent(msg)
    if not ok_intent:
        return CopilotTurnResult(
            reply=(
                f"{block_reason}\n\n"
                "However, I *can* update your **table relationships**, **business glossary**, "
                "**chart representation**, or write a **non-destructive SELECT query** to clean/filter displayed results."
            ),
            suggested_next=["Write a safe SELECT query to filter or clean results"],
        )

    screen_json = build_screen_context_summary(page, db_key, schema, screen_state)
    hist_lines = []
    for h in (copilot_history or [])[-4:]:
        hist_lines.append(f"{h['role'].upper()}: {h['content']}")
    hist_text = "\n".join(hist_lines) if hist_lines else "None"

    system_prompt = (
        "You are the Queryosity Screen-Aware AI Copilot — a crisp, task-oriented data analyst agent.\n"
        "You automatically see the user's current page, active database schema, table relationships, "
        "glossary, SQL editor content, and the active chart/data currently on screen.\n\n"
        "CAPABILITIES & ACTIONS:\n"
        "You can answer questions about the visible data/chart/errors AND directly perform workspace actions "
        "by setting `action.type` and `action.params`:\n"
        "1. `add_relationship`: Connect two tables in Schema & Glossary.\n"
        '   params: {"from_table": "...", "from_col": "...", "to_table": "...", "to_col": "...", "cardinality": "Many-to-One", "note": "..."}\n'
        "2. `delete_relationship`: Remove a connection.\n"
        '   params: {"from_table": "...", "from_col": "...", "to_table": "...", "to_col": "..."}\n'
        "3. `upsert_glossary`: Add or update a business term definition.\n"
        '   params: {"term": "...", "definition": "..."}\n'
        "4. `delete_glossary`: Remove a glossary term.\n"
        '   params: {"term": "..."}\n'
        "5. `navigate`: Switch to another page (`Overview`, `Ask Queryosity`, `SQL Workbench`, `Analysis Notebook`, `Schema & Glossary`, `Saved & Digests`, `Security & Audit`, `30-Q Benchmark`).\n"
        '   params: {"page": "..."}\n'
        "6. `set_sql`: Put a valid read-only SQLite SELECT query into the SQL Workbench editor (and optionally run it).\n"
        '   params: {"sql": "SELECT ...", "auto_run": true}\n'
        "7. `add_notebook_cell`: Append a new cell (`english`, `sql`, or `text`) to the Analysis Notebook.\n"
        '   params: {"cell_type": "english|sql|text", "content": "...", "auto_run": true}\n'
        "8. `run_question`: Run a plain-English analytical query in Ask Queryosity.\n"
        '   params: {"question": "..."}\n'
        "9. `set_visual`: Change the latest answer chart visual or legend visibility.\n"
        '   params: {"visual_type": "Bar Chart|Horizontal Bar|Donut / Pie|Line / Area|Scatter Plot|KPI Card|Table", "show_legend": true}\n'
        "10. `save_question`: Save a question to Saved & Digests.\n"
        '   params: {"title": "...", "question": "...", "cadence": "Weekly"}\n'
        "11. `none`: When answering/explaining/summarizing without modifying screen state.\n\n"
        "STRICT SAFETY RULES:\n"
        "- NEVER generate INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, ATTACH, or PRAGMA SQL.\n"
        "- Only use real table and column names present in `tables_and_columns`.\n"
        "- Keep `reply` clear, concise, and grounded strictly in the numbers/context in the screen snapshot.\n\n"
        "Return ONLY valid JSON:\n"
        "{\n"
        '  "reply": "Direct, helpful response for the user",\n'
        '  "action": {"type": "none|...", "params": {}},\n'
        '  "suggested_next": ["Short follow-up 1", "Short follow-up 2"]\n'
        "}"
    )

    user_prompt = (
        f"CURRENT SCREEN SNAPSHOT:\n{screen_json}\n\n"
        f"RECENT COPILOT CHAT:\n{hist_text}\n\n"
        f"USER REQUEST: {msg}"
    )

    try:
        out = llm_client.generate_json(system_prompt, user_prompt, temperature=0.1)
    except Exception as exc:
        return CopilotTurnResult(
            reply=f"Copilot couldn't reach the LLM right now: {exc}",
        )

    reply = str(out.get("reply") or "Done.").strip()
    action = out.get("action") or {}
    a_type = str(action.get("type") or "none").strip()
    params = action.get("params") or {}
    if not isinstance(params, dict):
        params = {}
    suggested = [str(s) for s in (out.get("suggested_next") or [])][:3]

    applied = False
    summary = ""

    if a_type == "add_relationship":
        ft = str(params.get("from_table", "")).strip()
        fc = str(params.get("from_col", "")).strip()
        tt = str(params.get("to_table", "")).strip()
        tc = str(params.get("to_col", "")).strip()
        valid_tbls = schema.valid_columns_by_table
        if (
            ft.lower() in valid_tbls
            and tt.lower() in valid_tbls
            and fc.lower() in valid_tbls[ft.lower()]
            and tc.lower() in valid_tbls[tt.lower()]
        ):
            # Resolve exact case from schema
            real_ft = next(t for t in schema.tables if t.lower() == ft.lower())
            real_tt = next(t for t in schema.tables if t.lower() == tt.lower())
            real_fc = next(c["name"] for c in schema.tables[real_ft].columns if c["name"].lower() == fc.lower())
            real_tc = next(c["name"] for c in schema.tables[real_tt].columns if c["name"].lower() == tc.lower())
            upsert_relationship(
                db_key=db_key,
                from_table=real_ft,
                from_col=real_fc,
                to_table=real_tt,
                to_col=real_tc,
                cardinality=str(params.get("cardinality") or "Many-to-One"),
                note=str(params.get("note") or ""),
            )
            applied = True
            summary = f"Added relationship: {real_ft}.{real_fc} → {real_tt}.{real_tc}"
        else:
            reply += "\n\n⚠️ Could not apply relationship because one of the specified tables or columns does not exist in this schema."

    elif a_type == "delete_relationship":
        ft = str(params.get("from_table", "")).lower()
        fc = str(params.get("from_col", "")).lower()
        tt = str(params.get("to_table", "")).lower()
        tc = str(params.get("to_col", "")).lower()
        rels = load_relationships(db_key, schema=schema)
        match = next(
            (
                r for r in rels
                if r["from_table"].lower() == ft
                and r["from_col"].lower() == fc
                and r["to_table"].lower() == tt
                and r["to_col"].lower() == tc
            ),
            None,
        )
        if match:
            delete_relationship(db_key, match["id"])
            applied = True
            summary = f"Removed relationship: {match['from_table']}.{match['from_col']} → {match['to_table']}.{match['to_col']}"

    elif a_type == "upsert_glossary":
        term = str(params.get("term", "")).strip()
        defn = str(params.get("definition", "")).strip()
        if term and defn:
            upsert_glossary_term(db_key, term, defn)
            applied = True
            summary = f"Updated glossary term '{term}'"

    elif a_type == "delete_glossary":
        term = str(params.get("term", "")).strip()
        if term:
            delete_glossary_term(db_key, term)
            applied = True
            summary = f"Removed glossary term '{term}'"

    elif a_type == "set_sql":
        sql_txt = str(params.get("sql", "")).strip()
        val = validate_sql(sql_txt, schema=schema)
        if val.ok:
            params["sql"] = val.safe_sql
            applied = True
            summary = "Loaded validated read-only SQL into SQL Workbench"
        else:
            reply += f"\n\n🛡️ Proposed SQL was blocked by guardrails: {val.reason}"
            a_type = "none"

    elif a_type == "add_notebook_cell":
        ctype = str(params.get("cell_type", "english")).lower()
        content = str(params.get("content", "")).strip()
        if ctype in ("english", "sql", "text") and content:
            if ctype == "sql":
                val = validate_sql(content, schema=schema)
                if not val.ok:
                    reply += f"\n\n🛡️ Proposed SQL cell was blocked by guardrails: {val.reason}"
                    a_type = "none"
                else:
                    params["content"] = val.safe_sql
                    applied = True
                    summary = "Added validated SQL cell to Analysis Notebook"
            else:
                applied = True
                summary = f"Added {ctype} cell to Analysis Notebook"

    elif a_type in ("navigate", "run_question", "set_visual"):
        applied = True
        summary = f"Applied {a_type}"

    elif a_type == "save_question":
        q_txt = str(params.get("question", "")).strip()
        if q_txt:
            add_saved_question(
                db_key,
                title=str(params.get("title") or q_txt[:55]),
                question=q_txt,
                cadence=str(params.get("cadence") or "Weekly"),
            )
            applied = True
            summary = f"Saved question: {q_txt[:50]}"

    return CopilotTurnResult(
        reply=reply,
        action_type=a_type,
        action_params=params,
        action_applied=applied,
        action_summary=summary,
        suggested_next=suggested,
    )
