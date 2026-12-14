"""Data Quality Intelligence Radar for returned query results."""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

NON_NEGATIVE_HINTS = ("revenue", "sales", "amount", "total", "price", "qty", "quantity", "count")
NEGATIVE_ALLOWED_HINTS = ("profit", "margin", "delta", "diff", "change", "growth", "balance")


@dataclass
class DataQualityReport:
    score_points: int  # Out of 20
    status: str        # "clean" | "warnings"
    warnings: list[str] = field(default_factory=list)


def inspect_data_quality(
    df: pd.DataFrame,
    was_truncated: bool = False,
    limit_applied: int | None = None,
) -> DataQualityReport:
    """Scan query output for NULLs, mixed casing, trailing spaces, negatives, and truncation."""
    if df is None or df.empty:
        return DataQualityReport(
            score_points=16,
            status="warnings",
            warnings=["Query returned 0 rows. Check filters or date ranges if results were expected."],
        )

    warnings: list[str] = []

    for col in df.columns:
        col_str = str(col)
        series = df[col]

        # 1. Missing / NULL values
        null_count = int(series.isna().sum())
        if pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series):
            empty_str_count = int(
                series.dropna().astype(str).str.strip().eq("").sum()
            )
            null_count += empty_str_count

        if null_count > 0:
            warnings.append(
                f"Column '{col_str}' contains {null_count} missing/NULL value(s)."
            )

        # 2. Case-inconsistent categories (e.g., "India" vs "india")
        if pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series):
            non_null = [str(v) for v in series.dropna().unique().tolist() if str(v).strip()]
            if 1 < len(non_null) <= 50:
                by_lower: dict[str, list[str]] = {}
                for val in non_null:
                    by_lower.setdefault(val.strip().lower(), []).append(val)
                for lower_key, variants in by_lower.items():
                    if len(variants) > 1:
                        formatted = " / ".join(f'"{v}"' for v in variants[:3])
                        warnings.append(
                            f"'{col_str}' has inconsistent spelling/casing ({formatted}), "
                            "which may split totals across duplicate groups."
                        )
                        break

        # 3. Unexpected negative numeric values
        if pd.api.types.is_numeric_dtype(series):
            c_lower = col_str.lower()
            expects_non_neg = any(h in c_lower for h in NON_NEGATIVE_HINTS)
            allows_neg = any(h in c_lower for h in NEGATIVE_ALLOWED_HINTS)
            if expects_non_neg and not allows_neg:
                neg_count = int((series.dropna() < 0).sum())
                if neg_count > 0:
                    warnings.append(
                        f"'{col_str}' contains {neg_count} negative value(s) where non-negative numbers are expected."
                    )

    if was_truncated:
        lim_text = f"{limit_applied} " if limit_applied else ""
        warnings.append(
            f"Result was truncated at the {lim_text}row safety limit; totals or charts reflect the displayed subset."
        )

    penalty = min(12, len(warnings) * 4)
    score_points = max(8, 20 - penalty)
    status = "clean" if not warnings else "warnings"
    return DataQualityReport(score_points=score_points, status=status, warnings=warnings)
