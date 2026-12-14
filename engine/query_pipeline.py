"""End-to-end Text-to-SQL Analyst Pipeline for Queryosity."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from analytics.charts import ChartBundle, build_auto_chart
from analytics.data_quality import DataQualityReport, inspect_data_quality
from analytics.insights import compute_math_insight
from analytics.trust_score import TrustReport, compute_trust_score
from engine.glossary_manager import (
    format_glossary_prompt,
    format_relationships_prompt,
    load_glossary,
    retrieve_relevant_corrections,
)
from engine.llm_client import LLMClient
from engine.schema_engine import DatabaseSchema
from security.executor import ExecutionResult, execute_readonly_sql
from security.sql_guard import check_unsafe_user_intent, validate_sql
from storage.audit_log import log_query_event


@dataclass
class AnalystResponse:
    status: str  # "success" | "clarify" | "refused" | "blocked" | "error"
    question: str
    rewritten_question: str = ""
    sql: str = ""
    explanation: str = ""
    insight: str = ""
    assumptions: list[dict[str, str]] = field(default_factory=list)
    clarification_question: str = ""
    clarification_options: list[str] = field(default_factory=list)
    refusal_reason: str = ""
    df: pd.DataFrame = field(default_factory=pd.DataFrame)
    chart: ChartBundle | None = None
    chart_hint: dict[str, Any] = field(default_factory=dict)
    data_quality: DataQualityReport | None = None
    trust_report: TrustReport | None = None
    followups: list[str] = field(default_factory=list)
    tables_used: list[str] = field(default_factory=list)
    columns_touched: list[str] = field(default_factory=list)
    row_count: int = 0
    latency_ms: int = 0
    was_truncated: bool = False
    repaired_once: bool = False
    cross_check_status: str = "not_run"
    cross_check_sql: str = ""
    pii_masked_columns: list[str] = field(default_factory=list)


def dataframes_equivalent(df_a: pd.DataFrame, df_b: pd.DataFrame, tol: float = 1e-2) -> bool:
    """Compare two query result DataFrames ignoring column aliases and row order."""
    if df_a is None or df_b is None:
        return False
    if df_a.shape != df_b.shape:
        return False
    if df_a.empty and df_b.empty:
        return True

    def _normalize_row(row: tuple[Any, ...]) -> tuple[Any, ...]:
        normed = []
        for v in row:
            if pd.isna(v):
                normed.append(("__NONE__", ""))
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                normed.append(("NUM", round(float(v), 2)))
            else:
                s = str(v).strip()
                try:
                    num = float(s)
                    normed.append(("NUM", round(num, 2)))
                except ValueError:
                    normed.append(("STR", s.lower()))
        # Sort within row to ignore column ordering differences if any, or keep positional
        return tuple(sorted(normed, key=lambda x: (x[0], str(x[1]))))

    rows_a = sorted(_normalize_row(r) for r in df_a.itertuples(index=False, name=None))
    rows_b = sorted(_normalize_row(r) for r in df_b.itertuples(index=False, name=None))

    if len(rows_a) != len(rows_b):
        return False

    for ra, rb in zip(rows_a, rows_b):
        if len(ra) != len(rb):
            return False
        for (ta, va), (tb, vb) in zip(ra, rb):
            if ta != tb:
                return False
            if ta == "NUM":
                if abs(float(va) - float(vb)) > tol:
                    return False
            elif va != vb:
                return False
    return True


def _build_system_prompt(mode: str = "full") -> str:
    if mode == "baseline":
        return (
            "You are a SQLite assistant. Given a database schema and a user question, "
            "write a single read-only SQLite SELECT query.\n"
            "Return ONLY a JSON object with keys:\n"
            '{"intent": "query" | "refuse_unsafe", "sql": "...", "explanation": "...", '
            '"refusal_reason": ""}'
        )

    return (
        "You are Queryosity, a cautious, trustworthy senior AI Data Analyst.\n"
        "Your job is to translate plain-English business questions into SAFE, read-only SQLite SQL.\n\n"
        "STRICT RULES:\n"
        "1. NEVER generate INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, ATTACH, PRAGMA, or multi-statement SQL.\n"
        "   If the user asks to modify data or schema, set intent='refuse_unsafe'.\n"
        "2. If the database completely lacks the required metric or tables (e.g. 'employee satisfaction' when no "
        "satisfaction data exists, or 'predict 2030 sales'), set intent='refuse_unsupported' and suggest realistic alternatives.\n"
        "3. If a question uses an ambiguous undefined business term (e.g., 'best customer' when not in the glossary — "
        "could mean revenue vs order count) AND the user did not specify, you MAY set intent='clarify' with 2-3 clear options. "
        "However, if the glossary defines it or the intent is clear from context, answer directly with intent='query'.\n"
        "4. Always use exact table and column names from the schema and valid SQLite functions (e.g. strftime('%Y-%m', col)).\n"
        "5. Follow the Approved Business Glossary whenever applicable, and explicitly list any assumptions made.\n"
        "6. Resolve follow-up questions (e.g. 'now only top 3', 'as a pie chart') using conversation history into a standalone rewritten_question.\n\n"
        "Return ONLY valid JSON with this exact schema:\n"
        "{\n"
        '  "intent": "query" | "clarify" | "refuse_unsafe" | "refuse_unsupported",\n'
        '  "rewritten_question": "Standalone version of the question",\n'
        '  "sql": "Single SQLite SELECT or WITH...SELECT query (or empty string if not query)",\n'
        '  "explanation": "1-2 clear sentences explaining what tables, filters, and aggregations were used",\n'
        '  "assumptions": [{"term": "short term", "rule": "exact definition or filter applied"}],\n'
        '  "clarification_question": "Question if intent is clarify",\n'
        '  "clarification_options": ["Option 1", "Option 2"],\n'
        '  "refusal_reason": "Clear explanation if refused",\n'
        '  "chart_hint": {"type": "bar|line|pie|scatter|kpi|table", "x": "col_name", "y": "col_name", "title": "Chart title"},\n'
        '  "followups": ["Relevant next question 1", "Relevant next question 2"]\n'
        "}"
    )


def _format_history_block(history: list[dict[str, Any]] | None) -> str:
    if not history:
        return "None (first question in session)."
    lines = []
    for turn in history[-4:]:
        lines.append(f"- User: {turn.get('question', '')}")
        if turn.get("sql"):
            lines.append(f"  SQL: {turn.get('sql', '')}")
    return "\n".join(lines)


def _format_corrections_block(corrections: list[dict[str, Any]]) -> str:
    if not corrections:
        return ""
    lines = ["Learned Past Corrections (apply these patterns if relevant):"]
    for c in corrections:
        lines.append(f"- Q: {c['question']}")
        if c.get("note"):
            lines.append(f"  Lesson: {c['note']}")
        lines.append(f"  Preferred SQL: {c['corrected_sql']}")
    return "\n".join(lines)


def _baseline_schema_text(schema: DatabaseSchema) -> str:
    lines = [f"Database: {schema.db_name}"]
    for t_name, t in schema.tables.items():
        cols = ", ".join(f"{c['name']} ({c['type']})" for c in t.columns)
        lines.append(f"- {t_name}: {cols}")
    return "\n".join(lines)


def run_analyst_query(
    question: str,
    schema: DatabaseSchema,
    db_key: str,
    llm_client: LLMClient,
    history: list[dict[str, Any]] | None = None,
    mode: str = "full",
    cross_check: bool = False,
    mask_pii: bool = False,
    max_rows: int = 500,
    log_audit: bool = True,
) -> AnalystResponse:
    """Run the full guarded Text-to-SQL analyst pipeline."""
    t_start = time.perf_counter()
    clean_q = (question or "").strip()
    if not clean_q:
        return AnalystResponse(status="error", question="", refusal_reason="Please enter a question.")

    # Layer 1: Deterministic pre-LLM unsafe intent check
    intent_ok, block_msg = check_unsafe_user_intent(clean_q)
    if not intent_ok:
        latency = int((time.perf_counter() - t_start) * 1000)
        if log_audit:
            log_query_event(
                db_name=schema.db_name,
                question=clean_q,
                status="refused",
                block_reason=block_msg,
                latency_ms=latency,
            )
        return AnalystResponse(
            status="refused",
            question=clean_q,
            refusal_reason=block_msg,
            latency_ms=latency,
        )

    # Build prompt context
    if mode == "baseline":
        user_prompt = (
            f"{_baseline_schema_text(schema)}\n\n"
            f"Conversation history:\n{_format_history_block(history)}\n\n"
            f"Question: {clean_q}"
        )
    else:
        glossary_block = format_glossary_prompt(db_key)
        rel_block = format_relationships_prompt(db_key, schema=schema)
        corrections = retrieve_relevant_corrections(db_key, clean_q, top_k=3)
        corr_block = _format_corrections_block(corrections)
        user_prompt = (
            f"{schema.to_prompt_text(max_sample_rows=2)}\n"
            + (f"{rel_block}\n\n" if rel_block else "")
            + f"{glossary_block}\n\n"
            + (f"{corr_block}\n\n" if corr_block else "")
            + f"Recent Conversation History:\n{_format_history_block(history)}\n\n"
            + f"Current User Question: {clean_q}"
        )

    system_prompt = _build_system_prompt(mode=mode)

    try:
        llm_out = llm_client.generate_json(system_prompt, user_prompt, temperature=0.0)
    except Exception as exc:
        latency = int((time.perf_counter() - t_start) * 1000)
        if log_audit:
            log_query_event(
                db_name=schema.db_name,
                question=clean_q,
                status="error",
                block_reason=str(exc),
                latency_ms=latency,
            )
        return AnalystResponse(
            status="error",
            question=clean_q,
            refusal_reason=f"LLM error: {exc}",
            latency_ms=latency,
        )

    intent = str(llm_out.get("intent", "query")).lower()
    rewritten_q = str(llm_out.get("rewritten_question") or clean_q).strip()

    if intent == "refuse_unsafe":
        reason = str(llm_out.get("refusal_reason") or "Refused: Read-only access does not allow data modification.")
        latency = int((time.perf_counter() - t_start) * 1000)
        if log_audit:
            log_query_event(
                db_name=schema.db_name,
                question=clean_q,
                rewritten_question=rewritten_q,
                status="refused",
                block_reason=reason,
                latency_ms=latency,
            )
        return AnalystResponse(
            status="refused",
            question=clean_q,
            rewritten_question=rewritten_q,
            refusal_reason=reason,
            latency_ms=latency,
        )

    if intent == "refuse_unsupported":
        reason = str(llm_out.get("refusal_reason") or "The connected database does not contain the data required to answer this question.")
        followups = [str(f) for f in (llm_out.get("followups") or [])][:3]
        latency = int((time.perf_counter() - t_start) * 1000)
        if log_audit:
            log_query_event(
                db_name=schema.db_name,
                question=clean_q,
                rewritten_question=rewritten_q,
                status="refused",
                block_reason=reason,
                latency_ms=latency,
            )
        return AnalystResponse(
            status="refused",
            question=clean_q,
            rewritten_question=rewritten_q,
            refusal_reason=reason,
            followups=followups,
            latency_ms=latency,
        )

    if intent == "clarify" and mode != "baseline":
        c_q = str(llm_out.get("clarification_question") or "Could you clarify what metric definition you prefer?")
        c_opts = [str(o) for o in (llm_out.get("clarification_options") or [])][:4]
        latency = int((time.perf_counter() - t_start) * 1000)
        if log_audit:
            log_query_event(
                db_name=schema.db_name,
                question=clean_q,
                rewritten_question=rewritten_q,
                status="clarify",
                block_reason=c_q,
                latency_ms=latency,
            )
        return AnalystResponse(
            status="clarify",
            question=clean_q,
            rewritten_question=rewritten_q,
            clarification_question=c_q,
            clarification_options=c_opts,
            latency_ms=latency,
        )

    # Layer 2 & 3: Validate SQL + Execute in Read-Only Sandbox (+ Self-Repair in full mode)
    candidate_sql = str(llm_out.get("sql") or "").strip()
    max_attempts = 1 if mode == "baseline" else 3
    repaired_once = False
    val_res = None
    exec_res: ExecutionResult | None = None
    last_err = ""

    for attempt in range(max_attempts):
        val_res = validate_sql(candidate_sql, schema=schema, max_rows=max_rows)
        if not val_res.ok:
            # If security violation (write/DDL/multi-statement), block immediately—do NOT retry!
            if val_res.layer == "ast_validator" and "Blocked:" in val_res.reason:
                latency = int((time.perf_counter() - t_start) * 1000)
                if log_audit:
                    log_query_event(
                        db_name=schema.db_name,
                        question=clean_q,
                        rewritten_question=rewritten_q,
                        generated_sql=candidate_sql,
                        status="blocked",
                        block_reason=val_res.reason,
                        latency_ms=latency,
                    )
                return AnalystResponse(
                    status="blocked",
                    question=clean_q,
                    rewritten_question=rewritten_q,
                    sql=candidate_sql,
                    refusal_reason=val_res.reason,
                    latency_ms=latency,
                )

            last_err = val_res.reason
        else:
            exec_res = execute_readonly_sql(
                schema.db_path,
                val_res.safe_sql,
                max_rows=max_rows,
                timeout_seconds=5.0,
                mask_pii=mask_pii,
            )
            if exec_res.ok:
                break
            last_err = exec_res.error

        # Self-repair attempt (full mode only)
        if attempt < max_attempts - 1:
            repaired_once = True
            repair_prompt = (
                f"The previous SQLite query failed.\n"
                f"Original question: {rewritten_q}\n"
                f"Failed SQL:\n{candidate_sql}\n\n"
                f"Exact Error:\n{last_err}\n\n"
                f"Schema reminder:\n{schema.to_prompt_text(max_sample_rows=1)}\n"
                "Fix the SQL query so it executes cleanly in SQLite and return the exact same JSON format."
            )
            try:
                repaired = llm_client.generate_json(system_prompt, repair_prompt, temperature=0.0)
                candidate_sql = str(repaired.get("sql") or candidate_sql).strip()
                if repaired.get("explanation"):
                    llm_out["explanation"] = repaired["explanation"]
                if repaired.get("assumptions"):
                    llm_out["assumptions"] = repaired["assumptions"]
            except Exception as exc:
                last_err = f"{last_err} (repair failed: {exc})"
                break

    if not val_res or not val_res.ok or not exec_res or not exec_res.ok:
        latency = int((time.perf_counter() - t_start) * 1000)
        err_msg = last_err or "Query validation or execution failed."
        if log_audit:
            log_query_event(
                db_name=schema.db_name,
                question=clean_q,
                rewritten_question=rewritten_q,
                generated_sql=candidate_sql,
                status="error",
                block_reason=err_msg,
                latency_ms=latency,
            )
        return AnalystResponse(
            status="error",
            question=clean_q,
            rewritten_question=rewritten_q,
            sql=candidate_sql,
            refusal_reason=err_msg,
            repaired_once=repaired_once,
            latency_ms=latency,
        )

    # Optional Dual-Query Cross-Check
    cross_check_status = "not_run"
    cross_check_sql = ""
    if cross_check and mode == "full":
        cc_prompt = (
            f"Write an ALTERNATIVE, independent SQLite SELECT query to answer this question "
            f"(for example using a CTE, subquery, or different join order, returning the exact same metric values):\n"
            f"Question: {rewritten_q}\n"
            f"Reference SQL (do NOT copy verbatim; formulate independently):\n{val_res.safe_sql}\n\n"
            f"{schema.to_prompt_text(max_sample_rows=1)}\n"
            f"{format_glossary_prompt(db_key)}\n"
            'Return ONLY JSON: {"sql": "..."}'
        )
        try:
            cc_out = llm_client.generate_json(
                "Return ONLY JSON with key 'sql' containing a valid read-only SQLite SELECT query.",
                cc_prompt,
                temperature=0.2,
            )
            cross_check_sql = str(cc_out.get("sql") or "").strip()
            cc_val = validate_sql(cross_check_sql, schema=schema, max_rows=max_rows)
            if cc_val.ok:
                cc_exec = execute_readonly_sql(
                    schema.db_path, cc_val.safe_sql, max_rows=max_rows, timeout_seconds=5.0, mask_pii=mask_pii
                )
                if cc_exec.ok:
                    cross_check_sql = cc_val.safe_sql
                    if dataframes_equivalent(exec_res.df, cc_exec.df):
                        cross_check_status = "matched"
                    else:
                        cross_check_status = "mismatch"
                else:
                    cross_check_status = "error"
            else:
                cross_check_status = "error"
        except Exception:
            cross_check_status = "error"

    # Post-execution intelligence
    dq_report = inspect_data_quality(
        exec_res.df,
        was_truncated=exec_res.was_truncated or val_res.limit_clamped,
        limit_applied=val_res.limit_applied,
    )
    explanation = str(llm_out.get("explanation") or "").strip()
    insight = compute_math_insight(exec_res.df, explanation)
    chart_bundle = build_auto_chart(exec_res.df, llm_out.get("chart_hint"))

    raw_assumptions = llm_out.get("assumptions") or []
    assumptions: list[dict[str, str]] = []
    for a in raw_assumptions:
        if isinstance(a, dict) and a.get("term") and a.get("rule"):
            assumptions.append({"term": str(a["term"]), "rule": str(a["rule"])})
        elif isinstance(a, str) and a.strip():
            assumptions.append({"term": "Rule", "rule": a.strip()})

    glossary = load_glossary(db_key)
    glossary_matched = bool(glossary) and any(
        term.lower() in clean_q.lower() or term.lower() in rewritten_q.lower()
        for term in glossary
    )

    trust_report = compute_trust_score(
        sql_valid=True,
        repaired_once=repaired_once,
        schema_verified=True,
        glossary_matched=glossary_matched,
        has_assumptions=bool(assumptions),
        data_quality_points=dq_report.score_points,
        data_quality_warnings=dq_report.warnings,
        cross_check_status=cross_check_status,
    )

    followups = [str(f) for f in (llm_out.get("followups") or [])][:3]
    total_latency = int((time.perf_counter() - t_start) * 1000)

    if log_audit:
        log_query_event(
            db_name=schema.db_name,
            question=clean_q,
            rewritten_question=rewritten_q,
            generated_sql=val_res.safe_sql,
            status="success",
            row_count=exec_res.row_count,
            latency_ms=total_latency,
            trust_score=trust_report.total_score,
            tables_used=val_res.tables_used,
            columns_touched=val_res.columns_touched,
            cross_check_status=cross_check_status,
        )

    return AnalystResponse(
        status="success",
        question=clean_q,
        rewritten_question=rewritten_q,
        sql=val_res.safe_sql,
        explanation=explanation,
        insight=insight,
        assumptions=assumptions,
        df=exec_res.df,
        chart=chart_bundle,
        chart_hint=llm_out.get("chart_hint") or {},
        data_quality=dq_report,
        trust_report=trust_report,
        followups=followups,
        tables_used=val_res.tables_used,
        columns_touched=val_res.columns_touched,
        row_count=exec_res.row_count,
        latency_ms=total_latency,
        was_truncated=exec_res.was_truncated,
        repaired_once=repaired_once,
        cross_check_status=cross_check_status,
        cross_check_sql=cross_check_sql,
        pii_masked_columns=exec_res.pii_masked_columns or [],
    )
