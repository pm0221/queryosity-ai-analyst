"""Math-grounded insight discovery calculated strictly in Python before display."""

from __future__ import annotations

import pandas as pd


def _fmt_num(val: float, col_name: str = "") -> str:
    lower_c = col_name.lower()
    is_money = any(
        k in lower_c
        for k in ("revenue", "sales", "amount", "total", "price", "spend", "profit", "cost", "aov")
    )
    prefix = "$" if is_money else ""
    if abs(val) >= 1_000_000:
        return f"{prefix}{val / 1_000_000:,.2f}M"
    if abs(val) >= 1_000 and float(val).is_integer():
        return f"{prefix}{int(val):,}"
    if float(val).is_integer():
        return f"{prefix}{int(val):,}"
    return f"{prefix}{val:,.2f}"


def _is_time_column(col_name: str, series: pd.Series) -> bool:
    c_lower = col_name.lower()
    if any(k in c_lower for k in ("date", "month", "year", "quarter", "week", "day", "period")):
        return True
    if pd.api.types.is_datetime64_any_dtype(series):
        return True
    return False


def compute_math_insight(df: pd.DataFrame, sql_explanation: str = "") -> str:
    """Compute exact summary statistics from the DataFrame so numbers are never hallucinated."""
    if df is None or df.empty:
        return "No matching rows were returned for this query."

    num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
    # Ignore obvious ID columns when picking primary metric
    metric_cols = [
        c for c in num_cols if not str(c).lower().endswith("id") and str(c).lower() != "id"
    ] or num_cols
    cat_cols = [c for c in df.columns if c not in num_cols]

    parts: list[str] = []

    if len(df) == 1 and metric_cols:
        col = str(metric_cols[0])
        val = float(df[col].iloc[0]) if pd.notna(df[col].iloc[0]) else 0.0
        parts.append(f"Result is **{_fmt_num(val, col)}** ({col.replace('_', ' ')}).")
    elif metric_cols:
        m_col = str(metric_cols[0])
        clean_num = pd.to_numeric(df[m_col], errors="coerce").dropna()

        if not clean_num.empty:
            total_val = float(clean_num.sum())

            # Check if time-series
            time_col = next((str(c) for c in df.columns if _is_time_column(str(c), df[c])), None)
            if time_col and len(df) >= 2:
                ordered = df.sort_values(by=time_col)
                vals = pd.to_numeric(ordered[m_col], errors="coerce").dropna()
                if len(vals) >= 2:
                    first_v = float(vals.iloc[0])
                    last_v = float(vals.iloc[-1])
                    first_lbl = str(ordered[time_col].iloc[0])
                    last_lbl = str(ordered[time_col].iloc[-1])
                    peak_idx = vals.idxmax()
                    peak_lbl = str(ordered.loc[peak_idx, time_col])
                    peak_v = float(ordered.loc[peak_idx, m_col])

                    trend_txt = ""
                    if first_v != 0:
                        pct_chg = ((last_v - first_v) / abs(first_v)) * 100.0
                        direction = "up" if pct_chg >= 0 else "down"
                        trend_txt = f" ({direction} {abs(pct_chg):.1f}% from {first_lbl} to {last_lbl})"

                    parts.append(
                        f"Across {len(df)} periods, **{m_col.replace('_', ' ')}** totals **{_fmt_num(total_val, m_col)}**{trend_txt}, "
                        f"peaking in **{peak_lbl}** at **{_fmt_num(peak_v, m_col)}**."
                    )
            elif cat_cols and len(df) >= 2:
                c_col = str(cat_cols[0])
                ranked = df[[c_col, m_col]].dropna().sort_values(by=m_col, ascending=False)
                if len(ranked) >= 2 and total_val > 0:
                    top_name = str(ranked[c_col].iloc[0])
                    top_val = float(ranked[m_col].iloc[0])
                    sec_val = float(ranked[m_col].iloc[1])
                    top_share = (top_val / total_val) * 100.0
                    top2_share = ((top_val + sec_val) / total_val) * 100.0
                    ratio_txt = f" ({top_val / sec_val:.1f}x the runner-up)" if sec_val > 0 else ""
                    parts.append(
                        f"**{top_name}** leads with **{_fmt_num(top_val, m_col)}** "
                        f"(**{top_share:.1f}%** of the returned total{ratio_txt}). "
                        f"The top 2 account for **{top2_share:.1f}%** across {len(df)} rows."
                    )
                else:
                    parts.append(
                        f"Returned {len(df)} rows with average {m_col.replace('_', ' ')} of **{_fmt_num(float(clean_num.mean()), m_col)}**."
                    )
            else:
                parts.append(
                    f"Returned {len(df)} rows; **{m_col.replace('_', ' ')}** ranges from "
                    f"**{_fmt_num(float(clean_num.min()), m_col)}** to **{_fmt_num(float(clean_num.max()), m_col)}**."
                )

    if sql_explanation:
        parts.append(sql_explanation.strip())

    return " ".join(parts) if parts else f"Returned {len(df)} rows."
