"""Business Glossary, Learned Corrections, and Saved Questions manager."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
GLOSSARY_PATH = DATA_DIR / "glossary.json"
CORRECTIONS_PATH = DATA_DIR / "corrections.json"
SAVED_QUESTIONS_PATH = DATA_DIR / "saved_questions.json"
RELATIONSHIPS_PATH = DATA_DIR / "relationships.json"


def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


# --- Business Glossary ---


def load_glossary(db_key: str) -> dict[str, str]:
    all_glossaries = _read_json(GLOSSARY_PATH, {})
    return dict(all_glossaries.get(db_key, {}))


def save_glossary(db_key: str, entries: dict[str, str]) -> None:
    all_glossaries = _read_json(GLOSSARY_PATH, {})
    all_glossaries[db_key] = {
        k.strip(): v.strip() for k, v in entries.items() if k.strip() and v.strip()
    }
    _write_json(GLOSSARY_PATH, all_glossaries)


def upsert_glossary_term(db_key: str, term: str, definition: str) -> dict[str, str]:
    current = load_glossary(db_key)
    current[term.strip()] = definition.strip()
    save_glossary(db_key, current)
    return current


def delete_glossary_term(db_key: str, term: str) -> dict[str, str]:
    current = load_glossary(db_key)
    current.pop(term, None)
    save_glossary(db_key, current)
    return current


def format_glossary_prompt(db_key: str) -> str:
    glossary = load_glossary(db_key)
    if not glossary:
        return "No custom business glossary terms defined yet."
    lines = ["Approved Business Glossary (follow these exact definitions):"]
    for term, rule in glossary.items():
        lines.append(f"- {term}: {rule}")
    return "\n".join(lines)


# --- Learned Corrections (Feedback Memory) ---


def load_corrections(db_key: str | None = None) -> list[dict[str, Any]]:
    items = _read_json(CORRECTIONS_PATH, [])
    if not isinstance(items, list):
        return []
    if db_key is None:
        return items
    return [c for c in items if c.get("db_key") == db_key]


def add_correction(
    db_key: str,
    question: str,
    bad_sql: str,
    corrected_sql: str,
    note: str = "",
) -> dict[str, Any]:
    items = load_corrections(None)
    entry = {
        "id": f"corr_{len(items) + 1}_{int(datetime.now(timezone.utc).timestamp())}",
        "db_key": db_key,
        "question": question.strip(),
        "bad_sql": bad_sql.strip(),
        "corrected_sql": corrected_sql.strip(),
        "note": note.strip(),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    items.append(entry)
    _write_json(CORRECTIONS_PATH, items)
    return entry


def delete_correction(corr_id: str) -> None:
    items = [c for c in load_corrections(None) if c.get("id") != corr_id]
    _write_json(CORRECTIONS_PATH, items)


def _tokenize(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9_]+", text.lower()) if len(w) > 2}


def retrieve_relevant_corrections(
    db_key: str, question: str, top_k: int = 3
) -> list[dict[str, Any]]:
    """Retrieve the most similar past user corrections for few-shot injection."""
    items = load_corrections(db_key)
    if not items:
        return []
    q_tokens = _tokenize(question)
    scored: list[tuple[float, dict[str, Any]]] = []
    for item in items:
        c_tokens = _tokenize(item.get("question", "") + " " + item.get("note", ""))
        if not q_tokens or not c_tokens:
            score = 0.0
        else:
            score = len(q_tokens & c_tokens) / len(q_tokens | c_tokens)
        scored.append((score, item))
    scored.sort(key=lambda x: x[0], reverse=True)
    # Include top matches (even low score if total <= top_k so recent lessons apply)
    return [item for score, item in scored[:top_k] if score > 0.08 or len(items) <= top_k]


# --- Saved Questions Library ---


def load_saved_questions(db_key: str) -> list[dict[str, Any]]:
    data = _read_json(SAVED_QUESTIONS_PATH, {})
    return list(data.get(db_key, []))


def add_saved_question(
    db_key: str, title: str, question: str, cadence: str = "Weekly"
) -> list[dict[str, Any]]:
    data = _read_json(SAVED_QUESTIONS_PATH, {})
    items = list(data.get(db_key, []))
    # Avoid duplicate questions
    if not any(i.get("question", "").strip().lower() == question.strip().lower() for i in items):
        items.append(
            {
                "id": f"sq_{len(items) + 1}_{int(datetime.now(timezone.utc).timestamp())}",
                "title": title.strip()[:80],
                "question": question.strip(),
                "cadence": cadence,
            }
        )
        data[db_key] = items
        _write_json(SAVED_QUESTIONS_PATH, data)
    return items


def delete_saved_question(db_key: str, question_id: str) -> list[dict[str, Any]]:
    data = _read_json(SAVED_QUESTIONS_PATH, {})
    items = [i for i in data.get(db_key, []) if i.get("id") != question_id]
    data[db_key] = items
    _write_json(SAVED_QUESTIONS_PATH, data)
    return items


# --- Table Relationships (Editable PK / FK Connections) ---


def load_relationships(db_key: str, schema: Any = None) -> list[dict[str, Any]]:
    """Load saved table relationships for a DB, seeding from schema FKs if absent."""
    data = _read_json(RELATIONSHIPS_PATH, {})
    if db_key in data and isinstance(data[db_key], list):
        return list(data[db_key])
    if schema is not None:
        return sync_relationships_from_schema(db_key, schema, overwrite=True)
    return []


def sync_relationships_from_schema(
    db_key: str, schema: Any, overwrite: bool = False
) -> list[dict[str, Any]]:
    """Populate relationships.json from introspected SQLite foreign keys."""
    data = _read_json(RELATIONSHIPS_PATH, {})
    if not overwrite and db_key in data and data[db_key]:
        return list(data[db_key])

    discovered: list[dict[str, Any]] = []
    idx = 1
    for t_name, t_info in schema.tables.items():
        for fk in t_info.foreign_keys:
            discovered.append(
                {
                    "id": f"rel_{db_key}_{idx}",
                    "from_table": t_name,
                    "from_col": fk["from"],
                    "to_table": fk["table"],
                    "to_col": fk["to"],
                    "cardinality": "Many-to-One",
                    "note": f"{t_name}.{fk['from']} references {fk['table']}.{fk['to']}",
                    "source": "detected",
                }
            )
            idx += 1
    data[db_key] = discovered
    _write_json(RELATIONSHIPS_PATH, data)
    return discovered


def upsert_relationship(
    db_key: str,
    from_table: str,
    from_col: str,
    to_table: str,
    to_col: str,
    cardinality: str = "Many-to-One",
    note: str = "",
    rel_id: str | None = None,
) -> list[dict[str, Any]]:
    """Add a new relationship or update an existing one."""
    data = _read_json(RELATIONSHIPS_PATH, {})
    items = list(data.get(db_key, []))
    clean_note = note.strip() or f"{from_table}.{from_col} connects to {to_table}.{to_col}"

    if rel_id:
        for item in items:
            if item.get("id") == rel_id:
                item.update(
                    {
                        "from_table": from_table,
                        "from_col": from_col,
                        "to_table": to_table,
                        "to_col": to_col,
                        "cardinality": cardinality,
                        "note": clean_note,
                        "source": "edited",
                    }
                )
                break
    else:
        items.append(
            {
                "id": f"rel_{db_key}_{len(items) + 1}_{int(datetime.now(timezone.utc).timestamp())}",
                "from_table": from_table,
                "from_col": from_col,
                "to_table": to_table,
                "to_col": to_col,
                "cardinality": cardinality,
                "note": clean_note,
                "source": "custom",
            }
        )
    data[db_key] = items
    _write_json(RELATIONSHIPS_PATH, data)
    return items


def delete_relationship(db_key: str, rel_id: str) -> list[dict[str, Any]]:
    data = _read_json(RELATIONSHIPS_PATH, {})
    items = [r for r in data.get(db_key, []) if r.get("id") != rel_id]
    data[db_key] = items
    _write_json(RELATIONSHIPS_PATH, data)
    return items


def format_relationships_prompt(db_key: str, schema: Any = None) -> str:
    rels = load_relationships(db_key, schema=schema)
    if not rels:
        return ""
    lines = ["Approved Table Relationships (use these exact JOIN keys):"]
    for r in rels:
        note = f" — {r['note']}" if r.get("note") else ""
        lines.append(
            f"- {r['from_table']}.{r['from_col']} -> {r['to_table']}.{r['to_col']} "
            f"({r.get('cardinality', 'Many-to-One')}){note}"
        )
    return "\n".join(lines)
