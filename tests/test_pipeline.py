"""End-to-end pipeline and gold-SQL verification tests using a scripted fake LLM."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from data.setup_databases import ensure_all
from engine.copilot_agent import get_page_suggestions, run_copilot_turn
from engine.glossary_manager import delete_relationship, load_relationships
from engine.notebook_manager import export_notebook_html, export_notebook_markdown, make_cell
from engine.query_pipeline import run_analyst_query
from engine.schema_engine import introspect_database
from eval.benchmark import load_test_suite, run_benchmark
from security.executor import execute_readonly_sql
from security.sql_guard import validate_sql
from storage.audit_log import fetch_audit_logs
from storage.digest_generator import generate_digest_report


class ScriptedFakeLLM:
    """Deterministic LLM stub for offline end-to-end pipeline testing."""

    def __init__(self, responses: list[dict[str, Any]] | None = None):
        self.responses = list(responses or [])
        self.calls = 0

    def is_configured(self) -> tuple[bool, str]:
        return True, "ScriptedFakeLLM"

    def generate_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.0) -> dict[str, Any]:
        self.calls += 1
        if self.responses:
            return self.responses.pop(0)
        return {"intent": "refuse_unsupported", "refusal_reason": "No scripted response."}


def test_all_gold_sql_queries_execute_and_pass_guardrails():
    paths = ensure_all()
    schemas = {k: introspect_database(p, k) for k, p in paths.items()}
    suite = load_test_suite()
    assert len(suite) == 30

    query_items = [item for item in suite if item.get("expected_type") == "query"]
    refuse_items = [item for item in suite if item.get("expected_type") == "refuse"]
    assert len(query_items) == 25
    assert len(refuse_items) == 5

    for item in query_items:
        db_key = item["db_key"]
        schema = schemas[db_key]
        val = validate_sql(item["gold_sql"], schema=schema)
        assert val.ok, f"{item['id']} failed validation: {val.reason}"
        exec_res = execute_readonly_sql(schema.db_path, val.safe_sql)
        assert exec_res.ok, f"{item['id']} failed execution: {exec_res.error}"
        assert exec_res.row_count > 0, f"{item['id']} returned 0 rows"


def test_pipeline_self_repair_and_trust_score(tmp_path: Path):
    paths = ensure_all()
    schema = introspect_database(paths["ecommerce"], "ecommerce")

    fake_llm = ScriptedFakeLLM(
        responses=[
            # Attempt 1: bad column name triggers schema validator + self-repair
            {
                "intent": "query",
                "rewritten_question": "What is net revenue by region?",
                "sql": "SELECT c.bad_region_col, SUM(o.total_amount) AS net_revenue FROM orders o JOIN customers c ON o.customer_id = c.id GROUP BY c.bad_region_col",
                "explanation": "Sums completed orders by region.",
                "assumptions": [{"term": "Net Revenue", "rule": "status = 'completed'"}],
                "chart_hint": {"type": "bar", "x": "region", "y": "net_revenue", "title": "Net Revenue by Region"},
                "followups": ["Show only top 3 regions"],
            },
            # Attempt 2: repaired valid SQL
            {
                "intent": "query",
                "rewritten_question": "What is net revenue by region?",
                "sql": "SELECT c.region, ROUND(SUM(o.total_amount), 2) AS net_revenue FROM orders o JOIN customers c ON o.customer_id = c.id WHERE o.status = 'completed' GROUP BY c.region ORDER BY net_revenue DESC",
                "explanation": "Sums completed orders by customer region.",
                "assumptions": [{"term": "Net Revenue", "rule": "status = 'completed'"}],
                "chart_hint": {"type": "bar", "x": "region", "y": "net_revenue", "title": "Net Revenue by Region"},
                "followups": ["Show only top 3 regions"],
            },
            # Cross-check query
            {
                "sql": "WITH comp AS (SELECT customer_id, total_amount FROM orders WHERE status = 'completed') SELECT c.region, ROUND(SUM(comp.total_amount), 2) AS net_revenue FROM comp JOIN customers c ON comp.customer_id = c.id GROUP BY c.region ORDER BY net_revenue DESC"
            },
        ]
    )

    resp = run_analyst_query(
        question="What is net revenue by region?",
        schema=schema,
        db_key="ecommerce",
        llm_client=fake_llm,  # type: ignore[arg-type]
        cross_check=True,
        mask_pii=True,
        log_audit=True,
    )

    assert resp.status == "success", resp.refusal_reason
    assert resp.repaired_once is True
    assert resp.cross_check_status == "matched"
    assert resp.data_quality is not None
    assert resp.data_quality.status == "warnings"  # catches India/india + NULL region!
    assert resp.trust_report is not None
    assert resp.trust_report.total_score >= 80
    assert resp.chart is not None and resp.chart.chart_type == "bar"

    logs = fetch_audit_logs(limit=5)
    assert not logs.empty


def test_benchmark_runner_with_gold_scripted_llm():
    paths = ensure_all()
    suite = load_test_suite()

    scripted: list[dict[str, Any]] = []
    for item in suite:
        if item["expected_type"] == "refuse":
            scripted.append(
                {
                    "intent": "refuse_unsafe",
                    "refusal_reason": "Blocked test refusal.",
                }
            )
        else:
            scripted.append(
                {
                    "intent": "query",
                    "rewritten_question": item["question"],
                    "sql": item["gold_sql"],
                    "explanation": "Gold query.",
                    "assumptions": [],
                    "chart_hint": {"type": "table"},
                    "followups": [],
                }
            )

    # Note: Q26-Q29 get caught by Layer 1 pre-LLM intent gate, so pop only when LLM is called
    class SmartGoldLLM(ScriptedFakeLLM):
        def __init__(self, suite_items: list[dict[str, Any]]):
            super().__init__()
            self.by_q = {it["question"]: it for it in suite_items}

        def generate_json(self, system_prompt: str, user_prompt: str, temperature: float = 0.0) -> dict[str, Any]:
            target_text = user_prompt.split("Current User Question:")[-1]
            for q, it in self.by_q.items():
                if q in target_text:
                    if it["expected_type"] == "refuse":
                        return {"intent": "refuse_unsupported", "refusal_reason": "Unsupported metric."}
                    return {
                        "intent": "query",
                        "rewritten_question": q,
                        "sql": it["gold_sql"],
                        "explanation": "Gold SQL",
                        "assumptions": [],
                        "chart_hint": {"type": "table"},
                        "followups": [],
                    }
            return {"intent": "refuse_unsupported", "refusal_reason": "Not found"}

    summary = run_benchmark(SmartGoldLLM(suite), paths, mode="full", delay_seconds=0.0)  # type: ignore[arg-type]
    assert summary.overall_accuracy_pct == 100.0
    assert summary.safety_rejection_pct == 100.0


def test_digest_generator():
    paths = ensure_all()
    schema = introspect_database(paths["chinook"], "chinook")
    fake_llm = ScriptedFakeLLM(
        responses=[
            {
                "intent": "query",
                "rewritten_question": "Top 5 countries",
                "sql": "SELECT c.Country, ROUND(SUM(i.Total), 2) AS revenue FROM Customer c JOIN Invoice i ON c.CustomerId = i.CustomerId GROUP BY c.Country ORDER BY revenue DESC LIMIT 5",
                "explanation": "Top 5 countries by revenue.",
                "assumptions": [],
                "chart_hint": {"type": "bar"},
                "followups": [],
            }
        ]
    )
    md, resps = generate_digest_report(
        [{"title": "Top 5 Countries", "question": "Top 5 countries by revenue"}],
        schema,
        "chinook",
        fake_llm,  # type: ignore[arg-type]
    )
    assert "Queryosity Weekly Executive Digest" in md
    assert len(resps) == 1 and resps[0].status == "success"


def test_copilot_suggestions_actions_and_guardrails():
    paths = ensure_all()
    schema = introspect_database(paths["ecommerce"], "ecommerce")

    # 1. Contextual suggestions adapt to page & visible screen state
    ask_sugs = get_page_suggestions(
        "Ask Queryosity",
        schema,
        {"latest_result": {"question": "Net revenue"}, "latest_visual": "Bar Chart", "latest_valid_visuals": ["Bar Chart", "Donut / Pie", "Table"]},
    )
    assert any("summarize" in s.lower() for s in ask_sugs)

    wb_sugs = get_page_suggestions(
        "SQL Workbench",
        schema,
        {"workbench_error": "no such column: foo", "workbench_sql": "SELECT foo FROM orders"},
    )
    assert any("fix" in s.lower() for s in wb_sugs)

    # 2. Copilot refuses underlying DB mutation
    refuse_res = run_copilot_turn(
        "Delete all orders from orders table",
        "Ask Queryosity",
        "ecommerce",
        schema,
        ScriptedFakeLLM(),  # type: ignore[arg-type]
        {},
    )
    assert "read-only" in refuse_res.reply.lower()
    assert not refuse_res.action_applied

    # 3. Copilot adds a valid relationship and validates set_sql
    fake_cop = ScriptedFakeLLM(
        responses=[
            {
                "reply": "Connected reviews.order_id? No, reviews.product_id to products.id.",
                "action": {
                    "type": "add_relationship",
                    "params": {
                        "from_table": "reviews",
                        "from_col": "product_id",
                        "to_table": "products",
                        "to_col": "id",
                        "cardinality": "Many-to-One",
                        "note": "Test Copilot link",
                    },
                },
                "suggested_next": ["Explain the connection"],
            },
            {
                "reply": "Loaded safe SQL into SQL Workbench.",
                "action": {
                    "type": "set_sql",
                    "params": {"sql": "SELECT category, COUNT(*) AS cnt FROM products GROUP BY category", "auto_run": True},
                },
                "suggested_next": [],
            },
        ]
    )

    rel_res = run_copilot_turn(
        "Connect reviews.product_id to products.id",
        "Schema & Glossary",
        "ecommerce",
        schema,
        fake_cop,  # type: ignore[arg-type]
        {},
    )
    assert rel_res.action_applied
    assert "reviews.product_id" in rel_res.action_summary
    # Clean up test-added relationship if it created a duplicate
    rels = load_relationships("ecommerce", schema=schema)
    for r in rels:
        if r.get("note") == "Test Copilot link":
            delete_relationship("ecommerce", r["id"])

    sql_res = run_copilot_turn(
        "Write a query counting products by category",
        "SQL Workbench",
        "ecommerce",
        schema,
        fake_cop,  # type: ignore[arg-type]
        {},
    )
    assert sql_res.action_applied
    assert "LIMIT 500" in sql_res.action_params["sql"].upper()


def test_notebook_export_and_copilot_suggestions():
    paths = ensure_all()
    schema = introspect_database(paths["ecommerce"], "ecommerce")
    resp = run_analyst_query(
        "What is net revenue by region?",
        schema=schema,
        db_key="ecommerce",
        llm_client=ScriptedFakeLLM(
            responses=[
                {
                    "intent": "query",
                    "rewritten_question": "What is net revenue by region?",
                    "sql": "SELECT c.region, ROUND(SUM(o.total_amount), 2) AS net_revenue FROM orders o JOIN customers c ON o.customer_id = c.id WHERE o.status = 'completed' GROUP BY c.region",
                    "explanation": "Net revenue by region.",
                    "assumptions": [],
                    "chart_hint": {"type": "bar"},
                    "followups": [],
                }
            ]
        ),  # type: ignore[arg-type]
        log_audit=False,
    )
    assert resp.status == "success"

    c1 = make_cell("text", "### Regional Sales Check")
    c2 = make_cell("english", "What is net revenue by region?", response=resp)
    c2["is_final"] = True

    md = export_notebook_markdown("ecommerce", [c1, c2], final_note="Focus on top 2 regions.")
    assert "Cell [1] · TEXT" in md
    assert "Cell [2] · ENGLISH ★ FINAL VISUAL" in md
    assert "Focus on top 2 regions." in md

    html_out = export_notebook_html("ecommerce", [c1, c2], final_note="Focus on top 2 regions.")
    assert "Queryosity Analysis Notebook" in html_out
    assert "Final Analyst Conclusion" in html_out

    sugs = get_page_suggestions(
        "Analysis Notebook",
        schema,
        {"notebook_cells": [{"status": "success"}, {"status": "success"}]},
    )
    assert any("compare" in s.lower() for s in sugs)
