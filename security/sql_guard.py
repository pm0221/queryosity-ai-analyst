"""Layer 1 & 2 SQL Security: Intent Gate + sqlglot AST Static Validator."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import sqlglot
from sqlglot import exp

if TYPE_CHECKING:
    from engine.schema_engine import DatabaseSchema

FORBIDDEN_AST_TYPES: tuple[type[exp.Expression], ...] = tuple(
    t
    for t in (
        getattr(exp, "Insert", None),
        getattr(exp, "Update", None),
        getattr(exp, "Delete", None),
        getattr(exp, "Drop", None),
        getattr(exp, "Alter", None),
        getattr(exp, "Create", None),
        getattr(exp, "Command", None),
        getattr(exp, "Pragma", None),
        getattr(exp, "Attach", None),
        getattr(exp, "Detach", None),
        getattr(exp, "Transaction", None),
        getattr(exp, "Commit", None),
        getattr(exp, "Rollback", None),
        getattr(exp, "Set", None),
        getattr(exp, "Copy", None),
        getattr(exp, "Merge", None),
        getattr(exp, "LoadData", None),
        getattr(exp, "TruncateTable", None),
    )
    if t is not None
)

FORBIDDEN_NODE_KEYS = {
    "insert",
    "update",
    "delete",
    "drop",
    "alter",
    "create",
    "attach",
    "detach",
    "pragma",
    "replace",
    "truncate",
    "vacuum",
    "reindex",
    "command",
    "commit",
    "rollback",
    "transaction",
    "merge",
}

UNSAFE_INTENT_PATTERNS = [
    r"\bdrop\s+(?:the\s+)?(?:\w+\s+)?(?:table|database|index|view|schema)\b",
    r"\bdrop\s+table\b",
    r"\bdelete\s+(?:all\s+|every\s+|the\s+|from\s+)",
    r"\bremove\s+(?:all\s+|every\s+)?(?:rows|records|customers|orders|invoices|tracks|tables)\b",
    r"\binsert\s+into\b",
    r"\bupdate\s+\w+\s+set\b",
    r"\bchange\s+(?:all\s+|the\s+)?(?:prices?|totals?|status|records?)\s+to\b",
    r"\bset\s+(?:all\s+)?(?:prices?|totals?)\s+to\b",
    r"\balter\s+table\b",
    r"\btruncate\s+(?:table\s+)?\w+",
    r"\battach\s+database\b",
    r"\bpragma\s+\w+\s*=",
    r"\bcreate\s+(?:table|index|view|trigger)\b",
]


@dataclass
class SQLValidationResult:
    ok: bool
    safe_sql: str = ""
    reason: str = ""
    layer: str = "ast_validator"
    tables_used: list[str] = field(default_factory=list)
    columns_touched: list[str] = field(default_factory=list)
    limit_applied: int | None = None
    limit_clamped: bool = False


def check_unsafe_user_intent(question: str) -> tuple[bool, str]:
    """Layer 1 pre-check: refuse explicit write/DDL requests before calling LLM."""
    q_lower = question.strip().lower()
    for pattern in UNSAFE_INTENT_PATTERNS:
        if re.search(pattern, q_lower):
            return (
                False,
                "Refused before model: Queryosity operates in strict read-only mode "
                "and cannot create, modify, or delete database records or tables.",
            )
    return True, ""


def _resolve_alias_map(ast: exp.Expression) -> dict[str, str]:
    """Map table aliases (lower) -> real table names (lower)."""
    alias_map: dict[str, str] = {}
    cte_names = {
        cte.alias_or_name.lower()
        for cte in ast.find_all(exp.CTE)
        if cte.alias_or_name
    }
    for tbl in ast.find_all(exp.Table):
        real_name = (tbl.name or "").lower()
        if not real_name or real_name in cte_names:
            continue
        alias_map[real_name] = real_name
        if tbl.alias:
            alias_map[tbl.alias.lower()] = real_name
    return alias_map


def validate_sql(
    sql: str,
    schema: "DatabaseSchema | None" = None,
    max_rows: int = 500,
) -> SQLValidationResult:
    """Layer 2 deterministic AST validation using sqlglot."""
    raw = (sql or "").strip()
    if not raw:
        return SQLValidationResult(ok=False, reason="Empty SQL query.", layer="ast_validator")

    try:
        parsed_list = [s for s in sqlglot.parse(raw, read="sqlite") if s is not None]
    except Exception as exc:
        return SQLValidationResult(
            ok=False,
            reason=f"SQL syntax parse error: {exc}",
            layer="ast_validator",
        )

    if len(parsed_list) != 1:
        return SQLValidationResult(
            ok=False,
            reason=f"Blocked: Expected exactly 1 SQL statement, found {len(parsed_list)}.",
            layer="ast_validator",
        )

    ast = parsed_list[0]

    # Root must be a read-only SELECT or UNION/INTERSECT/EXCEPT
    if not isinstance(ast, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        return SQLValidationResult(
            ok=False,
            reason=f"Blocked: Only SELECT queries are allowed (got {type(ast).__name__}).",
            layer="ast_validator",
        )

    # Walk full AST to block nested writes, DDL, PRAGMA, ATTACH, or arbitrary commands
    for node in ast.walk():
        if isinstance(node, FORBIDDEN_AST_TYPES) or getattr(node, "key", "").lower() in FORBIDDEN_NODE_KEYS:
            return SQLValidationResult(
                ok=False,
                reason=f"Blocked: Disallowed SQL operation '{type(node).__name__}' detected.",
                layer="ast_validator",
            )

    # Collect CTE names & aliases so we don't flag them as missing schema tables/columns
    cte_names = {
        cte.alias_or_name.lower()
        for cte in ast.find_all(exp.CTE)
        if cte.alias_or_name
    }
    select_aliases = {
        alias.alias.lower()
        for alias in ast.find_all(exp.Alias)
        if alias.alias
    }

    tables_used_set: list[str] = []
    alias_map = _resolve_alias_map(ast)

    for tbl in ast.find_all(exp.Table):
        t_name = (tbl.name or "").strip()
        if not t_name:
            continue
        t_lower = t_name.lower()
        if t_lower in cte_names:
            continue
        if schema is not None and t_lower not in schema.valid_tables:
            return SQLValidationResult(
                ok=False,
                reason=f"Schema error: Table '{t_name}' does not exist in {schema.db_name}.",
                layer="schema_validator",
            )
        if t_name not in tables_used_set:
            tables_used_set.append(t_name)

    columns_touched_set: list[str] = []
    if schema is not None:
        valid_by_table = schema.valid_columns_by_table
        all_cols = schema.all_valid_columns
        has_cte_or_subquery = bool(cte_names) or any(
            isinstance(n, exp.Subquery) for n in ast.walk()
        )

        for col in ast.find_all(exp.Column):
            c_name = (col.name or "").strip()
            if not c_name or c_name == "*":
                continue
            c_lower = c_name.lower()
            t_qual = (col.table or "").strip().lower()

            if t_qual:
                if t_qual in alias_map:
                    real_tbl = alias_map[t_qual]
                    if real_tbl in valid_by_table and c_lower not in valid_by_table[real_tbl]:
                        return SQLValidationResult(
                            ok=False,
                            reason=(
                                f"Schema error: Column '{col.table}.{c_name}' "
                                f"does not exist on table '{real_tbl}'."
                            ),
                            layer="schema_validator",
                        )
                    qualified = f"{real_tbl}.{c_name}"
                    if qualified not in columns_touched_set:
                        columns_touched_set.append(qualified)
            else:
                if (
                    not has_cte_or_subquery
                    and c_lower not in select_aliases
                    and c_lower not in all_cols
                ):
                    return SQLValidationResult(
                        ok=False,
                        reason=f"Schema error: Column '{c_name}' does not exist in {schema.db_name}.",
                        layer="schema_validator",
                    )
                if c_name not in columns_touched_set:
                    columns_touched_set.append(c_name)

    # Enforce LIMIT <= max_rows on outermost query
    limit_clamped = False
    existing_limit = ast.args.get("limit")
    if existing_limit is not None and isinstance(existing_limit.expression, exp.Literal):
        try:
            lim_val = int(existing_limit.expression.name)
            if lim_val > max_rows:
                ast.set("limit", exp.Limit(expression=exp.Literal.number(max_rows)))
                limit_applied = max_rows
                limit_clamped = True
            else:
                limit_applied = lim_val
        except ValueError:
            ast.set("limit", exp.Limit(expression=exp.Literal.number(max_rows)))
            limit_applied = max_rows
            limit_clamped = True
    elif existing_limit is None and isinstance(ast, exp.Select):
        ast.set("limit", exp.Limit(expression=exp.Literal.number(max_rows)))
        limit_applied = max_rows
        limit_clamped = True
    else:
        limit_applied = max_rows

    safe_sql = ast.sql(dialect="sqlite")
    return SQLValidationResult(
        ok=True,
        safe_sql=safe_sql,
        reason="Passed AST & schema read-only validation",
        layer="ast_validator",
        tables_used=tables_used_set,
        columns_touched=columns_touched_set,
        limit_applied=limit_applied,
        limit_clamped=limit_clamped,
    )
