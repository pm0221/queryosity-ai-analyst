"""Deterministic Plotly chart builder with selectable valid visuals & Champagne-Olive styling."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

# Editorial Champagne / Sandstone / Olive / Charcoal palette
EDITORIAL_PALETTE = [
    "#5C6740",  # Olive
    "#C8B08E",  # Sandstone
    "#23201C",  # Charcoal
    "#8A9A5B",  # Sage
    "#A68A64",  # Warm Taupe
    "#6E665B",  # Earth Neutral
    "#D9C7AE",  # Champagne
    "#4A5432",  # Deep Olive
]


@dataclass
class ChartBundle:
    chart_type: str  # "kpi" | "line" | "bar" | "pie" | "scatter" | "table"
    figure: go.Figure | None = None
    kpi_label: str = ""
    kpi_value: str = ""


def _is_time_like(col_name: str, series: pd.Series) -> bool:
    c_lower = col_name.lower()
    if any(k in c_lower for k in ("date", "month", "year", "quarter", "week", "day", "period")):
        return True
    if pd.api.types.is_datetime64_any_dtype(series):
        return True
    return False


def _style_figure(fig: go.Figure, title: str = "", show_legend: bool = True) -> go.Figure:
    fig.update_layout(
        title=dict(text=title, font=dict(size=14, color="#23201C")) if title else None,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(250,247,242,0.55)",
        font=dict(color="#23201C", size=12),
        margin=dict(l=16, r=16, t=44 if title else 20, b=20),
        xaxis=dict(gridcolor="#EAE1D3", zerolinecolor="#DDD2C0", tickfont=dict(color="#4A443C")),
        yaxis=dict(gridcolor="#EAE1D3", zerolinecolor="#DDD2C0", tickfont=dict(color="#4A443C")),
        showlegend=show_legend,
        legend=dict(
            bgcolor="rgba(250,247,242,0.85)",
            bordercolor="#DDD2C0",
            borderwidth=1,
            font=dict(color="#23201C", size=11),
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="right",
            x=1,
        ),
        hoverlabel=dict(bgcolor="#23201C", bordercolor="#C8B08E", font=dict(color="#FAF7F2")),
    )
    return fig


def _split_columns(df: pd.DataFrame) -> tuple[list[str], list[str], str | None]:
    num_cols = [str(c) for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
    metric_cols = [
        c for c in num_cols if not c.lower().endswith("id") and c.lower() != "id"
    ] or num_cols
    cat_cols = [str(c) for c in df.columns if str(c) not in num_cols]
    time_col = next((str(c) for c in df.columns if _is_time_like(str(c), df[c])), None)
    return metric_cols, cat_cols, time_col


def get_valid_chart_types(
    df: pd.DataFrame,
    chart_hint: dict[str, Any] | None = None,
) -> list[str]:
    """Return all valid visualization options for the DataFrame shape, best default first."""
    if df is None or df.empty:
        return ["Table"]

    metric_cols, cat_cols, time_col = _split_columns(df)
    if not metric_cols:
        return ["Table"]

    # Single KPI row
    if len(df) == 1 and len(df.columns) <= 2:
        return ["KPI Card", "Table"]

    if len(df) < 2:
        return ["Table"]

    hint_type = str((chart_hint or {}).get("type", "")).lower()
    y_col = metric_cols[0]

    # Time series
    if time_col and time_col != y_col:
        return ["Line / Area", "Bar Chart", "Table"]

    # Category + numeric
    if cat_cols:
        x_col = cat_cols[0]
        non_neg = bool((pd.to_numeric(df[y_col], errors="coerce").dropna() >= 0).all())
        avg_len = df[x_col].fillna("").astype(str).str.len().mean()
        options: list[str] = []

        if hint_type == "pie" and 2 <= len(df) <= 10 and non_neg:
            options = ["Donut / Pie", "Bar Chart", "Horizontal Bar", "Table"]
        elif len(df) > 6 or avg_len > 11:
            options = ["Horizontal Bar", "Bar Chart"]
            if 2 <= len(df) <= 10 and non_neg:
                options.append("Donut / Pie")
            options.append("Table")
        else:
            options = ["Bar Chart", "Horizontal Bar"]
            if 2 <= len(df) <= 10 and non_neg:
                options.append("Donut / Pie")
            options.append("Table")
        return options

    # Multiple numeric columns -> Scatter
    if len(metric_cols) >= 2:
        return ["Scatter Plot", "Bar Chart", "Table"]

    return ["Table"]


def build_chart_by_type(
    df: pd.DataFrame,
    visual_type: str,
    show_legend: bool = True,
    chart_hint: dict[str, Any] | None = None,
) -> ChartBundle:
    """Build a specific valid visual representation with optional legend display."""
    if df is None or df.empty or visual_type == "Table":
        return ChartBundle(chart_type="table")

    hint = chart_hint or {}
    hint_title = str(hint.get("title", "")).strip()
    metric_cols, cat_cols, time_col = _split_columns(df)

    if not metric_cols:
        return ChartBundle(chart_type="table")

    y_col = str(hint.get("y")) if hint.get("y") in metric_cols else metric_cols[0]

    if visual_type == "KPI Card":
        val = df[y_col].iloc[0]
        if pd.notna(val):
            f_val = float(val)
            is_money = any(
                k in y_col.lower()
                for k in ("revenue", "sales", "amount", "total", "price", "profit", "aov")
            )
            prefix = "$" if is_money else ""
            formatted = (
                f"{prefix}{int(f_val):,}"
                if f_val.is_integer()
                else f"{prefix}{f_val:,.2f}"
            )
            label = y_col.replace("_", " ").title()
            if cat_cols:
                label = f"{df[cat_cols[0]].iloc[0]} · {label}"
            return ChartBundle(chart_type="kpi", kpi_label=label, kpi_value=formatted)
        return ChartBundle(chart_type="table")

    if visual_type == "Line / Area" and time_col and time_col != y_col:
        plot_df = df.sort_values(by=time_col)
        fig = go.Figure()
        fig.add_trace(
            go.Scatter(
                x=plot_df[time_col].astype(str),
                y=plot_df[y_col],
                mode="lines+markers",
                line=dict(color="#8A7658", width=2.8),
                marker=dict(size=6, color="#5C6740"),
                fill="tozeroy",
                fillcolor="rgba(200, 176, 142, 0.28)",
                name=y_col.replace("_", " ").title(),
            )
        )
        return ChartBundle(
            chart_type="line",
            figure=_style_figure(
                fig,
                hint_title or f"{y_col} over {time_col}".replace("_", " ").title(),
                show_legend=show_legend,
            ),
        )

    if visual_type in ("Bar Chart", "Horizontal Bar", "Donut / Pie"):
        x_col = (
            str(hint.get("x"))
            if hint.get("x") in cat_cols
            else (cat_cols[0] if cat_cols else (time_col or str(df.columns[0])))
        )
        plot_df = df.copy()
        plot_df[x_col] = plot_df[x_col].fillna("NULL / Unknown").astype(str)
        if len(plot_df) > 20:
            plot_df = plot_df.sort_values(by=y_col, ascending=False).head(15)

        if visual_type == "Donut / Pie":
            fig = px.pie(
                plot_df,
                names=x_col,
                values=y_col,
                hole=0.52,
                color_discrete_sequence=EDITORIAL_PALETTE,
            )
            fig.update_traces(textposition="inside", textinfo="percent+label")
            return ChartBundle(
                chart_type="pie",
                figure=_style_figure(
                    fig,
                    hint_title or f"{y_col} Share by {x_col}".replace("_", " ").title(),
                    show_legend=show_legend,
                ),
            )

        color_arg = x_col if (show_legend and len(plot_df) <= 12) else None
        if visual_type == "Horizontal Bar":
            plot_df = plot_df.sort_values(by=y_col, ascending=True)
            fig = px.bar(
                plot_df,
                x=y_col,
                y=x_col,
                orientation="h",
                color=color_arg,
                color_discrete_sequence=EDITORIAL_PALETTE,
            )
        else:
            if not time_col:
                plot_df = plot_df.sort_values(by=y_col, ascending=False)
            fig = px.bar(
                plot_df,
                x=x_col,
                y=y_col,
                color=color_arg,
                color_discrete_sequence=EDITORIAL_PALETTE,
            )
        fig.update_traces(marker_line_width=0)
        return ChartBundle(
            chart_type="bar",
            figure=_style_figure(
                fig,
                hint_title or f"{y_col} by {x_col}".replace("_", " ").title(),
                show_legend=show_legend and (color_arg is not None),
            ),
        )

    if visual_type == "Scatter Plot" and len(metric_cols) >= 2:
        x_num, y_num = metric_cols[0], metric_cols[1]
        fig = px.scatter(
            df,
            x=x_num,
            y=y_num,
            color_discrete_sequence=["#5C6740"],
        )
        return ChartBundle(
            chart_type="scatter",
            figure=_style_figure(
                fig,
                hint_title or f"{y_num} vs {x_num}".replace("_", " ").title(),
                show_legend=show_legend,
            ),
        )

    return ChartBundle(chart_type="table")


def build_auto_chart(
    df: pd.DataFrame,
    chart_hint: dict[str, Any] | None = None,
    show_legend: bool = True,
) -> ChartBundle:
    """Select and build the default best visual for a DataFrame."""
    valid_options = get_valid_chart_types(df, chart_hint=chart_hint)
    return build_chart_by_type(
        df,
        visual_type=valid_options[0],
        show_legend=show_legend,
        chart_hint=chart_hint,
    )
