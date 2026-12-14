"""Simulated scheduled report digest builder (Markdown + HTML executive briefing)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pandas as pd

from engine.llm_client import LLMClient
from engine.query_pipeline import AnalystResponse, run_analyst_query
from engine.schema_engine import DatabaseSchema


def _df_to_markdown(df: pd.DataFrame) -> str:
    cols = [str(c) for c in df.columns]
    header = "| " + " | ".join(cols) + " |"
    sep = "| " + " | ".join(["---"] * len(cols)) + " |"
    rows = [
        "| " + " | ".join(str(v) for v in row) + " |"
        for row in df.itertuples(index=False, name=None)
    ]
    return "\n".join([header, sep, *rows])


def generate_digest_report(
    selected_questions: list[dict[str, Any]],
    schema: DatabaseSchema,
    db_key: str,
    llm_client: LLMClient,
    cadence: str = "Weekly",
    mask_pii: bool = True,
) -> tuple[str, list[AnalystResponse]]:
    """Run selected saved questions and assemble an executive briefing."""
    responses: list[AnalystResponse] = []
    for item in selected_questions:
        resp = run_analyst_query(
            question=item["question"],
            schema=schema,
            db_key=db_key,
            llm_client=llm_client,
            mode="full",
            cross_check=False,
            mask_pii=mask_pii,
            log_audit=True,
        )
        responses.append(resp)

    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# Queryosity {cadence} Executive Digest",
        f"**Database:** `{schema.db_name}` · **Generated:** {now_str} · **Mode:** Read-Only Verified",
        "",
        "---",
        "",
    ]

    for item, resp in zip(selected_questions, responses):
        title = item.get("title") or item["question"]
        lines.append(f"## {title}")
        lines.append(f"**Question:** {item['question']}")
        if resp.status == "success":
            t_score = resp.trust_report.total_score if resp.trust_report else 0
            lines.append(f"**Trust Score:** `{t_score}/100` · **Rows:** `{resp.row_count}` · **Latency:** `{resp.latency_ms} ms`")
            lines.append("")
            lines.append(f"**Insight:** {resp.insight}")
            if resp.data_quality and resp.data_quality.warnings:
                lines.append("")
                lines.append("> **Data Quality Heads-Up:** " + " ".join(resp.data_quality.warnings))
            if not resp.df.empty:
                lines.append("")
                lines.append(_df_to_markdown(resp.df.head(10)))
            lines.append("")
            lines.append(f"```sql\n{resp.sql}\n```")
        else:
            lines.append(f"**Status:** `{resp.status}` — {resp.refusal_reason}")
        lines.append("")
        lines.append("---")
        lines.append("")

    return "\n".join(lines), responses
