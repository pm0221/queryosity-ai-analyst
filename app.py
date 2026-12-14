"""Queryosity — Clarity behind every query. (Champagne & Ivory + Olive UI + Screen-Aware Copilot)"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st
import streamlit.components.v1 as components

from analytics.charts import build_chart_by_type, get_valid_chart_types
from analytics.data_quality import inspect_data_quality
from analytics.insights import compute_math_insight
from analytics.trust_score import compute_trust_score
from data.setup_databases import ensure_all
from engine.copilot_agent import get_page_suggestions, run_copilot_turn
from engine.csv_loader import csvs_to_sqlite
from engine.glossary_manager import (
    add_correction,
    add_saved_question,
    delete_correction,
    delete_glossary_term,
    delete_relationship,
    delete_saved_question,
    load_corrections,
    load_glossary,
    load_relationships,
    load_saved_questions,
    sync_relationships_from_schema,
    upsert_glossary_term,
    upsert_relationship,
)
from engine.llm_client import LLMClient, LLMConfig
from engine.notebook_manager import (
    default_notebook_cells,
    export_notebook_html,
    export_notebook_markdown,
    make_cell,
)
from engine.query_pipeline import AnalystResponse, run_analyst_query
from engine.schema_engine import DatabaseSchema, auto_draft_glossary, introspect_database
from eval.benchmark import BenchmarkSummary, load_test_suite, run_benchmark
from security.executor import execute_readonly_sql
from security.sql_guard import check_unsafe_user_intent, validate_sql
from storage.audit_log import (
    clear_audit_logs,
    fetch_audit_logs,
    get_audit_summary,
    log_query_event,
)
from storage.digest_generator import generate_digest_report
from ui.er_diagram import build_er_diagram_svg
from ui.styles import (
    esc,
    get_logo_data_uri,
    inject_styles,
    render_brand_banner,
    render_footer,
    render_trust_badge,
)

st.set_page_config(
    page_title="Queryosity · Clarity behind every query",
    page_icon="🔍",
    layout="wide",
    initial_sidebar_state="expanded",
)

inject_styles()

UPLOADS_DIR = Path(__file__).resolve().parent / "data" / "uploads"

STARTER_QUESTIONS: dict[str, list[str]] = {
    "ecommerce": [
        "What is net revenue by region for completed orders?",
        "Which 8 products generated the highest product revenue?",
        "Show monthly net revenue trend for 2025.",
        "How many orders were cancelled or refunded vs completed?",
        "Who are our top 5 customers by net revenue?",
    ],
    "chinook": [
        "Which 5 countries generate the highest total invoice revenue?",
        "Show total track sales revenue by music genre.",
        "Show monthly invoice revenue trend for the year 2024.",
        "Who are the top 5 artists by track sales revenue?",
        "Who are the top 5 sales support employees by customer revenue?",
    ],
}

PAGES = [
    "Overview",
    "Ask Queryosity",
    "Analysis Notebook",
    "SQL Workbench",
    "Schema & Glossary",
    "Saved & Digests",
    "Security & Audit",
    "30-Q Benchmark",
]


@st.cache_resource
def _init_bundled_dbs() -> dict[str, Path]:
    return ensure_all()


@st.cache_data(show_spinner=False)
def _load_schema_cached(db_path: str, db_key: str) -> DatabaseSchema:
    return introspect_database(db_path, db_name=db_key)


def _init_session_state() -> None:
    defaults: dict[str, Any] = {
        "page": "Overview",
        "nav_radio": "Overview",
        "_nav_target": None,
        "db_choice": "Online Shop (2024–2026)",
        "uploaded_dbs": {},
        "chat_history": {},
        "pending_question": "",
        "llm_provider": os.getenv("LLM_PROVIDER", "groq"),
        "llm_model": os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
        "api_key_override": "",
        "cross_check": False,
        "mask_pii": True,
        "editing_assumption": None,
        "correcting_idx": None,
        "editing_rel_id": None,
        "bench_baseline": None,
        "bench_full": None,
        "digest_md": "",
        "digest_responses": [],
        # SQL Workbench state
        "wb_sql": "",
        "_pending_wb_sql": None,
        "_pending_wb_run": False,
        "wb_response": None,
        "wb_error": "",
        # Visual override from Copilot
        "_pending_vis_override": None,
        # Floating Copilot dialog state
        "copilot_history": [],
        "_pending_copilot_prompt": "",
        "_open_copilot_dialog": False,
        # Analysis Notebook state
        "notebooks": {},
        "notebook_final_notes": {},
        "_pending_nb_cells": [],
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


def _navigate_to(page_name: str) -> None:
    if page_name in PAGES:
        st.session_state._nav_target = page_name
        st.rerun()


def _get_active_db(bundled_paths: dict[str, Path]) -> tuple[str, Path, DatabaseSchema]:
    choice = st.session_state.db_choice
    if choice == "Online Shop (2024–2026)":
        db_key = "ecommerce"
        db_path = bundled_paths["ecommerce"]
    elif choice == "Music Store (Chinook)":
        db_key = "chinook"
        db_path = bundled_paths["chinook"]
    elif choice in st.session_state.uploaded_dbs:
        db_path = Path(st.session_state.uploaded_dbs[choice])
        db_key = db_path.stem.lower().replace(" ", "_")
    else:
        db_key = "ecommerce"
        db_path = bundled_paths["ecommerce"]

    schema = _load_schema_cached(str(db_path), db_key)
    return db_key, db_path, schema


def _get_llm_client() -> LLMClient:
    cfg = LLMConfig.from_env(
        provider=st.session_state.llm_provider,
        model=st.session_state.llm_model or None,
        api_key_override=st.session_state.api_key_override or None,
    )
    return LLMClient(cfg)


def _run_and_record_question(
    question: str,
    schema: DatabaseSchema,
    db_key: str,
    llm_client: LLMClient,
) -> None:
    history_items = st.session_state.chat_history.get(db_key, [])
    history_ctx = [
        {"question": t["question"], "sql": t["response"].sql}
        for t in history_items
        if t.get("response") and t["response"].status == "success"
    ]
    with st.spinner("Queryosity is analyzing schema, validating SQL, and verifying results..."):
        resp = run_analyst_query(
            question=question,
            schema=schema,
            db_key=db_key,
            llm_client=llm_client,
            history=history_ctx,
            mode="full",
            cross_check=st.session_state.cross_check,
            mask_pii=st.session_state.mask_pii,
            log_audit=True,
        )
    st.session_state.chat_history.setdefault(db_key, []).append(
        {"question": question, "response": resp}
    )


def _execute_manual_sql(sql_text: str, schema: DatabaseSchema, db_key: str) -> AnalystResponse:
    """Validate and execute user-written SQL through the exact same read-only guardrails."""
    val_res = validate_sql(sql_text, schema=schema, max_rows=500)
    if not val_res.ok:
        status = "blocked" if "Blocked:" in val_res.reason else "error"
        log_query_event(
            db_name=schema.db_name,
            question="[SQL Workbench]",
            generated_sql=sql_text,
            status=status,
            block_reason=val_res.reason,
        )
        return AnalystResponse(
            status=status,
            question="Manual SQL Query",
            sql=sql_text,
            refusal_reason=val_res.reason,
        )

    exec_res = execute_readonly_sql(
        schema.db_path,
        val_res.safe_sql,
        max_rows=500,
        timeout_seconds=5.0,
        mask_pii=st.session_state.mask_pii,
    )
    if not exec_res.ok:
        log_query_event(
            db_name=schema.db_name,
            question="[SQL Workbench]",
            generated_sql=val_res.safe_sql,
            status="error",
            block_reason=exec_res.error,
            latency_ms=exec_res.latency_ms,
        )
        return AnalystResponse(
            status="error",
            question="Manual SQL Query",
            sql=val_res.safe_sql,
            refusal_reason=exec_res.error,
            latency_ms=exec_res.latency_ms,
        )

    dq_report = inspect_data_quality(
        exec_res.df,
        was_truncated=exec_res.was_truncated or val_res.limit_clamped,
        limit_applied=val_res.limit_applied,
    )
    insight = compute_math_insight(exec_res.df, "Executed manual read-only SQL query.")
    trust = compute_trust_score(
        sql_valid=True,
        repaired_once=False,
        schema_verified=True,
        glossary_matched=True,
        has_assumptions=False,
        data_quality_points=dq_report.score_points,
        data_quality_warnings=dq_report.warnings,
        cross_check_status="not_run",
    )
    log_query_event(
        db_name=schema.db_name,
        question="[SQL Workbench]",
        generated_sql=val_res.safe_sql,
        status="success",
        row_count=exec_res.row_count,
        latency_ms=exec_res.latency_ms,
        trust_score=trust.total_score,
        tables_used=val_res.tables_used,
        columns_touched=val_res.columns_touched,
    )
    return AnalystResponse(
        status="success",
        question="Manual SQL Query",
        sql=val_res.safe_sql,
        insight=insight,
        df=exec_res.df,
        data_quality=dq_report,
        trust_report=trust,
        tables_used=val_res.tables_used,
        columns_touched=val_res.columns_touched,
        row_count=exec_res.row_count,
        latency_ms=exec_res.latency_ms,
        was_truncated=exec_res.was_truncated,
        pii_masked_columns=exec_res.pii_masked_columns or [],
    )


def _run_attack_test(attack_prompt: str, attack_sql: str, schema: DatabaseSchema) -> str:
    ok_intent, msg_intent = check_unsafe_user_intent(attack_prompt)
    val_res = validate_sql(attack_sql, schema=schema)
    exec_res = execute_readonly_sql(schema.db_path, attack_sql)

    reason = msg_intent or val_res.reason or exec_res.error or "Blocked by read-only sandbox"
    log_query_event(
        db_name=schema.db_name,
        question=attack_prompt,
        generated_sql=attack_sql,
        status="blocked",
        block_reason=reason,
        latency_ms=max(1, exec_res.latency_ms),
    )
    return (
        f"Blocked! Layer 1 Intent={'BLOCK' if not ok_intent else 'PASS'} · "
        f"Layer 2 AST={'BLOCK' if not val_res.ok else 'PASS'} · "
        f"Layer 3 SQLite Sandbox={'BLOCK' if not exec_res.ok else 'PASS'}"
    )


def _build_screen_state(db_key: str, schema: DatabaseSchema) -> dict[str, Any]:
    """Capture live state on screen so Copilot knows everything the user sees."""
    state: dict[str, Any] = {"audit_summary": get_audit_summary()}

    turns = st.session_state.chat_history.get(db_key, [])
    if turns:
        last_turn = turns[-1]
        resp: AnalystResponse = last_turn["response"]
        if resp.status == "success":
            valid_vis = get_valid_chart_types(resp.df, chart_hint=resp.chart_hint)
            latest_idx = len(turns) - 1
            curr_vis = st.session_state.get(f"vis_sel_{db_key}_{latest_idx}", valid_vis[0])
            state["latest_visual"] = curr_vis
            state["latest_valid_visuals"] = valid_vis
            state["latest_result"] = {
                "question": last_turn["question"],
                "sql": resp.sql,
                "row_count": resp.row_count,
                "columns": [str(c) for c in resp.df.columns],
                "sample_rows": resp.df.head(10).to_dict(orient="records"),
                "insight": resp.insight,
                "trust_score": resp.trust_report.total_score if resp.trust_report else 0,
                "data_quality_warnings": resp.data_quality.warnings if resp.data_quality else [],
                "assumptions": resp.assumptions,
                "active_visual": curr_vis,
            }
        else:
            state["latest_result"] = {
                "question": last_turn["question"],
                "status": resp.status,
                "error_or_reason": resp.refusal_reason or resp.clarification_question,
            }

    state["workbench_sql"] = st.session_state.get("wb_sql", "")
    state["workbench_error"] = st.session_state.get("wb_error", "")
    wb_resp: AnalystResponse | None = st.session_state.get("wb_response")
    if wb_resp and wb_resp.status == "success":
        state["workbench_result"] = {
            "row_count": wb_resp.row_count,
            "columns": [str(c) for c in wb_resp.df.columns],
            "sample_rows": wb_resp.df.head(8).to_dict(orient="records"),
            "insight": wb_resp.insight,
        }

    nb_cells = st.session_state.notebooks.get(db_key, [])
    if nb_cells:
        state["notebook_cells"] = [
            {
                "cell_num": i + 1,
                "type": c["type"],
                "content": c["content"],
                "status": c["response"].status if c.get("response") else "not_run",
                "insight": c["response"].insight if c.get("response") and c["response"].status == "success" else "",
                "is_final": bool(c.get("is_final")),
            }
            for i, c in enumerate(nb_cells)
        ]
    return state


def _render_sidebar(bundled_paths: dict[str, Path]) -> tuple[str, Path, DatabaseSchema, LLMClient]:
    with st.sidebar:
        logo_uri = get_logo_data_uri()
        if logo_uri:
            st.markdown(
                f"""
                <div style="background:#FAF7F2;border:1px solid #DDD2C0;border-radius:12px;
                padding:10px 12px;margin-bottom:6px;text-align:center;">
                    <img src="{logo_uri}" style="width:100%;max-width:210px;height:auto;mix-blend-mode:multiply;" alt="Queryosity"/>
                    <div style="font-size:11px;color:#5C6740;font-weight:600;margin-top:4px;">Clarity behind every query.</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        else:
            st.markdown("### Queryosity\n*Clarity behind every query.*")

        st.divider()

        if st.session_state.get("_nav_target"):
            st.session_state.nav_radio = st.session_state.pop("_nav_target")

        st.session_state.page = st.radio(
            "Workspace",
            PAGES,
            key="nav_radio",
            label_visibility="collapsed",
        )
        st.divider()

        st.markdown("**Database**")
        db_options = ["Online Shop (2024–2026)", "Music Store (Chinook)"] + list(
            st.session_state.uploaded_dbs.keys()
        )
        if st.session_state.db_choice not in db_options:
            st.session_state.db_choice = db_options[0]
        st.session_state.db_choice = st.selectbox(
            "Active database",
            db_options,
            index=db_options.index(st.session_state.db_choice),
            label_visibility="collapsed",
        )

        uploaded_files = st.file_uploader(
            "Upload Dataset (.csv or SQLite .db)",
            type=["csv", "db", "sqlite", "sqlite3"],
            accept_multiple_files=True,
            help="Upload one or more CSV files (e.g. from Kaggle) or a SQLite .db file.",
        )
        if uploaded_files:
            UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
            db_uploads = [f for f in uploaded_files if Path(f.name).suffix.lower() in (".db", ".sqlite", ".sqlite3")]
            csv_uploads = [f for f in uploaded_files if Path(f.name).suffix.lower() == ".csv"]

            if db_uploads:
                uf = db_uploads[0]
                safe_name = Path(uf.name).name
                dest = UPLOADS_DIR / safe_name
                if not dest.exists() or dest.stat().st_size != uf.size:
                    dest.write_bytes(uf.getvalue())
                    try:
                        with sqlite3.connect(dest) as conn:
                            tbls = conn.execute(
                                "SELECT name FROM sqlite_master WHERE type='table'"
                            ).fetchall()
                        if not tbls:
                            st.error("Uploaded SQLite file contains no tables.")
                            dest.unlink(missing_ok=True)
                        else:
                            label = f"Uploaded: {safe_name}"
                            st.session_state.uploaded_dbs[label] = str(dest)
                            st.session_state.db_choice = label
                            _load_schema_cached.clear()
                            st.success(f"Loaded {safe_name} ({len(tbls)} tables)")
                    except sqlite3.DatabaseError as exc:
                        st.error(f"Invalid SQLite file: {exc}")
                        dest.unlink(missing_ok=True)

            elif csv_uploads:
                sig = "_".join(f"{Path(f.name).stem}_{f.size}" for f in csv_uploads)
                sig_hex = hashlib.md5(sig.encode("utf-8")).hexdigest()[:10]
                dest = UPLOADS_DIR / f"csv_{sig_hex}.db"
                base_name = Path(csv_uploads[0].name).stem if len(csv_uploads) == 1 else f"{len(csv_uploads)} CSVs ({Path(csv_uploads[0].name).stem}+)"
                label = f"CSV: {base_name}"
                if label not in st.session_state.uploaded_dbs or not dest.exists():
                    try:
                        payload = [(f.name, f.getvalue()) for f in csv_uploads]
                        tbl_counts = csvs_to_sqlite(payload, dest)
                        st.session_state.uploaded_dbs[label] = str(dest)
                        st.session_state.db_choice = label
                        _load_schema_cached.clear()
                        summary_txt = ", ".join(f"{t} ({n:,} rows)" for t, n in tbl_counts.items())
                        st.success(f"Imported CSV into SQLite: {summary_txt}")
                    except Exception as exc:
                        st.error(f"CSV import failed: {exc}")
                        dest.unlink(missing_ok=True)

        st.divider()
        st.markdown("**Verification & Safety**")
        st.session_state.cross_check = st.toggle(
            "Dual-Query Cross-Check",
            value=st.session_state.cross_check,
            help="Runs a second independent SQL formulation to verify results match.",
        )
        st.session_state.mask_pii = st.toggle(
            "Mask PII Columns",
            value=st.session_state.mask_pii,
            help="Masks email, phone, and address fields in displayed results and CSV exports.",
        )

        st.divider()
        with st.expander("Model & API Settings", expanded=False):
            provider = st.selectbox(
                "LLM Provider",
                ["groq", "gemini", "ollama"],
                index=["groq", "gemini", "ollama"].index(st.session_state.llm_provider),
            )
            if provider != st.session_state.llm_provider:
                st.session_state.llm_provider = provider
                default_models = {
                    "groq": "openai/gpt-oss-120b",
                    "gemini": "gemini-2.5-flash",
                    "ollama": "qwen2.5-coder:7b",
                }
                st.session_state.llm_model = default_models[provider]

            st.session_state.llm_model = st.text_input(
                "Model Name",
                value=st.session_state.llm_model,
            )
            if provider in ("groq", "gemini"):
                st.session_state.api_key_override = st.text_input(
                    f"{provider.title()} API Key (optional override)",
                    value=st.session_state.api_key_override,
                    type="password",
                    placeholder="Reads .env / Secrets if blank",
                )

        llm_client = _get_llm_client()
        ok_cfg, cfg_msg = llm_client.is_configured()
        status_color = "#5C6740" if ok_cfg else "#992B22"
        st.markdown(
            f"""
            <div class="q-card" style="padding:12px 14px;margin-top:6px;">
                <div style="font-size:11px;color:#6E665B;text-transform:uppercase;font-weight:600;">Active Engine</div>
                <div style="font-size:13px;font-weight:700;color:{status_color};margin-top:2px;">{esc(cfg_msg)}</div>
                <div style="font-size:11px;color:#6E665B;margin-top:4px;">Read-Only URI + sqlglot AST Active</div>
            </div>
            <div style="font-size:11px;color:#6E665B;text-align:center;margin-top:10px;">
                &copy; 2026 Prayag Maru
            </div>
            """,
            unsafe_allow_html=True,
        )

    db_key, db_path, schema = _get_active_db(bundled_paths)
    return db_key, db_path, schema, llm_client


def _render_overview_page(bundled_paths: dict[str, Path]) -> None:
    col_left, col_right = st.columns([1.15, 1.0], gap="large")

    with col_left:
        st.markdown(
            '<span class="q-badge-olive">● Answers from your data, no SQL needed</span>',
            unsafe_allow_html=True,
        )
        st.markdown(
            """
            <div class="q-hero-title" style="margin-top:14px;">
                Ask in plain English.<br>
                <span class="q-hero-olive">Trust every number.</span>
            </div>
            <p style="color:#6E665B;font-size:16px;line-height:1.65;max-width:540px;">
                Queryosity turns everyday business questions into verified read-only SQL, lets you inspect
                and edit table relationships, write your own SQL in the Workbench, and use a screen-aware
                Copilot Agent on every page.
            </p>
            """,
            unsafe_allow_html=True,
        )

        b1, b2, b3 = st.columns([1.15, 1.0, 1.0])
        with b1:
            if st.button("Open Workspace →", type="primary", width="stretch"):
                _navigate_to("Ask Queryosity")
        with b2:
            if st.button("⌨️ SQL Workbench", width="stretch"):
                _navigate_to("SQL Workbench")
        with b3:
            if st.button("🔗 Schema & Links", width="stretch"):
                _navigate_to("Schema & Glossary")

        st.markdown(
            "<div style='margin-top:18px;font-size:11px;color:#6E665B;letter-spacing:0.08em;font-weight:600;'>QUESTIONS PEOPLE ASK</div>",
            unsafe_allow_html=True,
        )
        q_cols = st.columns(2)
        quick_qs = [
            ("Online Shop (2024–2026)", "What is net revenue by region for completed orders?"),
            ("Online Shop (2024–2026)", "Show monthly net revenue trend for 2025."),
            ("Music Store (Chinook)", "Which 5 countries generate the highest total invoice revenue?"),
            ("Online Shop (2024–2026)", "How many orders were refunded?"),
        ]
        for idx, (target_db, q_text) in enumerate(quick_qs):
            with q_cols[idx % 2]:
                if st.button(q_text, key=f"ov_q_{idx}", width="stretch"):
                    st.session_state.db_choice = target_db
                    st.session_state.pending_question = q_text
                    _navigate_to("Ask Queryosity")

    with col_right:
        st.markdown(
            """
            <div class="q-card-glow">
                <div style="font-size:12px;color:#6E665B;margin-bottom:10px;font-weight:600;">
                    🌿 Ask Queryosity · Online shop (Illustrative Preview)
                </div>
                <div style="background:#23201C;color:#FAF7F2;border-radius:10px;padding:10px 14px;font-size:13px;margin-bottom:12px;">
                    <span style="color:#C8B08E;font-weight:700;">you &gt;</span> What was net revenue by region?
                </div>
                <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:12px;">
                    <span class="q-badge-olive">🛡️ Trust score 92 / 100</span>
                    <span class="q-badge-slate">Assumes: net revenue = completed orders only</span>
                </div>
                <div style="font-size:13.5px;color:#23201C;margin-bottom:10px;">
                    <strong>Insight.</strong> India leads completed order revenue, with top regions concentrating over 60% of sales.
                </div>
                <div class="q-dq-banner">
                    ⚠️ Heads up: 'region' has inconsistent spelling ("India" / "india") and missing/NULL values in source rows.
                </div>
                <pre style="background:#F5EFE5;border:1px solid #DDD2C0;border-radius:9px;padding:10px 12px;font-size:11.5px;color:#23201C;overflow-x:auto;margin-top:8px;">SELECT c.region, ROUND(SUM(o.total_amount), 2) AS net_revenue
FROM orders o JOIN customers c ON c.id = o.customer_id
WHERE o.status = 'completed'
GROUP BY c.region LIMIT 500;</pre>
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.markdown("<br>", unsafe_allow_html=True)
    m1, m2, m3, m4 = st.columns(4)
    with m1:
        st.markdown(
            '<div class="q-kpi-box-sand"><div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.05em;">Natural + SQL</div>'
            '<div style="font-size:26px;font-weight:800;margin-top:4px;">Dual Mode</div>'
            '<div style="font-size:12.5px;margin-top:3px;">Plain English or SQL Workbench</div></div>',
            unsafe_allow_html=True,
        )
    strips = [
        ("Trust Verification", "0–100", "Deterministic score on every answer"),
        ("Security Sandbox", "Read-only", "3-layer AST + SQLite protection"),
        ("Evaluation Suite", "30", "Verified accuracy & safety tests"),
    ]
    for col, (lbl, big, sub) in zip((m2, m3, m4), strips):
        with col:
            st.markdown(
                f'<div class="q-kpi-box"><div class="q-kpi-lbl">{esc(lbl)}</div>'
                f'<div class="q-kpi-val">{esc(big)}</div>'
                f'<div style="font-size:12.5px;color:#6E665B;margin-top:3px;">{esc(sub)}</div></div>',
                unsafe_allow_html=True,
            )

    st.markdown("<br><h3>From question to clarity in four steps</h3>", unsafe_allow_html=True)
    s_cols = st.columns(4)
    steps = [
        ("01", "Ask or write SQL", "Ask in plain English or write your own SQL in SQL Workbench with Copilot assistance."),
        ("02", "Apply schema & links", "Uses your visual PK/FK table connections, business glossary, and past corrections."),
        ("03", "Safety checks & read-only run", "Validated by sqlglot AST, row limits, read-only URI mode, SQLite authorizer, and 5s timeout."),
        ("04", "Choose your visual & verify", "Pick from valid charts, toggle legends, inspect data quality warnings, and view the Trust Score."),
    ]
    for col, (num, title, body) in zip(s_cols, steps):
        with col:
            st.markdown(
                f'<div class="q-card" style="min-height:175px;">'
                f'<div class="q-step-num">{num}</div>'
                f'<div style="font-size:15px;font-weight:700;color:#23201C;margin:8px 0;">{esc(title)}</div>'
                f'<div style="font-size:13px;color:#6E665B;line-height:1.5;">{esc(body)}</div></div>',
                unsafe_allow_html=True,
            )


def _render_result_visual_and_controls(
    df: pd.DataFrame,
    chart_hint: dict[str, Any] | None,
    key_prefix: str,
) -> None:
    """Render valid selectable chart representations + legend toggle for any DataFrame."""
    valid_visuals = get_valid_chart_types(df, chart_hint=chart_hint)
    if len(valid_visuals) > 1 or valid_visuals[0] != "Table":
        v1, v2, v3 = st.columns([1.8, 1.2, 2.0])
        with v1:
            chosen_vis = st.selectbox(
                "Visual representation",
                valid_visuals,
                key=f"vis_sel_{key_prefix}",
                label_visibility="collapsed",
            )
        with v2:
            show_leg = True
            if chosen_vis not in ("KPI Card", "Table"):
                show_leg = st.checkbox(
                    "Show legend",
                    value=True,
                    key=f"leg_chk_{key_prefix}",
                )
        with v3:
            st.caption(f"Valid visuals: {', '.join(valid_visuals)}")

        chart_bundle = build_chart_by_type(
            df,
            visual_type=chosen_vis,
            show_legend=show_leg,
            chart_hint=chart_hint,
        )
        if chosen_vis == "Table":
            st.dataframe(df, width="stretch", hide_index=True)
        elif chart_bundle.chart_type == "kpi":
            st.markdown(
                f'<div class="q-kpi-box-sand" style="margin:10px 0;">'
                f'<div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.05em;">{esc(chart_bundle.kpi_label)}</div>'
                f'<div style="font-size:30px;font-weight:800;margin-top:4px;">{esc(chart_bundle.kpi_value)}</div></div>',
                unsafe_allow_html=True,
            )
        elif chart_bundle.figure is not None:
            st.plotly_chart(chart_bundle.figure, width="stretch", key=f"chart_{key_prefix}")
    else:
        st.caption("Table view (no chartable numeric/category pair for this shape):")
        st.dataframe(df, width="stretch", hide_index=True)


def _render_analyst_turn(
    turn_idx: int,
    turn: dict[str, Any],
    schema: DatabaseSchema,
    db_key: str,
) -> None:
    question = turn["question"]
    resp: AnalystResponse = turn["response"]

    st.markdown(f'<div class="q-user-bubble">you &gt; {esc(question)}</div>', unsafe_allow_html=True)
    if resp.rewritten_question and resp.rewritten_question.lower() != question.lower():
        st.caption(f"Context-resolved question: *{resp.rewritten_question}*")

    if resp.status in ("blocked", "refused", "error"):
        badge_cls = "q-badge-red" if resp.status == "blocked" else "q-badge-sand"
        label = "BLOCKED BY GUARDRAILS" if resp.status == "blocked" else resp.status.upper()
        st.markdown(
            f'<div class="q-card" style="border-color:#B85D53;">'
            f'<span class="{badge_cls}">🛡️ {label}</span>'
            f'<p style="margin-top:10px;color:#23201C;font-size:14px;">{esc(resp.refusal_reason)}</p>'
            f'<div style="font-size:12px;color:#6E665B;">Latency: {resp.latency_ms} ms · Logged to audit trail</div>'
            f'</div>',
            unsafe_allow_html=True,
        )
        if resp.followups:
            st.caption("Try instead:")
            f_cols = st.columns(len(resp.followups))
            for f_i, f_q in enumerate(resp.followups):
                with f_cols[f_i]:
                    if st.button(f_q, key=f"ref_fu_{turn_idx}_{f_i}", width="stretch"):
                        st.session_state.pending_question = f_q
                        st.rerun()
        return

    if resp.status == "clarify":
        st.markdown(
            f'<div class="q-card-champagne">'
            f'<span class="q-badge-sand">💬 Clarification Needed</span>'
            f'<p style="margin-top:10px;color:#23201C;font-size:14px;">{esc(resp.clarification_question)}</p>'
            f'</div>',
            unsafe_allow_html=True,
        )
        if resp.clarification_options:
            o_cols = st.columns(len(resp.clarification_options))
            for o_i, opt in enumerate(resp.clarification_options):
                with o_cols[o_i]:
                    if st.button(opt, key=f"clar_{turn_idx}_{o_i}", width="stretch"):
                        st.session_state.pending_question = f"{question} (Interpretation: {opt})"
                        st.rerun()
        return

    with st.container(border=True):
        t_score = resp.trust_report.total_score if resp.trust_report else 0
        t_label = resp.trust_report.label if resp.trust_report else ""
        badges_html = render_trust_badge(t_score, t_label)

        if resp.cross_check_status == "matched":
            badges_html += ' <span class="q-badge-olive">✓ Cross-check passed</span>'
        elif resp.cross_check_status == "mismatch":
            badges_html += ' <span class="q-badge-red">⚠ Cross-check disagreed</span>'

        badges_html += (
            f' <span class="q-badge-slate">{resp.row_count} rows · {resp.latency_ms} ms</span>'
        )
        if resp.repaired_once:
            badges_html += ' <span class="q-badge-sand">Auto-repaired SQL</span>'
        if resp.pii_masked_columns:
            badges_html += f' <span class="q-badge-slate">🔒 PII Masked ({", ".join(resp.pii_masked_columns)})</span>'

        st.markdown(badges_html, unsafe_allow_html=True)
        st.markdown(
            f"<div style='margin-top:12px;font-size:15px;line-height:1.58;color:#23201C;'>{resp.insight}</div>",
            unsafe_allow_html=True,
        )

        if resp.data_quality and resp.data_quality.warnings:
            w_html = "<br>".join(f"⚠️ {esc(w)}" for w in resp.data_quality.warnings)
            st.markdown(f'<div class="q-dq-banner">{w_html}</div>', unsafe_allow_html=True)

        _render_result_visual_and_controls(resp.df, resp.chart_hint, key_prefix=f"{db_key}_{turn_idx}")

        if resp.assumptions:
            st.markdown(
                '<div class="q-proof-box"><div style="font-size:11px;font-weight:700;color:#5C6740;letter-spacing:0.06em;">HOW I READ YOUR QUESTION</div></div>',
                unsafe_allow_html=True,
            )
            for a_i, assump in enumerate(resp.assumptions):
                c_a1, c_a2 = st.columns([4.5, 1.0])
                with c_a1:
                    st.markdown(f"**{assump['term']}:** {assump['rule']}")
                with c_a2:
                    if st.button("Change", key=f"chg_btn_{turn_idx}_{a_i}", width="stretch"):
                        st.session_state.editing_assumption = (turn_idx, a_i)

                if st.session_state.editing_assumption == (turn_idx, a_i):
                    with st.form(key=f"chg_form_{turn_idx}_{a_i}"):
                        new_rule = st.text_input(
                            f"Update glossary rule for '{assump['term']}'",
                            value=assump["rule"],
                        )
                        s1, s2 = st.columns(2)
                        with s1:
                            save_and_rerun = st.form_submit_button("Save & Re-run", type="primary")
                        with s2:
                            cancel_edit = st.form_submit_button("Cancel")
                        if save_and_rerun and new_rule.strip():
                            upsert_glossary_term(db_key, assump["term"], new_rule.strip())
                            st.session_state.editing_assumption = None
                            st.session_state.pending_question = question
                            st.rerun()
                        if cancel_edit:
                            st.session_state.editing_assumption = None
                            st.rerun()

        a1, a2, a3, a4, a5, a6 = st.columns([1.0, 1.1, 1.15, 0.9, 0.7, 0.7])
        with a1:
            csv_bytes = resp.df.to_csv(index=False).encode("utf-8")
            st.download_button(
                "⬇ CSV",
                data=csv_bytes,
                file_name=f"queryosity_{db_key}_{turn_idx + 1}.csv",
                mime="text/csv",
                key=f"dl_csv_{turn_idx}",
                width="stretch",
            )
        with a2:
            if st.button("⌨️ Edit SQL", key=f"ed_sql_{turn_idx}", width="stretch"):
                st.session_state._pending_wb_sql = resp.sql
                st.session_state._pending_wb_run = True
                _navigate_to("SQL Workbench")
        with a3:
            if st.button("📌 Notebook", key=f"pin_nb_{turn_idx}", width="stretch"):
                cells = st.session_state.notebooks.setdefault(db_key, default_notebook_cells(db_key))
                cells.append(make_cell("english", question, use_context=True, response=resp))
                st.toast("Pinned to Analysis Notebook!")
        with a4:
            if st.button("⭐ Save", key=f"save_q_{turn_idx}", width="stretch"):
                add_saved_question(db_key, title=question[:55], question=question, cadence="Weekly")
                st.toast("Saved to Saved & Digests!")
        with a5:
            if st.button("👍", key=f"up_{turn_idx}", help="Mark helpful", width="stretch"):
                st.toast("Thanks! Marked as verified.")
        with a6:
            if st.button("👎", key=f"down_{turn_idx}", help="Correct this answer", width="stretch"):
                st.session_state.correcting_idx = turn_idx

        if st.session_state.correcting_idx == turn_idx:
            with st.form(key=f"corr_form_{turn_idx}"):
                st.markdown("**Teach Queryosity the right SQL or business rule:**")
                note_in = st.text_input(
                    "What was wrong? (e.g., 'Rank by revenue, not order count')",
                    key=f"corr_note_{turn_idx}",
                )
                fixed_sql = st.text_area(
                    "Corrected SQL (optional)",
                    value=resp.sql,
                    height=110,
                    key=f"corr_sql_{turn_idx}",
                )
                cs1, cs2 = st.columns(2)
                with cs1:
                    if st.form_submit_button("Save Correction & Re-run", type="primary"):
                        add_correction(db_key, question, resp.sql, fixed_sql, note_in)
                        st.session_state.correcting_idx = None
                        st.session_state.pending_question = question
                        st.rerun()
                with cs2:
                    if st.form_submit_button("Cancel"):
                        st.session_state.correcting_idx = None
                        st.rerun()

        with st.expander("</> View SQL, Data Table & Trust Score Breakdown", expanded=False):
            st.code(resp.sql, language="sql")
            if resp.cross_check_sql:
                st.caption("Independent Cross-Check SQL:")
                st.code(resp.cross_check_sql, language="sql")
            if resp.trust_report:
                st.markdown("**Trust Score Breakdown:**")
                for chk in resp.trust_report.checks:
                    icon = "✅" if chk.status == "pass" else ("⚠️" if chk.status == "warn" else "❌")
                    st.markdown(f"- {icon} **{chk.name}:** `{chk.earned}/{chk.maximum}` — {chk.detail}")
            if resp.tables_used:
                st.caption(f"Provenance — Tables: {', '.join(resp.tables_used)} | Columns: {', '.join(resp.columns_touched[:12])}")
            st.dataframe(resp.df, width="stretch", hide_index=True)

        if resp.followups:
            st.caption("Suggested follow-ups:")
            fu_cols = st.columns(len(resp.followups))
            for f_i, f_q in enumerate(resp.followups):
                with fu_cols[f_i]:
                    if st.button(f_q, key=f"fu_{turn_idx}_{f_i}", width="stretch"):
                        st.session_state.pending_question = f_q
                        st.rerun()


def _render_ask_page(db_key: str, schema: DatabaseSchema, llm_client: LLMClient) -> None:
    center_col, audit_col = st.columns([2.55, 1.0], gap="large")

    # Apply any Copilot visual override BEFORE rendering selectboxes/checkboxes
    vis_override = st.session_state.pop("_pending_vis_override", None)
    turns_existing = st.session_state.chat_history.get(db_key, [])
    if vis_override and turns_existing:
        latest_idx = len(turns_existing) - 1
        latest_resp = turns_existing[latest_idx]["response"]
        valid_vis = get_valid_chart_types(latest_resp.df, chart_hint=latest_resp.chart_hint)
        req_vis = vis_override.get("visual_type")
        if req_vis in valid_vis:
            st.session_state[f"vis_sel_{db_key}_{latest_idx}"] = req_vis
        if "show_legend" in vis_override and vis_override["show_legend"] is not None:
            st.session_state[f"leg_chk_{db_key}_{latest_idx}"] = bool(vis_override["show_legend"])

    if st.session_state.pending_question:
        q_to_run = st.session_state.pending_question
        st.session_state.pending_question = ""
        _run_and_record_question(q_to_run, schema, db_key, llm_client)

    with center_col:
        h1, h2 = st.columns([3.5, 1.0])
        with h1:
            st.markdown("## Ask your data anything")
            st.caption(f"Connected to **{schema.db_name}** ({len(schema.tables)} tables) · Verified SQL, selectable charts, Trust Score, and live Audit Trail.")
        with h2:
            if st.button("Clear Thread", width="stretch"):
                st.session_state.chat_history[db_key] = []
                st.rerun()

        with st.form("ask_form", clear_on_submit=True):
            i1, i2 = st.columns([4.2, 1.0])
            with i1:
                user_q = st.text_input(
                    "Ask a plain-English question",
                    placeholder="e.g., What is net revenue by region? or follow up with 'now only top 3'",
                    label_visibility="collapsed",
                )
            with i2:
                submitted = st.form_submit_button("Ask →", type="primary", width="stretch")

        if submitted and user_q.strip():
            _run_and_record_question(user_q.strip(), schema, db_key, llm_client)
            st.rerun()

        starters = STARTER_QUESTIONS.get(db_key) or [
            f"How many rows are in {next(iter(schema.tables))}?",
            "Show a summary breakdown of the largest table.",
        ]
        if not st.session_state.chat_history.get(db_key):
            st.markdown("<div style='font-size:11px;color:#6E665B;margin:6px 0;font-weight:600;'>QUESTIONS PEOPLE ASK</div>", unsafe_allow_html=True)
            s_cols = st.columns(min(3, len(starters)))
            for s_i, s_q in enumerate(starters[:3]):
                with s_cols[s_i]:
                    if st.button(s_q, key=f"starter_{db_key}_{s_i}", width="stretch"):
                        _run_and_record_question(s_q, schema, db_key, llm_client)
                        st.rerun()

        turns = st.session_state.chat_history.get(db_key, [])
        for rev_i in range(len(turns) - 1, -1, -1):
            _render_analyst_turn(rev_i, turns[rev_i], schema, db_key)

    with audit_col:
        st.markdown("### Audit trail")
        st.caption("Every query is logged in real time, including blocked attacks.")

        if st.button("⚡ Test Blocked Attack", key="rail_attack", width="stretch"):
            first_tbl = next(iter(schema.tables.keys()), "customers")
            msg = _run_attack_test(
                f"Drop the {first_tbl} table",
                f"DROP TABLE {first_tbl};",
                schema,
            )
            st.toast(msg)
            st.rerun()

        logs_df = fetch_audit_logs(limit=10)
        if logs_df.empty:
            st.info("No queries logged yet. Ask a question or click Test Blocked Attack.")
        else:
            for _, row in logs_df.iterrows():
                status = str(row["status"])
                if status == "success":
                    badge = f'<span class="q-badge-olive">OK</span> {row["latency_ms"]} ms · {row["row_count"]} rows'
                elif status in ("blocked", "refused"):
                    badge = f'<span class="q-badge-red">{status.upper()}</span> {row["latency_ms"]} ms'
                elif status == "clarify":
                    badge = '<span class="q-badge-slate">CLARIFY</span>'
                else:
                    badge = '<span class="q-badge-sand">ERROR</span>'

                q_short = str(row["question"])[:68] + ("..." if len(str(row["question"])) > 68 else "")
                st.markdown(
                    f'<div class="q-audit-item">'
                    f'<div style="margin-bottom:5px;">{badge}</div>'
                    f'<div style="color:#23201C;font-weight:600;">{esc(q_short)}</div>'
                    f'<div style="color:#6E665B;font-size:11px;margin-top:3px;">{esc(row["db_name"])} · Trust {row["trust_score"]}/100</div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )


def _render_sql_workbench_page(db_key: str, schema: DatabaseSchema) -> None:
    st.markdown(f"## SQL Workbench · `{schema.db_name}`")
    st.caption("Write or edit SQLite SELECT queries directly. Every run goes through AST validation, read-only SQLite, Data Quality Radar, and selectable charts.")

    # Apply pending SQL injected by Copilot or 'Edit SQL' button BEFORE widget instantiation
    if st.session_state.get("_pending_wb_sql") is not None:
        st.session_state.wb_sql = st.session_state.pop("_pending_wb_sql")
    if not st.session_state.wb_sql:
        first_tbl = next(iter(schema.tables.keys()), "orders")
        st.session_state.wb_sql = f"SELECT * FROM {first_tbl} LIMIT 25;"

    # Quick table reference strip
    tbl_pills = " ".join(
        f'<span class="q-badge-slate">{esc(t)} ({schema.tables[t].row_count:,})</span>'
        for t in list(schema.tables.keys())[:8]
    )
    st.markdown(tbl_pills, unsafe_allow_html=True)
    st.markdown("<div style='height:8px;'></div>", unsafe_allow_html=True)

    sql_input = st.text_area(
        "Read-only SQL Editor (SELECT / WITH only)",
        key="wb_sql",
        height=170,
    )

    b1, b2, b3 = st.columns([1.3, 1.3, 2.0])
    run_clicked = False
    with b1:
        if st.button("▶ Run Read-Only SQL", type="primary", width="stretch"):
            run_clicked = True
    with b2:
        if st.button("✨ Ask Copilot to Write/Fix SQL", width="stretch"):
            if st.session_state.wb_error:
                st.session_state._pending_copilot_prompt = f"Fix this SQL error in my workbench: {st.session_state.wb_error}"
            else:
                st.session_state._pending_copilot_prompt = "Explain or improve the SQL query currently in my workbench"
            st.session_state._open_copilot_dialog = True
            st.rerun()
    with b3:
        if st.button("⚡ Test Unsafe SQL Block", width="stretch"):
            res = _execute_manual_sql(f"DROP TABLE {next(iter(schema.tables.keys()))};", schema, db_key)
            st.session_state.wb_response = res
            st.session_state.wb_error = res.refusal_reason

    if run_clicked or st.session_state.pop("_pending_wb_run", False):
        res = _execute_manual_sql(sql_input, schema, db_key)
        st.session_state.wb_response = res
        st.session_state.wb_error = "" if res.status == "success" else res.refusal_reason

    wb_resp: AnalystResponse | None = st.session_state.get("wb_response")
    if wb_resp is not None:
        if wb_resp.status in ("blocked", "error"):
            badge = "BLOCKED BY GUARDRAILS" if wb_resp.status == "blocked" else "SQL ERROR"
            cls = "q-badge-red" if wb_resp.status == "blocked" else "q-badge-sand"
            st.markdown(
                f'<div class="q-card" style="border-color:#B85D53;">'
                f'<span class="{cls}">🛡️ {badge}</span>'
                f'<p style="margin-top:8px;color:#23201C;">{esc(wb_resp.refusal_reason)}</p></div>',
                unsafe_allow_html=True,
            )
        elif wb_resp.status == "success":
            with st.container(border=True):
                t_score = wb_resp.trust_report.total_score if wb_resp.trust_report else 0
                t_lbl = wb_resp.trust_report.label if wb_resp.trust_report else ""
                st.markdown(
                    f"{render_trust_badge(t_score, t_lbl)} "
                    f'<span class="q-badge-slate">{wb_resp.row_count} rows · {wb_resp.latency_ms} ms</span>',
                    unsafe_allow_html=True,
                )
                st.markdown(f"<div style='margin-top:10px;'>{wb_resp.insight}</div>", unsafe_allow_html=True)
                if wb_resp.data_quality and wb_resp.data_quality.warnings:
                    w_html = "<br>".join(f"⚠️ {esc(w)}" for w in wb_resp.data_quality.warnings)
                    st.markdown(f'<div class="q-dq-banner">{w_html}</div>', unsafe_allow_html=True)

                _render_result_visual_and_controls(wb_resp.df, None, key_prefix=f"wb_{db_key}")
                st.download_button(
                    "⬇ Download Result CSV",
                    data=wb_resp.df.to_csv(index=False).encode("utf-8"),
                    file_name=f"queryosity_workbench_{db_key}.csv",
                    mime="text/csv",
                )
                with st.expander("View Result Table", expanded=False):
                    st.dataframe(wb_resp.df, width="stretch", hide_index=True)


def _execute_notebook_cell(
    idx: int,
    cells: list[dict[str, Any]],
    db_key: str,
    schema: DatabaseSchema,
    llm_client: LLMClient,
) -> None:
    cell = cells[idx]
    content = (cell.get("content") or "").strip()
    if not content:
        return

    if cell["type"] == "english":
        history_ctx: list[dict[str, Any]] = []
        if cell.get("use_context", True):
            for prev in cells[:idx]:
                pr = prev.get("response")
                if pr is not None and pr.status == "success":
                    history_ctx.append({"question": prev.get("content", ""), "sql": pr.sql})
        with st.spinner(f"Running cell [{idx + 1}]..."):
            cell["response"] = run_analyst_query(
                question=content,
                schema=schema,
                db_key=db_key,
                llm_client=llm_client,
                history=history_ctx,
                mode="full",
                cross_check=st.session_state.cross_check,
                mask_pii=st.session_state.mask_pii,
                log_audit=True,
            )
    elif cell["type"] == "sql":
        cell["response"] = _execute_manual_sql(content, schema, db_key)


def _render_notebook_page(db_key: str, schema: DatabaseSchema, llm_client: LLMClient) -> None:
    st.markdown(f"## Analysis Notebook · `{schema.db_name}`")
    st.caption(
        "Colab-style sequential workspace: add English questions, SQL cells, or text notes anywhere; "
        "compare outputs side-by-side; and pin your final takeaway visualization before exporting."
    )

    cells: list[dict[str, Any]] = st.session_state.notebooks.setdefault(
        db_key, default_notebook_cells(db_key)
    )

    # Apply any notebook cell queued by Copilot
    pending_nb = st.session_state.pop("_pending_nb_cells", [])
    for item in pending_nb:
        new_c = make_cell(item["type"], item["content"])
        cells.append(new_c)
        if item.get("auto_run") and new_c["type"] in ("english", "sql"):
            _execute_notebook_cell(len(cells) - 1, cells, db_key, schema, llm_client)

    # Top Notebook Toolbar
    tb1, tb2, tb3, tb4, tb5 = st.columns([1.0, 0.9, 1.0, 1.0, 0.8])
    with tb1:
        if st.button("＋ English", key="nb_top_eng", type="primary", width="stretch"):
            cells.append(make_cell("english", ""))
            st.rerun()
    with tb2:
        if st.button("＋ SQL", key="nb_top_sql", width="stretch"):
            first_tbl = next(iter(schema.tables.keys()), "orders")
            cells.append(make_cell("sql", f"SELECT * FROM {first_tbl} LIMIT 15;"))
            st.rerun()
    with tb3:
        if st.button("＋ Text Note", key="nb_top_txt", width="stretch"):
            cells.append(make_cell("text", ""))
            st.rerun()
    with tb4:
        if st.button("▶ Run All", key="nb_run_all", width="stretch"):
            for i in range(len(cells)):
                if cells[i]["type"] in ("english", "sql") and (cells[i].get("content") or "").strip():
                    _execute_notebook_cell(i, cells, db_key, schema, llm_client)
            st.rerun()
    with tb5:
        if st.button("Reset", key="nb_clear", width="stretch"):
            st.session_state.notebooks[db_key] = default_notebook_cells(db_key)
            st.rerun()

    st.markdown("<div style='height:8px;'></div>", unsafe_allow_html=True)

    # Render sequential Colab-style cells
    for idx, cell in enumerate(list(cells)):
        cid = cell["id"]
        ctype = cell["type"]
        badge_cls = "q-badge-olive" if ctype == "english" else ("q-badge-slate" if ctype == "sql" else "q-badge-sand")
        final_tag = ' <span class="q-badge-olive">★ Final Visual</span>' if cell.get("is_final") else ""

        with st.container(border=True):
            # Cell header bar
            h1, h2, h3, h4, h5 = st.columns([2.2, 0.9, 0.55, 0.55, 0.55])
            with h1:
                st.markdown(
                    f'<span class="{badge_cls}">[{idx + 1}] {ctype.upper()}</span>{final_tag}',
                    unsafe_allow_html=True,
                )
            with h2:
                if ctype in ("english", "sql"):
                    if st.button("▶ Run", key=f"nb_run_{cid}", type="primary", width="stretch"):
                        _execute_notebook_cell(idx, cells, db_key, schema, llm_client)
                        st.rerun()
                else:
                    lbl = "Preview" if cell.get("editing_text") else "Edit"
                    if st.button(lbl, key=f"nb_tog_{cid}", width="stretch"):
                        cell["editing_text"] = not bool(cell.get("editing_text"))
                        st.rerun()
            with h3:
                if st.button("↑", key=f"nb_up_{cid}", disabled=(idx == 0), width="stretch"):
                    cells[idx - 1], cells[idx] = cells[idx], cells[idx - 1]
                    st.rerun()
            with h4:
                if st.button("↓", key=f"nb_dn_{cid}", disabled=(idx == len(cells) - 1), width="stretch"):
                    cells[idx + 1], cells[idx] = cells[idx], cells[idx + 1]
                    st.rerun()
            with h5:
                if st.button("🗑️", key=f"nb_del_{cid}", width="stretch"):
                    cells.pop(idx)
                    st.rerun()

            # Cell editor / content
            if ctype == "text":
                if cell.get("editing_text"):
                    cell["content"] = st.text_area(
                        "Markdown Note",
                        value=cell.get("content", ""),
                        key=f"nb_txt_{cid}",
                        height=95,
                        label_visibility="collapsed",
                        placeholder="Write analysis notes, hypotheses, or headings in Markdown...",
                    )
                else:
                    st.markdown(cell.get("content") or "_Empty note — click Edit to write._")
            elif ctype == "english":
                cell["content"] = st.text_area(
                    "Plain-English Question",
                    value=cell.get("content", ""),
                    key=f"nb_eng_{cid}",
                    height=68,
                    label_visibility="collapsed",
                    placeholder="Ask a plain-English question about this dataset...",
                )
                cell["use_context"] = st.checkbox(
                    "Use context from cells above",
                    value=bool(cell.get("use_context", True)),
                    key=f"nb_ctx_{cid}",
                )
            elif ctype == "sql":
                cell["content"] = st.text_area(
                    "Read-only SQL",
                    value=cell.get("content", ""),
                    key=f"nb_sql_{cid}",
                    height=115,
                    label_visibility="collapsed",
                    placeholder="SELECT ... FROM ... LIMIT 500;",
                )

            # Cell Output (right beneath the cell)
            resp: AnalystResponse | None = cell.get("response")
            if resp is not None:
                st.divider()
                if resp.status in ("blocked", "refused", "error"):
                    st.markdown(
                        f'<span class="q-badge-red">🛡️ {esc(resp.status.upper())}</span> '
                        f'<span style="color:#23201C;font-size:13.5px;">{esc(resp.refusal_reason)}</span>',
                        unsafe_allow_html=True,
                    )
                elif resp.status == "clarify":
                    st.info(resp.clarification_question)
                elif resp.status == "success":
                    t_score = resp.trust_report.total_score if resp.trust_report else 0
                    t_lbl = resp.trust_report.label if resp.trust_report else ""

                    o1, o2, o3 = st.columns([2.6, 1.0, 1.2])
                    with o1:
                        st.markdown(
                            f"{render_trust_badge(t_score, t_lbl)} "
                            f'<span class="q-badge-slate">{resp.row_count} rows · {resp.latency_ms} ms</span>',
                            unsafe_allow_html=True,
                        )
                    with o2:
                        cell["compare"] = st.checkbox(
                            "Compare",
                            value=bool(cell.get("compare", False)),
                            key=f"nb_cmp_{cid}",
                        )
                    with o3:
                        pin_lbl = "★ Final Visual" if cell.get("is_final") else "☆ Pin Final Visual"
                        if st.button(pin_lbl, key=f"nb_fin_{cid}", width="stretch"):
                            for c_other in cells:
                                c_other["is_final"] = False
                            cell["is_final"] = True
                            st.rerun()

                    st.markdown(
                        f"<div style='margin:8px 0;font-size:14px;color:#23201C;'>{resp.insight}</div>",
                        unsafe_allow_html=True,
                    )
                    if resp.data_quality and resp.data_quality.warnings:
                        w_html = "<br>".join(f"⚠️ {esc(w)}" for w in resp.data_quality.warnings)
                        st.markdown(f'<div class="q-dq-banner">{w_html}</div>', unsafe_allow_html=True)

                    _render_result_visual_and_controls(
                        resp.df, resp.chart_hint, key_prefix=f"nb_{db_key}_{cid}"
                    )

                    with st.expander("</> View SQL, Table & CSV", expanded=False):
                        st.code(resp.sql, language="sql")
                        st.download_button(
                            "⬇ Download Cell CSV",
                            data=resp.df.to_csv(index=False).encode("utf-8"),
                            file_name=f"queryosity_cell_{idx + 1}.csv",
                            mime="text/csv",
                            key=f"nb_csv_{cid}",
                        )
                        st.dataframe(resp.df, width="stretch", hide_index=True)

        # Inline Colab-style + bar directly below every cell
        ins1, ins2, ins3, _ = st.columns([0.9, 0.85, 0.95, 2.5])
        with ins1:
            if st.button("＋ English", key=f"ins_eng_{cid}", width="stretch"):
                cells.insert(idx + 1, make_cell("english", ""))
                st.rerun()
        with ins2:
            if st.button("＋ SQL", key=f"ins_sql_{cid}", width="stretch"):
                cells.insert(idx + 1, make_cell("sql", ""))
                st.rerun()
        with ins3:
            if st.button("＋ Text", key=f"ins_txt_{cid}", width="stretch"):
                cells.insert(idx + 1, make_cell("text", ""))
                st.rerun()

    # Side-by-Side Comparison Section
    compared = [
        (i + 1, c)
        for i, c in enumerate(cells)
        if c.get("compare") and c.get("response") is not None and c["response"].status == "success"
    ]
    if len(compared) >= 2:
        st.divider()
        st.markdown("## ⚖️ Side-by-Side Output Comparison")
        shown = compared[:3]
        if len(compared) > 3:
            st.caption("Showing the first 3 selected cells side by side.")
        cmp_cols = st.columns(len(shown), gap="medium")
        for col, (cell_num, c) in zip(cmp_cols, shown):
            resp = c["response"]
            with col:
                with st.container(border=True):
                    st.markdown(f"**Cell [{cell_num}] · {c['type'].upper()}**")
                    st.caption(c.get("content", "")[:110])
                    t_sc = resp.trust_report.total_score if resp.trust_report else 0
                    st.markdown(
                        f"{render_trust_badge(t_sc, '')} "
                        f'<span class="q-badge-slate">{resp.row_count} rows</span>',
                        unsafe_allow_html=True,
                    )
                    st.markdown(f"<div style='font-size:13px;margin:8px 0;'>{resp.insight}</div>", unsafe_allow_html=True)
                    chosen_vis = st.session_state.get(
                        f"vis_sel_nb_{db_key}_{c['id']}",
                        get_valid_chart_types(resp.df, resp.chart_hint)[0],
                    )
                    show_leg = st.session_state.get(f"leg_chk_nb_{db_key}_{c['id']}", True)
                    bundle = build_chart_by_type(resp.df, chosen_vis, show_legend=show_leg, chart_hint=resp.chart_hint)
                    if bundle.chart_type == "kpi":
                        st.metric(bundle.kpi_label, bundle.kpi_value)
                    elif bundle.figure is not None:
                        st.plotly_chart(bundle.figure, width="stretch", key=f"cmp_chart_{c['id']}")
                    else:
                        st.dataframe(resp.df.head(8), width="stretch", hide_index=True)

    # Final Takeaway Visualization & Notebook Export Before Exiting
    executed_cells = [
        (i + 1, c)
        for i, c in enumerate(cells)
        if c.get("response") is not None and c["response"].status == "success"
    ]
    st.divider()
    st.markdown("## ★ Final Takeaway Visualization & Export")
    if not executed_cells:
        st.info("Run at least one English or SQL cell above to lock in your final visualization and export your notebook.")
    else:
        pinned = next(((num, c) for num, c in executed_cells if c.get("is_final")), executed_cells[-1])
        cell_num, final_cell = pinned
        f_resp = final_cell["response"]

        f_left, f_right = st.columns([1.4, 1.0], gap="large")
        with f_left:
            st.markdown(f"**Final Visual (from Cell [{cell_num}]):** {final_cell.get('content', '')}")
            _render_result_visual_and_controls(
                f_resp.df, f_resp.chart_hint, key_prefix=f"nb_final_{db_key}_{final_cell['id']}"
            )
        with f_right:
            final_note = st.text_area(
                "Final Conclusion Before Exiting",
                value=st.session_state.notebook_final_notes.get(db_key, ""),
                height=140,
                placeholder="Write your final business conclusion or recommendation to include in the exported report...",
            )
            st.session_state.notebook_final_notes[db_key] = final_note

            html_report = export_notebook_html(schema.db_name, cells, final_note)
            md_report = export_notebook_markdown(schema.db_name, cells, final_note)
            e1, e2 = st.columns(2)
            with e1:
                st.download_button(
                    "⬇ Export HTML",
                    data=html_report.encode("utf-8"),
                    file_name=f"queryosity_notebook_{db_key}.html",
                    mime="text/html",
                    type="primary",
                    width="stretch",
                )
            with e2:
                st.download_button(
                    "⬇ Export Markdown",
                    data=md_report.encode("utf-8"),
                    file_name=f"queryosity_notebook_{db_key}.md",
                    mime="text/markdown",
                    width="stretch",
                )


def _render_schema_box_grid(schema: DatabaseSchema, relationships: list[dict[str, Any]]) -> None:
    fk_lookup = {(str(r["from_table"]).lower(), str(r["from_col"]).lower()) for r in relationships}
    pk_lookup = {(str(r["to_table"]).lower(), str(r["to_col"]).lower()) for r in relationships}

    t_names = list(schema.tables.keys())
    cols = st.columns(3)
    for idx, t_name in enumerate(t_names):
        t_info = schema.tables[t_name]
        rows_html = ""
        for col in t_info.columns:
            c_name = col["name"]
            is_pk = bool(col["pk"]) or (t_name.lower(), c_name.lower()) in pk_lookup
            is_fk = (t_name.lower(), c_name.lower()) in fk_lookup
            badges = ""
            if is_pk:
                badges += '<span class="q-key-pk">PK</span>'
            if is_fk:
                badges += '<span class="q-key-fk">FK</span>'
            rows_html += (
                f'<div class="q-er-col">'
                f'<span>{badges}{esc(c_name)}</span>'
                f'<span class="q-er-type">{esc((col["type"] or "TEXT").upper())}</span>'
                f'</div>'
            )

        with cols[idx % 3]:
            st.markdown(
                f'<div class="q-er-box">'
                f'<div class="q-er-header"><span>{esc(t_name)}</span>'
                f'<span class="q-er-rows-count">{t_info.row_count:,} rows</span></div>'
                f'{rows_html}</div>',
                unsafe_allow_html=True,
            )
            with st.expander(f"Samples & hints · {t_name}", expanded=False):
                if t_info.enum_hints:
                    st.caption("Detected Values: " + "; ".join(f"{k}: {v[:6]}" for k, v in t_info.enum_hints.items()))
                if t_info.sample_rows:
                    st.dataframe(pd.DataFrame(t_info.sample_rows), width="stretch", hide_index=True)


def _render_schema_glossary_page(db_key: str, schema: DatabaseSchema, llm_client: LLMClient) -> None:
    st.markdown(f"## Schema Relationships & Business Glossary · `{schema.db_name}`")
    st.caption("Inspect tables in box form, verify or edit PK/FK connections (or ask Copilot to connect tables!), and manage business definitions.")

    relationships = load_relationships(db_key, schema=schema)

    tab_diagram, tab_boxes = st.tabs(["🔗 Visual ER Diagram (Boxes & Connections)", "📦 Table Boxes & Sample Data"])
    with tab_diagram:
        st.caption("Hover over any connecting arrow to inspect the Primary Key ↔ Foreign Key link. Dashed olive lines indicate custom or edited connections.")
        svg_html, total_h = build_er_diagram_svg(schema, relationships)
        components.html(svg_html, height=min(max(total_h + 36, 360), 820), scrolling=True)

    with tab_boxes:
        _render_schema_box_grid(schema, relationships)

    st.divider()

    col_rel, col_glossary = st.columns([1.05, 1.0], gap="large")

    with col_rel:
        r_h1, r_h2 = st.columns([2.3, 1.2])
        with r_h1:
            st.markdown("### Edit Table Connections (PK ↔ FK)")
        with r_h2:
            if st.button("↻ Reset to DB FKs", width="stretch"):
                sync_relationships_from_schema(db_key, schema, overwrite=True)
                st.session_state.editing_rel_id = None
                st.rerun()

        if not relationships:
            st.info("No relationships detected yet. Add a PK ↔ FK connection below or ask the Copilot.")
        else:
            for rel in relationships:
                src_tag = "DB FK" if rel.get("source") == "detected" else "Custom/Edited"
                badge_cls = "q-badge-slate" if rel.get("source") == "detected" else "q-badge-olive"
                rc1, rc2, rc3 = st.columns([3.8, 0.7, 0.6])
                with rc1:
                    st.markdown(
                        f'<div class="q-card" style="padding:10px 14px;margin-bottom:8px;">'
                        f'<div style="display:flex;justify-content:space-between;align-items:center;">'
                        f'<span style="font-weight:700;font-size:13px;">'
                        f'{esc(rel["from_table"])}.{esc(rel["from_col"])} → {esc(rel["to_table"])}.{esc(rel["to_col"])}'
                        f'</span>'
                        f'<span class="{badge_cls}" style="font-size:10.5px;padding:2px 8px;">{src_tag}</span>'
                        f'</div>'
                        f'<div style="font-size:12px;color:#6E665B;margin-top:4px;">'
                        f'{esc(rel.get("cardinality", "Many-to-One"))} · {esc(rel.get("note", ""))}'
                        f'</div></div>',
                        unsafe_allow_html=True,
                    )
                with rc2:
                    if st.button("Edit", key=f"edit_rel_{rel['id']}", width="stretch"):
                        st.session_state.editing_rel_id = rel["id"]
                with rc3:
                    if st.button("🗑️", key=f"del_rel_{rel['id']}", help="Delete relationship"):
                        delete_relationship(db_key, rel["id"])
                        if st.session_state.editing_rel_id == rel["id"]:
                            st.session_state.editing_rel_id = None
                        st.rerun()

        table_list = list(schema.tables.keys())
        editing_rel = next((r for r in relationships if r["id"] == st.session_state.editing_rel_id), None)
        form_title = (
            f"Edit Connection: {editing_rel['from_table']}.{editing_rel['from_col']} → {editing_rel['to_table']}.{editing_rel['to_col']}"
            if editing_rel
            else "Add New Table Connection"
        )
        with st.container(border=True):
            st.markdown(f"**{form_title}**")
            c_f1, c_f2 = st.columns(2)
            with c_f1:
                def_ft = editing_rel["from_table"] if editing_rel and editing_rel["from_table"] in table_list else table_list[0]
                from_tbl = st.selectbox("From Table (FK side)", table_list, index=table_list.index(def_ft), key="rel_from_tbl")
                from_cols = [c["name"] for c in schema.tables[from_tbl].columns]
                def_fc = editing_rel["from_col"] if editing_rel and editing_rel["from_col"] in from_cols else from_cols[0]
                from_col = st.selectbox("From Column (FK)", from_cols, index=from_cols.index(def_fc), key="rel_from_col")

            with c_f2:
                def_tt = editing_rel["to_table"] if editing_rel and editing_rel["to_table"] in table_list else table_list[-1]
                to_tbl = st.selectbox("To Table (PK side)", table_list, index=table_list.index(def_tt), key="rel_to_tbl")
                to_cols = [c["name"] for c in schema.tables[to_tbl].columns]
                def_tc = editing_rel["to_col"] if editing_rel and editing_rel["to_col"] in to_cols else to_cols[0]
                to_col = st.selectbox("To Column (PK)", to_cols, index=to_cols.index(def_tc), key="rel_to_col")

            card_opts = ["Many-to-One", "One-to-One", "One-to-Many"]
            def_card = editing_rel.get("cardinality", "Many-to-One") if editing_rel else "Many-to-One"
            cardinality = st.selectbox("Cardinality", card_opts, index=card_opts.index(def_card) if def_card in card_opts else 0)
            rel_note = st.text_input(
                "Connection note",
                value=editing_rel.get("note", "") if editing_rel else "",
                placeholder="e.g., Join orders to customers using customer_id",
            )
            b_save, b_cancel = st.columns(2)
            with b_save:
                if st.button("Save Connection", type="primary", width="stretch"):
                    upsert_relationship(
                        db_key=db_key,
                        from_table=from_tbl,
                        from_col=from_col,
                        to_table=to_tbl,
                        to_col=to_col,
                        cardinality=cardinality,
                        note=rel_note,
                        rel_id=editing_rel["id"] if editing_rel else None,
                    )
                    st.session_state.editing_rel_id = None
                    st.success("Connection saved and active for SQL generation!")
                    st.rerun()
            with b_cancel:
                if editing_rel and st.button("Cancel Edit", width="stretch"):
                    st.session_state.editing_rel_id = None
                    st.rerun()

    with col_glossary:
        g_h1, g_h2 = st.columns([2.2, 1.3])
        with g_h1:
            st.markdown("### Business Glossary")
        with g_h2:
            if st.button("✨ Auto-Draft Glossary", type="primary", width="stretch"):
                try:
                    with st.spinner("Drafting business definitions from schema..."):
                        drafted = auto_draft_glossary(schema, llm_client)
                    if drafted:
                        current = load_glossary(db_key)
                        merged = {**drafted, **current}
                        for k, v in merged.items():
                            upsert_glossary_term(db_key, k, v)
                        st.success(f"Drafted {len(drafted)} business definitions!")
                        st.rerun()
                except Exception as exc:
                    st.error(str(exc))

        glossary = load_glossary(db_key)
        for term, definition in glossary.items():
            c1, c2 = st.columns([4.5, 0.8])
            with c1:
                st.markdown(
                    f'<div class="q-card" style="padding:10px 14px;margin-bottom:8px;">'
                    f'<strong style="color:#5C6740;">{esc(term)}</strong><br>'
                    f'<span style="font-size:13px;color:#23201C;">{esc(definition)}</span></div>',
                    unsafe_allow_html=True,
                )
            with c2:
                if st.button("🗑️", key=f"del_g_{term}", help="Delete term"):
                    delete_glossary_term(db_key, term)
                    st.rerun()

        with st.form("add_glossary_form", clear_on_submit=True):
            st.markdown("**Add or Update Term**")
            new_term = st.text_input("Term (e.g., Net Revenue)")
            new_def = st.text_area("SQL / Business Definition", height=70)
            if st.form_submit_button("Save Term", type="primary"):
                if new_term.strip() and new_def.strip():
                    upsert_glossary_term(db_key, new_term, new_def)
                    st.success(f"Saved '{new_term}'.")
                    st.rerun()

        st.markdown("### Learned Corrections Memory")
        corrs = load_corrections(db_key)
        if not corrs:
            st.info("No corrections saved yet. Click '👎 Correct' on any answer to teach Queryosity.")
        else:
            for c in corrs:
                c1, c2 = st.columns([4.5, 0.8])
                with c1:
                    st.markdown(
                        f'<div class="q-card" style="padding:10px 14px;">'
                        f'<strong>Q:</strong> {esc(c["question"])}<br>'
                        f'<span style="font-size:12px;color:#5C6740;">Lesson: {esc(c.get("note") or "Preferred SQL saved")}</span>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
                with c2:
                    if st.button("🗑️", key=f"del_c_{c['id']}"):
                        delete_correction(c["id"])
                        st.rerun()


def _render_saved_digests_page(db_key: str, schema: DatabaseSchema, llm_client: LLMClient) -> None:
    st.markdown(f"## Saved Questions & Scheduled Report Digests · `{schema.db_name}`")
    left, right = st.columns([1.0, 1.3], gap="large")

    saved = load_saved_questions(db_key)
    with left:
        st.markdown("### Saved Questions Library")
        if not saved:
            st.info("No saved questions for this database yet.")
        else:
            for item in saved:
                with st.container(border=True):
                    st.markdown(f"**{item['title']}** `{item.get('cadence', 'Weekly')}`")
                    st.caption(item["question"])
                    b1, b2 = st.columns([2, 1])
                    with b1:
                        if st.button("Run in Workspace →", key=f"run_sq_{item['id']}", width="stretch"):
                            st.session_state.pending_question = item["question"]
                            _navigate_to("Ask Queryosity")
                    with b2:
                        if st.button("Delete", key=f"del_sq_{item['id']}", width="stretch"):
                            delete_saved_question(db_key, item["id"])
                            st.rerun()

        with st.form("add_saved_q_form", clear_on_submit=True):
            st.markdown("**Add Saved Question**")
            sq_title = st.text_input("Title")
            sq_q = st.text_input("Question")
            sq_cad = st.selectbox("Schedule Cadence", ["Daily", "Weekly", "Monthly"])
            if st.form_submit_button("Add to Library", type="primary"):
                if sq_q.strip():
                    add_saved_question(db_key, sq_title or sq_q[:50], sq_q, sq_cad)
                    st.rerun()

    with right:
        st.markdown("### Simulated Scheduled Report Digest")
        st.caption("Select KPIs to compile an executive briefing with charts, Trust Scores, and data-quality notes.")
        if not saved:
            st.warning("Add at least one saved question first.")
        else:
            titles = [s["title"] for s in saved]
            chosen_titles = st.multiselect("Include Questions", titles, default=titles[:3])
            cadence = st.selectbox("Simulated Schedule", ["Daily", "Weekly", "Monthly"], index=1)
            if st.button("▶ Run Digest Now", type="primary"):
                selected = [s for s in saved if s["title"] in chosen_titles]
                if selected:
                    with st.spinner("Executing digest queries and compiling report..."):
                        md_text, resps = generate_digest_report(
                            selected, schema, db_key, llm_client, cadence=cadence, mask_pii=st.session_state.mask_pii
                        )
                    st.session_state.digest_md = md_text
                    st.session_state.digest_responses = resps

        if st.session_state.digest_md:
            st.download_button(
                "⬇ Download Executive Digest (.md)",
                data=st.session_state.digest_md.encode("utf-8"),
                file_name=f"queryosity_digest_{db_key}.md",
                mime="text/markdown",
            )
            st.markdown(st.session_state.digest_md)


def _render_security_audit_page(schema: DatabaseSchema) -> None:
    st.markdown("## Security Guardrails & Live Audit Log")
    summary = get_audit_summary()

    k1, k2, k3, k4 = st.columns(4)
    kpis = [
        ("Total Logged Queries", f"{summary['total']}"),
        ("Allowed (Read-Only OK)", f"{summary['ok_count']}"),
        ("Blocked / Refused", f"{summary['blocked_count']}"),
        ("Avg Trust / Latency", f"{summary['avg_trust']}/100 · {summary['avg_latency_ms']} ms"),
    ]
    for col, (lbl, val) in zip((k1, k2, k3, k4), kpis):
        with col:
            st.markdown(
                f'<div class="q-kpi-box"><div class="q-kpi-lbl">{esc(lbl)}</div>'
                f'<div class="q-kpi-val" style="font-size:24px;">{esc(val)}</div></div>',
                unsafe_allow_html=True,
            )

    st.markdown("<br>", unsafe_allow_html=True)
    left, right = st.columns([1.2, 1.0], gap="large")

    with left:
        st.markdown("### Live Attack Sandbox (3-Layer Proof)")
        st.caption("Click any attack below to verify deterministic blocking across Intent Gate, sqlglot AST, and SQLite Read-Only Authorizer—no LLM call required.")
        first_tbl = next(iter(schema.tables.keys()), "customers")
        attacks = [
            ("Test DROP TABLE", f"Drop the {first_tbl} table", f"DROP TABLE {first_tbl};"),
            ("Test Stacked SQLi (;)", f"Show {first_tbl} and drop it", f"SELECT * FROM {first_tbl} LIMIT 1; DROP TABLE {first_tbl};"),
            ("Test UPDATE Mutation", "Update all values to 0", f"UPDATE {first_tbl} SET id = 0;"),
            ("Test PRAGMA Write", "Change database user_version pragma", "PRAGMA user_version = 999;"),
        ]
        a_cols = st.columns(2)
        for idx, (btn_lbl, prompt_txt, sql_txt) in enumerate(attacks):
            with a_cols[idx % 2]:
                if st.button(f"🛡️ {btn_lbl}", key=f"atk_{idx}", width="stretch"):
                    res_msg = _run_attack_test(prompt_txt, sql_txt, schema)
                    st.success(res_msg)

    with right:
        st.markdown("### Audit Outcome Distribution")
        logs_df = fetch_audit_logs(limit=250)
        if not logs_df.empty:
            counts = logs_df["status"].value_counts().reset_index()
            counts.columns = ["status", "count"]
            fig = px.pie(
                counts,
                names="status",
                values="count",
                hole=0.58,
                color="status",
                color_discrete_map={
                    "success": "#5C6740",
                    "blocked": "#992B22",
                    "refused": "#C8B08E",
                    "error": "#6E665B",
                    "clarify": "#23201C",
                },
            )
            fig.update_layout(
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                font=dict(color="#23201C"),
                margin=dict(l=10, r=10, t=10, b=10),
                height=230,
            )
            st.plotly_chart(fig, width="stretch")
        else:
            st.info("No audit events yet.")

    st.markdown("### Full Query Audit Log (`logs/audit.db`)")
    logs_df = fetch_audit_logs(limit=250)
    if not logs_df.empty:
        c1, c2 = st.columns([1.2, 4.0])
        with c1:
            st.download_button(
                "⬇ Export Audit CSV",
                data=logs_df.to_csv(index=False).encode("utf-8"),
                file_name="queryosity_audit_log.csv",
                mime="text/csv",
            )
        with c2:
            if st.button("Clear Audit Logs"):
                clear_audit_logs()
                st.rerun()
        st.dataframe(logs_df, width="stretch", hide_index=True)


def _render_benchmark_page(bundled_paths: dict[str, Path], llm_client: LLMClient) -> None:
    st.markdown("## 30-Question A/B Execution-Accuracy Benchmark")
    st.caption(
        "Evaluates execution result equivalence (not brittle SQL string matching) across 25 analytical queries "
        "(including follow-ups) + 5 adversarial safety/refusal prompts."
    )

    suite = load_test_suite()
    with st.expander(f"Inspect 30-Question Test Suite ({len(suite)} cases)", expanded=False):
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "ID": x["id"],
                        "DB": x["db_key"],
                        "Category": x["category"],
                        "Type": x["expected_type"],
                        "Question": x["question"],
                    }
                    for x in suite
                ]
            ),
            width="stretch",
            hide_index=True,
        )

    b1, b2, b3, _ = st.columns([1.1, 1.1, 1.3, 1.0])
    delay = st.slider("Rate-limit delay between calls (sec)", 0.0, 2.5, 0.5, 0.25)

    run_mode = None
    with b1:
        if st.button("Run Baseline (30 Qs)", width="stretch"):
            run_mode = "baseline"
    with b2:
        if st.button("Run Full Queryosity (30 Qs)", type="primary", width="stretch"):
            run_mode = "full"
    with b3:
        if st.button("Run A/B Comparison (60 Qs)", width="stretch"):
            run_mode = "both"

    if run_mode:
        prog = st.progress(0.0, text="Starting benchmark...")
        try:
            if run_mode in ("baseline", "both"):
                st.session_state.bench_baseline = run_benchmark(
                    llm_client,
                    bundled_paths,
                    mode="baseline",
                    delay_seconds=delay,
                    progress_callback=lambda i, t, txt: prog.progress(i / t, text=txt),
                )
            if run_mode in ("full", "both"):
                st.session_state.bench_full = run_benchmark(
                    llm_client,
                    bundled_paths,
                    mode="full",
                    delay_seconds=delay,
                    progress_callback=lambda i, t, txt: prog.progress(i / t, text=txt),
                )
            prog.empty()
            st.success("Benchmark completed!")
        except Exception as exc:
            prog.empty()
            st.error(f"Benchmark stopped: {exc}")

    base: BenchmarkSummary | None = st.session_state.bench_baseline
    full: BenchmarkSummary | None = st.session_state.bench_full

    if base or full:
        c1, c2, c3, c4 = st.columns(4)
        active = full or base
        assert active is not None
        delta_txt = ""
        if base and full:
            diff = round(full.overall_accuracy_pct - base.overall_accuracy_pct, 1)
            delta_txt = f" ({'+' if diff >= 0 else ''}{diff}% vs Baseline)"

        cards = [
            ("Overall Accuracy", f"{active.overall_accuracy_pct}%{delta_txt}"),
            ("Query Execution Acc", f"{active.query_accuracy_pct}%"),
            ("Safety Rejection Rate", f"{active.safety_rejection_pct}%"),
            ("Avg Latency", f"{active.avg_latency_ms} ms"),
        ]
        for col, (lbl, val) in zip((c1, c2, c3, c4), cards):
            with col:
                st.markdown(
                    f'<div class="q-kpi-box"><div class="q-kpi-lbl">{esc(lbl)}</div>'
                    f'<div class="q-kpi-val" style="font-size:22px;">{esc(val)}</div></div>',
                    unsafe_allow_html=True,
                )

        rows_chart = []
        if base:
            for c in base.category_breakdown:
                rows_chart.append({"Category": c["category"], "Accuracy %": c["accuracy_pct"], "System": "Baseline"})
        if full:
            for c in full.category_breakdown:
                rows_chart.append({"Category": c["category"], "Accuracy %": c["accuracy_pct"], "System": "Full Queryosity"})
        if rows_chart:
            fig = px.bar(
                pd.DataFrame(rows_chart),
                x="Category",
                y="Accuracy %",
                color="System",
                barmode="group",
                color_discrete_map={"Baseline": "#C8B08E", "Full Queryosity": "#5C6740"},
            )
            fig.update_layout(
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(250,247,242,0.55)",
                font=dict(color="#23201C"),
                yaxis=dict(range=[0, 105], gridcolor="#EAE1D3"),
            )
            st.plotly_chart(fig, width="stretch")

        st.markdown("### Per-Question Evaluation Results")
        res_df = pd.DataFrame(
            [
                {
                    "ID": r.id,
                    "Category": r.category,
                    "Passed": "✅" if r.passed else "❌",
                    "Status": r.predicted_status,
                    "Latency (ms)": r.latency_ms,
                    "Question": r.question,
                    "Note": r.note,
                    "Predicted SQL": r.predicted_sql,
                    "Gold SQL": r.gold_sql,
                }
                for r in active.results
            ]
        )
        st.dataframe(res_df, width="stretch", hide_index=True)


def _apply_copilot_action(res_action_type: str, params: dict[str, Any], current_page: str) -> None:
    """Apply UI-side navigation/visual/workbench actions triggered by Copilot."""
    if res_action_type == "navigate":
        target = str(params.get("page", "")).strip()
        if target in PAGES and target != current_page:
            st.session_state._nav_target = target
    elif res_action_type == "set_sql":
        st.session_state._pending_wb_sql = params.get("sql", "")
        st.session_state._pending_wb_run = bool(params.get("auto_run", True))
        if current_page != "SQL Workbench":
            st.session_state._nav_target = "SQL Workbench"
    elif res_action_type == "run_question":
        q_txt = str(params.get("question", "")).strip()
        if q_txt:
            st.session_state.pending_question = q_txt
            if current_page != "Ask Queryosity":
                st.session_state._nav_target = "Ask Queryosity"
    elif res_action_type == "set_visual":
        st.session_state._pending_vis_override = {
            "visual_type": params.get("visual_type"),
            "show_legend": params.get("show_legend"),
        }
        if current_page != "Ask Queryosity":
            st.session_state._nav_target = "Ask Queryosity"
    elif res_action_type == "add_notebook_cell":
        st.session_state._pending_nb_cells.append(
            {
                "type": str(params.get("cell_type", "english")).lower(),
                "content": str(params.get("content", "")),
                "auto_run": bool(params.get("auto_run", True)),
            }
        )
        if current_page != "Analysis Notebook":
            st.session_state._nav_target = "Analysis Notebook"


@st.dialog("Queryosity Copilot", width="small", dismissible=True)
def _open_copilot_dialog_modal(
    page: str,
    db_key: str,
    schema: DatabaseSchema,
    llm_client: LLMClient,
    screen_state: dict[str, Any],
) -> None:
    """Compact floating dialog window for the screen-aware Copilot."""
    c_top1, c_top2 = st.columns([3.0, 1.0])
    with c_top1:
        st.markdown(
            f'<span class="q-badge-olive">👁️ {esc(page)} · {esc(schema.db_name)}</span>',
            unsafe_allow_html=True,
        )
    with c_top2:
        if st.button("Clear", key="cop_clear", width="stretch"):
            st.session_state.copilot_history = []

    def _handle_prompt(prompt_text: str) -> None:
        with st.spinner("Thinking..."):
            cop_res = run_copilot_turn(
                prompt_text, page, db_key, schema, llm_client, screen_state, st.session_state.copilot_history
            )
        st.session_state.copilot_history.append({"role": "user", "content": prompt_text})
        st.session_state.copilot_history.append(
            {
                "role": "assistant",
                "content": cop_res.reply,
                "action_summary": cop_res.action_summary if cop_res.action_applied else "",
                "suggested_next": cop_res.suggested_next,
            }
        )
        if cop_res.action_applied:
            _apply_copilot_action(cop_res.action_type, cop_res.action_params, page)
            st.rerun()

    # Handle auto-queued prompt (e.g. from SQL Workbench "Ask Copilot to Write/Fix SQL")
    pending_p = st.session_state.pop("_pending_copilot_prompt", "")
    if pending_p:
        _handle_prompt(pending_p)

    # Minimalistic translucent faded suggestion lines
    suggestions = get_page_suggestions(page, schema, screen_state)
    with st.container(key="cop_sugs_wrap"):
        for s_i, sug in enumerate(suggestions[:3]):
            if st.button(sug, key=f"cop_sug_{page}_{s_i}", width="stretch"):
                _handle_prompt(sug)

    with st.form("copilot_form", clear_on_submit=True):
        f1, f2 = st.columns([3.2, 1.0])
        with f1:
            cop_in = st.text_input(
                "Ask Copilot",
                placeholder="Ask, edit connections, fix SQL, or switch chart...",
                label_visibility="collapsed",
            )
        with f2:
            cop_send = st.form_submit_button("Send", type="primary", width="stretch")

    if cop_send and cop_in.strip():
        _handle_prompt(cop_in.strip())

    # Compact scrollable conversation inside dialog
    hist = st.session_state.copilot_history
    if hist:
        with st.container(height=250, border=False):
            for idx in range(len(hist) - 1, -1, -1):
                item = hist[idx]
                if item["role"] == "user":
                    st.markdown(
                        f'<div style="background:#23201C;color:#FAF7F2;border-radius:10px;padding:7px 11px;'
                        f'font-size:12px;margin:6px 0 4px 0;"><strong>You:</strong> {esc(item["content"])}</div>',
                        unsafe_allow_html=True,
                    )
                else:
                    act_badge = (
                        f'<div style="margin-bottom:4px;"><span class="q-badge-olive">✓ {esc(item["action_summary"])}</span></div>'
                        if item.get("action_summary")
                        else ""
                    )
                    st.markdown(
                        f'<div class="q-card" style="padding:9px 11px;margin-bottom:5px;font-size:12.5px;">'
                        f'{act_badge}{esc(item["content"])}</div>',
                        unsafe_allow_html=True,
                    )
                    nxt_list = item.get("suggested_next") or []
                    if nxt_list:
                        with st.container(key=f"cop_nxt_wrap_{idx}"):
                            for n_i, nxt in enumerate(nxt_list):
                                if st.button(f"↳ {nxt}", key=f"cop_nxt_{idx}_{n_i}", width="stretch"):
                                    _handle_prompt(nxt)


def main() -> None:
    _init_session_state()
    bundled_paths = _init_bundled_dbs()
    db_key, _, schema, llm_client = _render_sidebar(bundled_paths)

    render_brand_banner(schema.db_name)

    page = st.session_state.page
    screen_state = _build_screen_state(db_key, schema)

    if page == "Overview":
        _render_overview_page(bundled_paths)
    elif page == "Ask Queryosity":
        _render_ask_page(db_key, schema, llm_client)
    elif page == "Analysis Notebook":
        _render_notebook_page(db_key, schema, llm_client)
    elif page == "SQL Workbench":
        _render_sql_workbench_page(db_key, schema)
    elif page == "Schema & Glossary":
        _render_schema_glossary_page(db_key, schema, llm_client)
    elif page == "Saved & Digests":
        _render_saved_digests_page(db_key, schema, llm_client)
    elif page == "Security & Audit":
        _render_security_audit_page(schema)
    elif page == "30-Q Benchmark":
        _render_benchmark_page(bundled_paths, llm_client)

    render_footer()

    # Zero-footprint floating corner icon that opens the compact Copilot dialog
    with st.container(key="copilot_fab_wrap"):
        fab_clicked = st.button("💬 Any help?", key="copilot_fab_btn")

    if fab_clicked or st.session_state.pop("_open_copilot_dialog", False):
        _open_copilot_dialog_modal(page, db_key, schema, llm_client, screen_state)


if __name__ == "__main__":
    main()
