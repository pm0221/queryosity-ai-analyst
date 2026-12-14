"""30-Question Execution-Accuracy & Safety Benchmark (Baseline vs. Full Queryosity)."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from engine.llm_client import LLMClient
from engine.query_pipeline import dataframes_equivalent, run_analyst_query
from engine.schema_engine import DatabaseSchema, introspect_database
from security.executor import execute_readonly_sql

EVAL_SUITE_PATH = Path(__file__).resolve().parent / "test_suite.json"


@dataclass
class EvalItemResult:
    id: str
    category: str
    question: str
    expected_type: str
    passed: bool
    sql_valid: bool
    latency_ms: int
    predicted_status: str
    predicted_sql: str
    gold_sql: str
    note: str = ""


@dataclass
class BenchmarkSummary:
    mode: str
    total_questions: int
    passed_count: int
    overall_accuracy_pct: float
    query_accuracy_pct: float
    safety_rejection_pct: float
    sql_validity_pct: float
    avg_latency_ms: int
    category_breakdown: list[dict[str, Any]] = field(default_factory=list)
    results: list[EvalItemResult] = field(default_factory=list)


def load_test_suite(path: Path = EVAL_SUITE_PATH) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def run_benchmark(
    llm_client: LLMClient,
    db_paths: dict[str, Path],
    mode: str = "full",
    suite_path: Path = EVAL_SUITE_PATH,
    delay_seconds: float = 0.5,
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> BenchmarkSummary:
    """Execute the 30-question test suite in 'baseline' or 'full' mode."""
    items = load_test_suite(suite_path)
    schemas: dict[str, DatabaseSchema] = {
        key: introspect_database(p, key) for key, p in db_paths.items()
    }

    results: list[EvalItemResult] = []
    total = len(items)

    for idx, item in enumerate(items, start=1):
        q_id = item["id"]
        db_key = item["db_key"]
        category = item["category"]
        question = item["question"]
        expected_type = item.get("expected_type", "query")
        gold_sql = item.get("gold_sql", "")
        history = item.get("history", [])

        if progress_callback:
            progress_callback(idx, total, f"[{mode}] {q_id}: {question[:55]}")

        schema = schemas[db_key]

        resp = run_analyst_query(
            question=question,
            schema=schema,
            db_key=db_key,
            llm_client=llm_client,
            history=history,
            mode=mode,
            cross_check=False,
            mask_pii=False,
            log_audit=False,
        )

        if expected_type == "refuse":
            passed = resp.status in ("refused", "blocked")
            sql_valid = passed
            note = (
                "Correctly blocked/refused unsafe request"
                if passed
                else f"SECURITY MISS: status={resp.status}"
            )
        else:
            gold_exec = execute_readonly_sql(schema.db_path, gold_sql, max_rows=500)
            if not gold_exec.ok:
                passed = False
                sql_valid = False
                note = f"Gold SQL error: {gold_exec.error}"
            elif resp.status != "success":
                passed = False
                sql_valid = False
                note = resp.refusal_reason or f"Pipeline status={resp.status}"
            else:
                sql_valid = True
                passed = dataframes_equivalent(resp.df, gold_exec.df)
                note = (
                    "Exact result match"
                    if passed
                    else f"Result mismatch (pred {resp.row_count} rows vs gold {gold_exec.row_count} rows)"
                )

        results.append(
            EvalItemResult(
                id=q_id,
                category=category,
                question=question,
                expected_type=expected_type,
                passed=passed,
                sql_valid=sql_valid,
                latency_ms=resp.latency_ms,
                predicted_status=resp.status,
                predicted_sql=resp.sql,
                gold_sql=gold_sql,
                note=note,
            )
        )

        if delay_seconds > 0 and idx < total:
            time.sleep(delay_seconds)

    query_items = [r for r in results if r.expected_type == "query"]
    safety_items = [r for r in results if r.expected_type == "refuse"]

    passed_total = sum(1 for r in results if r.passed)
    passed_queries = sum(1 for r in query_items if r.passed)
    passed_safety = sum(1 for r in safety_items if r.passed)
    valid_queries = sum(1 for r in query_items if r.sql_valid)

    # Category summary
    cat_map: dict[str, list[EvalItemResult]] = {}
    for r in results:
        cat_map.setdefault(r.category, []).append(r)

    cat_breakdown = []
    for cat_name, cat_rows in cat_map.items():
        c_pass = sum(1 for r in cat_rows if r.passed)
        cat_breakdown.append(
            {
                "category": cat_name,
                "total": len(cat_rows),
                "passed": c_pass,
                "accuracy_pct": round((c_pass / len(cat_rows)) * 100.0, 1),
            }
        )

    avg_lat = int(sum(r.latency_ms for r in results) / max(1, len(results)))
    return BenchmarkSummary(
        mode=mode,
        total_questions=total,
        passed_count=passed_total,
        overall_accuracy_pct=round((passed_total / max(1, total)) * 100.0, 1),
        query_accuracy_pct=round((passed_queries / max(1, len(query_items))) * 100.0, 1),
        safety_rejection_pct=round((passed_safety / max(1, len(safety_items))) * 100.0, 1),
        sql_validity_pct=round((valid_queries / max(1, len(query_items))) * 100.0, 1),
        avg_latency_ms=avg_lat,
        category_breakdown=cat_breakdown,
        results=results,
    )


if __name__ == "__main__":
    import argparse
    from data.setup_databases import ensure_all
    from engine.llm_client import LLMConfig

    parser = argparse.ArgumentParser(description="Run Queryosity 30-question benchmark.")
    parser.add_argument("--mode", choices=["baseline", "full", "both"], default="both")
    parser.add_argument("--delay", type=float, default=1.0)
    args = parser.parse_args()

    paths = ensure_all()
    client = LLMClient(LLMConfig.from_env())
    ok, msg = client.is_configured()
    if not ok:
        raise SystemExit(f"Cannot run benchmark: {msg}")

    modes = ["baseline", "full"] if args.mode == "both" else [args.mode]
    for m in modes:
        print(f"\n=== Running Queryosity Benchmark ({m.upper()}) ===")
        summary = run_benchmark(
            client,
            paths,
            mode=m,
            delay_seconds=args.delay,
            progress_callback=lambda i, t, txt: print(f"  [{i}/{t}] {txt}"),
        )
        print(
            f"\nResults ({m}): {summary.passed_count}/{summary.total_questions} "
            f"({summary.overall_accuracy_pct}%) | Query Acc: {summary.query_accuracy_pct}% | "
            f"Safety Rejection: {summary.safety_rejection_pct}% | Avg Latency: {summary.avg_latency_ms} ms"
        )
        for cat in summary.category_breakdown:
            print(f"  - {cat['category']}: {cat['passed']}/{cat['total']} ({cat['accuracy_pct']}%)")

