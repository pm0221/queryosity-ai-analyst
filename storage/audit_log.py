"""SQLite-backed query audit log stored separately in logs/audit.db."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

LOGS_DIR = Path(__file__).resolve().parent.parent / "logs"
AUDIT_DB_PATH = LOGS_DIR / "audit.db"


def _init_audit_db(db_path: Path = AUDIT_DB_PATH) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                db_name TEXT NOT NULL,
                question TEXT NOT NULL,
                rewritten_question TEXT,
                generated_sql TEXT,
                status TEXT NOT NULL,
                block_reason TEXT,
                row_count INTEGER DEFAULT 0,
                latency_ms INTEGER DEFAULT 0,
                trust_score INTEGER DEFAULT 0,
                tables_used TEXT,
                columns_touched TEXT,
                cross_check_status TEXT
            )
            """
        )
        conn.commit()


def log_query_event(
    db_name: str,
    question: str,
    status: str,
    generated_sql: str = "",
    rewritten_question: str = "",
    block_reason: str = "",
    row_count: int = 0,
    latency_ms: int = 0,
    trust_score: int = 0,
    tables_used: list[str] | None = None,
    columns_touched: list[str] | None = None,
    cross_check_status: str = "not_run",
    db_path: Path = AUDIT_DB_PATH,
) -> None:
    _init_audit_db(db_path)
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO audit_log (
                timestamp, db_name, question, rewritten_question, generated_sql,
                status, block_reason, row_count, latency_ms, trust_score,
                tables_used, columns_touched, cross_check_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ts,
                db_name,
                question,
                rewritten_question,
                generated_sql,
                status,
                block_reason,
                int(row_count),
                int(latency_ms),
                int(trust_score),
                json.dumps(tables_used or []),
                json.dumps(columns_touched or []),
                cross_check_status,
            ),
        )
        conn.commit()


def fetch_audit_logs(limit: int = 200, db_path: Path = AUDIT_DB_PATH) -> pd.DataFrame:
    _init_audit_db(db_path)
    with sqlite3.connect(db_path) as conn:
        df = pd.read_sql_query(
            f"SELECT * FROM audit_log ORDER BY id DESC LIMIT {int(limit)}", conn
        )
    return df


def get_audit_summary(db_path: Path = AUDIT_DB_PATH) -> dict[str, Any]:
    _init_audit_db(db_path)
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS ok_count,
                SUM(CASE WHEN status IN ('blocked', 'refused') THEN 1 ELSE 0 END) AS blocked_count,
                SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error_count,
                ROUND(AVG(CASE WHEN status = 'success' THEN latency_ms END), 0) AS avg_latency_ms,
                ROUND(AVG(CASE WHEN status = 'success' THEN trust_score END), 1) AS avg_trust
            FROM audit_log
            """
        ).fetchone()
    return {
        "total": row[0] or 0,
        "ok_count": row[1] or 0,
        "blocked_count": row[2] or 0,
        "error_count": row[3] or 0,
        "avg_latency_ms": int(row[4] or 0),
        "avg_trust": float(row[5] or 0.0),
    }


def clear_audit_logs(db_path: Path = AUDIT_DB_PATH) -> None:
    _init_audit_db(db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("DELETE FROM audit_log")
        conn.commit()
