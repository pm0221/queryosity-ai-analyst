"""Layer 3 SQL Execution Sandbox: Read-only URI, authorizer, timeout, and PII masking."""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

PII_COLUMN_KEYWORDS = ("email", "phone", "mobile", "fax", "address", "ssn", "password")

# Allowed SQLite authorizer action codes (read-only queries only)
ALLOWED_SQLITE_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    33,  # SQLITE_RECURSIVE for recursive CTEs
}


@dataclass
class ExecutionResult:
    ok: bool
    df: pd.DataFrame
    row_count: int = 0
    latency_ms: int = 0
    error: str = ""
    was_truncated: bool = False
    pii_masked_columns: list[str] | None = None


def _mask_value(col_name: str, val: object) -> object:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return val
    s = str(val)
    lower_c = col_name.lower()
    if "email" in lower_c and "@" in s:
        local, domain = s.split("@", 1)
        prefix = local[:2] if len(local) >= 2 else local[:1]
        return f"{prefix}***@{domain}"
    if any(k in lower_c for k in ("phone", "mobile", "fax")):
        digits = re.sub(r"\D", "", s)
        tail = digits[-4:] if len(digits) >= 4 else "****"
        return f"***-***-{tail}"
    if len(s) <= 4:
        return "****"
    return s[:3] + "***" + s[-2:]


def apply_pii_masking(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Mask columns whose names indicate PII (Email, Phone, Address, etc.)."""
    masked_cols: list[str] = []
    out = df.copy()
    for col in out.columns:
        c_lower = str(col).lower()
        if any(k in c_lower for k in PII_COLUMN_KEYWORDS):
            out[col] = out[col].apply(lambda v, c=str(col): _mask_value(c, v))
            masked_cols.append(str(col))
    return out, masked_cols


def execute_readonly_sql(
    db_path: str | Path,
    safe_sql: str,
    max_rows: int = 500,
    timeout_seconds: float = 5.0,
    mask_pii: bool = False,
) -> ExecutionResult:
    """Execute a pre-validated SQL query inside a strict read-only SQLite sandbox."""
    path = Path(db_path).resolve()
    if not path.exists():
        return ExecutionResult(
            ok=False, df=pd.DataFrame(), error=f"Database not found: {path}"
        )

    uri = f"file:{path.as_posix()}?mode=ro"
    t0 = time.perf_counter()

    conn = sqlite3.connect(uri, uri=True, timeout=timeout_seconds)
    try:
        conn.execute("PRAGMA query_only = ON;")

        def _authorizer(action, arg1, arg2, db_name, trigger):
            if action in ALLOWED_SQLITE_ACTIONS:
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY

        def _progress_handler():
            if (time.perf_counter() - t0) > timeout_seconds:
                return 1  # Abort execution
            return 0

        conn.set_authorizer(_authorizer)
        conn.set_progress_handler(_progress_handler, 10_000)

        cur = conn.execute(safe_sql)
        col_names = [desc[0] for desc in (cur.description or [])]
        rows = cur.fetchmany(max_rows + 1)

        was_truncated = len(rows) > max_rows
        if was_truncated:
            rows = rows[:max_rows]

        df = pd.DataFrame(rows, columns=col_names)
        masked_cols: list[str] = []
        if mask_pii and not df.empty:
            df, masked_cols = apply_pii_masking(df)

        latency_ms = int((time.perf_counter() - t0) * 1000)
        return ExecutionResult(
            ok=True,
            df=df,
            row_count=len(df),
            latency_ms=latency_ms,
            was_truncated=was_truncated,
            pii_masked_columns=masked_cols,
        )
    except sqlite3.OperationalError as exc:
        latency_ms = int((time.perf_counter() - t0) * 1000)
        err_msg = str(exc)
        if "interrupted" in err_msg.lower():
            err_msg = f"Query timed out after {timeout_seconds:.1f}s safety limit."
        return ExecutionResult(
            ok=False, df=pd.DataFrame(), latency_ms=latency_ms, error=err_msg
        )
    except sqlite3.DatabaseError as exc:
        latency_ms = int((time.perf_counter() - t0) * 1000)
        return ExecutionResult(
            ok=False, df=pd.DataFrame(), latency_ms=latency_ms, error=str(exc)
        )
    finally:
        conn.close()
