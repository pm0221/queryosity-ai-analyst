"""Dynamic SQLite schema introspection and compact prompt formatting."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class TableSchema:
    name: str
    row_count: int
    columns: list[dict[str, Any]]
    foreign_keys: list[dict[str, str]]
    sample_rows: list[dict[str, Any]]
    enum_hints: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class DatabaseSchema:
    db_name: str
    db_path: str
    tables: dict[str, TableSchema]

    @property
    def valid_tables(self) -> set[str]:
        return {t.lower() for t in self.tables}

    @property
    def valid_columns_by_table(self) -> dict[str, set[str]]:
        return {
            t_name.lower(): {c["name"].lower() for c in t.columns}
            for t_name, t in self.tables.items()
        }

    @property
    def all_valid_columns(self) -> set[str]:
        cols: set[str] = set()
        for t in self.tables.values():
            for c in t.columns:
                cols.add(c["name"].lower())
        return cols

    def to_prompt_text(self, max_sample_rows: int = 2) -> str:
        """Render a high-signal, token-efficient schema card for the LLM."""
        lines: list[str] = [f"SQLite Database: {self.db_name}", ""]
        for t_name, t in self.tables.items():
            lines.append(f"TABLE {t_name} ({t.row_count} rows)")
            for c in t.columns:
                pk_tag = " [PK]" if c["pk"] else ""
                nn_tag = " NOT NULL" if c["notnull"] else ""
                hint = ""
                if c["name"] in t.enum_hints:
                    vals = ", ".join(repr(v) for v in t.enum_hints[c["name"]][:10])
                    hint = f"  -- values: [{vals}]"
                lines.append(f"  - {c['name']} ({c['type']}{pk_tag}{nn_tag}){hint}")

            if t.foreign_keys:
                fk_strs = [
                    f"{fk['from']} -> {fk['table']}.{fk['to']}"
                    for fk in t.foreign_keys
                ]
                lines.append("  Foreign Keys: " + "; ".join(fk_strs))

            if t.sample_rows and max_sample_rows > 0:
                samples = t.sample_rows[:max_sample_rows]
                lines.append("  Sample Rows: " + json.dumps(samples, default=str))
            lines.append("")
        return "\n".join(lines)


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def introspect_database(db_path: str | Path, db_name: str | None = None) -> DatabaseSchema:
    """Safely inspect a SQLite database in read-only mode."""
    path = Path(db_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"Database not found: {path}")

    uri = f"file:{path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA query_only = ON;")
        table_rows = conn.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        ).fetchall()

        tables: dict[str, TableSchema] = {}
        for tr in table_rows:
            t_name = tr["name"]
            qt = _quote_ident(t_name)

            row_count = int(conn.execute(f"SELECT COUNT(*) FROM {qt}").fetchone()[0])

            col_rows = conn.execute(f"PRAGMA table_info({qt})").fetchall()
            columns = [
                {
                    "name": cr["name"],
                    "type": cr["type"] or "TEXT",
                    "notnull": bool(cr["notnull"]),
                    "pk": bool(cr["pk"]),
                }
                for cr in col_rows
            ]

            fk_rows = conn.execute(f"PRAGMA foreign_key_list({qt})").fetchall()
            fks = [
                {"from": fk["from"], "table": fk["table"], "to": fk["to"]}
                for fk in fk_rows
            ]

            sample_cur = conn.execute(f"SELECT * FROM {qt} LIMIT 3").fetchall()
            sample_rows = [dict(r) for r in sample_cur]

            # Collect distinct hints for low-cardinality text/status columns
            enum_hints: dict[str, list[str]] = {}
            for col in columns:
                c_name = col["name"]
                c_type = col["type"].upper()
                if any(k in c_type for k in ("TEXT", "CHAR", "VARCHAR", "CLOB")) or c_type == "":
                    qc = _quote_ident(c_name)
                    # Skip likely PII/free-text columns by name
                    lower_c = c_name.lower()
                    if any(skip in lower_c for skip in ("email", "phone", "address", "name", "date")):
                        continue
                    try:
                        distinct_rows = conn.execute(
                            f"SELECT DISTINCT {qc} FROM {qt} "
                            f"WHERE {qc} IS NOT NULL LIMIT 16"
                        ).fetchall()
                        vals = [str(r[0]) for r in distinct_rows]
                        if 1 < len(vals) <= 12:
                            enum_hints[c_name] = vals
                    except sqlite3.Error:
                        pass

            tables[t_name] = TableSchema(
                name=t_name,
                row_count=row_count,
                columns=columns,
                foreign_keys=fks,
                sample_rows=sample_rows,
                enum_hints=enum_hints,
            )

        return DatabaseSchema(
            db_name=db_name or path.stem,
            db_path=str(path),
            tables=tables,
        )
    finally:
        conn.close()


def auto_draft_glossary(schema: DatabaseSchema, llm_client: Any) -> dict[str, str]:
    """Use the active LLM to propose initial business glossary rules for a DB."""
    prompt = (
        "You are a senior analytics engineer. Based on this SQLite schema, propose 5 to 7 "
        "concise business metric / term definitions that remove ambiguity for business users "
        "(e.g., Revenue, Net Revenue, Active Customer, Average Order Value, Top Product).\n\n"
        f"{schema.to_prompt_text(max_sample_rows=2)}\n"
        "Return ONLY valid JSON mapping term name -> concise SQL/business definition string."
    )
    data = llm_client.generate_json(
        system_prompt="Return a flat JSON object mapping business term names to clear definitions.",
        user_prompt=prompt,
        temperature=0.1,
    )
    cleaned: dict[str, str] = {}
    if isinstance(data, dict):
        for k, v in data.items():
            if isinstance(k, str) and isinstance(v, (str, int, float)):
                cleaned[k.strip()] = str(v).strip()
    return cleaned
