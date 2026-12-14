"""Notebook cell state helpers and Markdown/HTML report exporters."""

from __future__ import annotations

import html
import uuid
from datetime import datetime, timezone
from typing import Any

import pandas as pd


def make_cell(
    cell_type: str = "english",
    content: str = "",
    use_context: bool = True,
    response: Any = None,
) -> dict[str, Any]:
    return {
        "id": uuid.uuid4().hex[:8],
        "type": cell_type,  # "english" | "sql" | "text"
        "content": content,
        "use_context": use_context,
        "response": response,
        "compare": False,
        "is_final": False,
        "editing_text": cell_type == "text" and not bool(content.strip()),
    }


def default_notebook_cells(db_key: str) -> list[dict[str, Any]]:
    if db_key == "chinook":
        return [
            make_cell("text", "### Music Store Exploratory Analysis\nCompare top revenue countries and artist reach step by step."),
            make_cell("english", "Which 5 countries generate the highest total invoice revenue?"),
        ]
    if db_key == "ecommerce":
        return [
            make_cell("text", "### Online Shop Revenue & Quality Notebook\nExplore completed-order net revenue, trends, and regional breakdowns."),
            make_cell("english", "What is net revenue by region for completed orders?"),
        ]
    return [
        make_cell("text", "### Custom Dataset Analysis Notebook\nAdd English questions, SQL cells, or notes below."),
        make_cell("english", "Give me an overview of row counts and key metrics in this dataset."),
    ]


def _df_to_md(df: pd.DataFrame) -> str:
    if df is None or df.empty:
        return "_No rows._"
    cols = [str(c) for c in df.columns]
    header = "| " + " | ".join(cols) + " |"
    sep = "| " + " | ".join(["---"] * len(cols)) + " |"
    rows = [
        "| " + " | ".join(str(v) for v in row) + " |"
        for row in df.head(15).itertuples(index=False, name=None)
    ]
    return "\n".join([header, sep, *rows])


def export_notebook_markdown(
    db_name: str,
    cells: list[dict[str, Any]],
    final_note: str = "",
) -> str:
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# Queryosity Analysis Notebook · `{db_name}`",
        f"_Exported: {now_str} · Read-Only Verified_",
        "",
        "---",
        "",
    ]

    for idx, cell in enumerate(cells, start=1):
        ctype = cell.get("type", "english").upper()
        tag = " ★ FINAL VISUAL" if cell.get("is_final") else ""
        lines.append(f"## Cell [{idx}] · {ctype}{tag}")
        if ctype == "TEXT":
            lines.append(cell.get("content", ""))
            lines.append("")
            continue

        lines.append(f"**Input:** {cell.get('content', '')}")
        resp = cell.get("response")
        if resp is None:
            lines.append("_Not executed yet._")
        elif resp.status != "success":
            lines.append(f"**Status:** `{resp.status}` — {resp.refusal_reason}")
        else:
            t_score = resp.trust_report.total_score if resp.trust_report else 0
            lines.append(f"**Trust Score:** `{t_score}/100` · **Rows:** `{resp.row_count}` · **Latency:** `{resp.latency_ms} ms`")
            lines.append("")
            lines.append(f"**Insight:** {resp.insight}")
            if resp.sql:
                lines.append("")
                lines.append(f"```sql\n{resp.sql}\n```")
            if not resp.df.empty:
                lines.append("")
                lines.append(_df_to_md(resp.df))
        lines.extend(["", "---", ""])

    if final_note.strip():
        lines.extend(["## Final Analyst Takeaway", final_note.strip(), ""])

    lines.append("---")
    lines.append("_© 2026 Prayag Maru · Queryosity_")
    return "\n".join(lines)


def export_notebook_html(
    db_name: str,
    cells: list[dict[str, Any]],
    final_note: str = "",
) -> str:
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    blocks: list[str] = []

    for idx, cell in enumerate(cells, start=1):
        ctype = cell.get("type", "english").upper()
        content = html.escape(str(cell.get("content", "")))
        final_pill = ' <span class="pill-olive">★ Final Visual</span>' if cell.get("is_final") else ""

        if ctype == "TEXT":
            blocks.append(
                f'<div class="card"><h3>Cell [{idx}] · NOTE</h3>'
                f'<div style="white-space:pre-wrap;">{content}</div></div>'
            )
            continue

        resp = cell.get("response")
        body_html = "<p><em>Not executed yet.</em></p>"
        if resp is not None:
            if resp.status != "success":
                body_html = f'<p class="err"><strong>{html.escape(resp.status.upper())}:</strong> {html.escape(resp.refusal_reason)}</p>'
            else:
                t_score = resp.trust_report.total_score if resp.trust_report else 0
                tbl_html = resp.df.head(20).to_html(index=False, border=0, classes="tbl") if not resp.df.empty else ""
                body_html = (
                    f'<p><span class="pill-olive">Trust {t_score}/100</span> '
                    f'<span class="pill">{resp.row_count} rows · {resp.latency_ms} ms</span></p>'
                    f'<p>{html.escape(resp.insight)}</p>'
                    f'<pre>{html.escape(resp.sql)}</pre>'
                    f'{tbl_html}'
                )

        blocks.append(
            f'<div class="card"><h3>Cell [{idx}] · {ctype}{final_pill}</h3>'
            f'<p><strong>Prompt / Code:</strong> {content}</p>{body_html}</div>'
        )

    final_html = (
        f'<div class="card final"><h3>Final Analyst Conclusion</h3>'
        f'<div style="white-space:pre-wrap;">{html.escape(final_note.strip())}</div></div>'
        if final_note.strip()
        else ""
    )

    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Queryosity Notebook · {html.escape(db_name)}</title>
<style>
body{{font-family:Inter,-apple-system,sans-serif;background:#FAF7F2;color:#23201C;max-width:960px;margin:32px auto;padding:0 20px;}}
h1{{color:#23201C;margin-bottom:4px;}}
.sub{{color:#6E665B;font-size:13px;margin-bottom:24px;}}
.card{{background:#FFFFFF;border:1px solid #DDD2C0;border-radius:12px;padding:18px 20px;margin-bottom:16px;}}
.final{{background:#EFE6D8;border-color:#C8B08E;}}
.pill{{background:#EFE6D8;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600;}}
.pill-olive{{background:rgba(92,103,64,0.15);color:#3E4828;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:700;}}
pre{{background:#F5EFE5;border:1px solid #DDD2C0;padding:10px;border-radius:8px;overflow-x:auto;font-size:12px;}}
.tbl{{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:10px;}}
.tbl th{{background:#EFE6D8;text-align:left;padding:6px 8px;border-bottom:1px solid #C8B08E;}}
.tbl td{{padding:6px 8px;border-bottom:1px solid #F1EAE0;}}
.err{{color:#992B22;}}
</style></head><body>
<h1>Queryosity Analysis Notebook · {html.escape(db_name)}</h1>
<div class="sub">Exported {now_str} · Clarity behind every query.</div>
{''.join(blocks)}
{final_html}
<p style="font-size:12px;color:#6E665B;text-align:center;margin-top:28px;">&copy; 2026 Prayag Maru &middot; Queryosity</p>
</body></html>"""
