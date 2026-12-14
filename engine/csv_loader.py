"""Convert uploaded CSV file(s) (including Kaggle datasets) into a clean SQLite database."""

from __future__ import annotations

import io
import re
import sqlite3
from pathlib import Path

import pandas as pd


def _clean_identifier(name: str, fallback_prefix: str = "col") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", str(name).strip()).strip("_").lower()
    if not cleaned:
        cleaned = fallback_prefix
    if cleaned[0].isdigit():
        cleaned = f"{fallback_prefix}_{cleaned}"
    return cleaned


def _dedupe_columns(cols: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out: list[str] = []
    for idx, raw in enumerate(cols):
        base = _clean_identifier(raw, fallback_prefix=f"col_{idx + 1}")
        if base in seen:
            seen[base] += 1
            out.append(f"{base}_{seen[base]}")
        else:
            seen[base] = 0
            out.append(base)
    return out


def _read_csv_bytes(raw_bytes: bytes) -> pd.DataFrame:
    for enc in ("utf-8", "utf-8-sig", "cp1252", "latin1"):
        try:
            return pd.read_csv(io.BytesIO(raw_bytes), encoding=enc)
        except UnicodeDecodeError:
            continue
    return pd.read_csv(io.BytesIO(raw_bytes), encoding="latin1", errors="replace")


def _normalize_date_columns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in out.columns:
        if any(tok in col for tok in ("date", "time", "created", "updated")):
            if pd.api.types.is_object_dtype(out[col]) or pd.api.types.is_string_dtype(out[col]):
                sample = out[col].dropna().astype(str).head(25)
                if sample.empty:
                    continue
                parsed = pd.to_datetime(sample, errors="coerce", format="mixed")
                if parsed.notna().mean() >= 0.8:
                    full_parsed = pd.to_datetime(out[col], errors="coerce", format="mixed")
                    out[col] = full_parsed.dt.strftime("%Y-%m-%d").where(full_parsed.notna(), None)
    return out


def csvs_to_sqlite(
    csv_files: list[tuple[str, bytes]],
    dest_db_path: Path,
) -> dict[str, int]:
    """Load one or more (filename, bytes) CSVs into a SQLite .db file.

    Returns mapping of table_name -> row_count.
    """
    if not csv_files:
        raise ValueError("No CSV files provided.")

    dest_db_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_db_path.exists():
        dest_db_path.unlink()

    table_counts: dict[str, int] = {}
    used_tables: set[str] = set()

    with sqlite3.connect(dest_db_path) as conn:
        for filename, raw_bytes in csv_files:
            df = _read_csv_bytes(raw_bytes)
            df.columns = _dedupe_columns([str(c) for c in df.columns])
            df = _normalize_date_columns(df)

            tbl = _clean_identifier(Path(filename).stem, fallback_prefix="table")
            if tbl in used_tables:
                suffix = 2
                while f"{tbl}_{suffix}" in used_tables:
                    suffix += 1
                tbl = f"{tbl}_{suffix}"
            used_tables.add(tbl)

            df.to_sql(tbl, conn, if_exists="replace", index=False)
            table_counts[tbl] = len(df)
        conn.commit()

    return table_counts
