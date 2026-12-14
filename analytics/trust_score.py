"""Transparent deterministic Trust Score (0-100) rubric."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TrustCheck:
    name: str
    earned: int
    maximum: int
    status: str  # "pass" | "warn" | "fail"
    detail: str


@dataclass
class TrustReport:
    total_score: int
    label: str
    checks: list[TrustCheck] = field(default_factory=list)


def compute_trust_score(
    sql_valid: bool,
    repaired_once: bool,
    schema_verified: bool,
    glossary_matched: bool,
    has_assumptions: bool,
    data_quality_points: int,
    data_quality_warnings: list[str],
    cross_check_status: str = "not_run",  # "matched" | "mismatch" | "not_run" | "error"
) -> TrustReport:
    """Compute a deterministic 0-100 verification score from post-query checks."""
    checks: list[TrustCheck] = []

    # 1. SQL Safety & Well-Formed (25 pts)
    s_pts = 25 if sql_valid else 0
    checks.append(
        TrustCheck(
            name="The query is safe and well-formed",
            earned=s_pts,
            maximum=25,
            status="pass" if sql_valid else "fail",
            detail="Passed sqlglot AST & read-only SQLite sandbox" if sql_valid else "Blocked or invalid SQL",
        )
    )

    # 2. Schema Grounding (20 pts)
    if not schema_verified:
        g_pts, g_stat, g_det = 0, "fail", "Unverified tables or columns"
    elif repaired_once:
        g_pts, g_stat, g_det = 16, "warn", "Required 1 self-repair pass before execution"
    else:
        g_pts, g_stat, g_det = 20, "pass", "All tables and columns verified on first pass"
    checks.append(
        TrustCheck(
            name="It uses real tables and fields",
            earned=g_pts,
            maximum=20,
            status=g_stat,
            detail=g_det,
        )
    )

    # 3. Glossary & Business Definitions (20 pts)
    if glossary_matched:
        gl_pts, gl_stat, gl_det = 20, "pass", "Aligned with your approved business glossary"
    elif has_assumptions:
        gl_pts, gl_stat, gl_det = 15, "warn", "Inferred assumptions shown — click Change to save to glossary"
    else:
        gl_pts, gl_stat, gl_det = 18, "pass", "Direct schema query with minimal ambiguity"
    checks.append(
        TrustCheck(
            name="It follows your glossary definitions",
            earned=gl_pts,
            maximum=20,
            status=gl_stat,
            detail=gl_det,
        )
    )

    # 4. Data Health (20 pts)
    dq_pts = max(0, min(20, int(data_quality_points)))
    dq_stat = "pass" if not data_quality_warnings else "warn"
    dq_det = (
        "No blanks, casing splits, or truncation found"
        if not data_quality_warnings
        else f"{len(data_quality_warnings)} data-quality heads-up item(s) flagged"
    )
    checks.append(
        TrustCheck(
            name="It ran cleanly on healthy data",
            earned=dq_pts,
            maximum=20,
            status=dq_stat,
            detail=dq_det,
        )
    )

    # 5. Independent Cross-Check (15 pts)
    if cross_check_status == "matched":
        cc_pts, cc_stat, cc_det = 15, "pass", "A second independent query returned identical results"
    elif cross_check_status == "mismatch":
        cc_pts, cc_stat, cc_det = 0, "fail", "Two independent SQL formulations disagreed — inspect SQL"
    elif cross_check_status == "error":
        cc_pts, cc_stat, cc_det = 7, "warn", "Cross-check query could not be verified"
    else:
        cc_pts, cc_stat, cc_det = 10, "warn", "Cross-check toggle off (enable in sidebar for full 15/15)"
    checks.append(
        TrustCheck(
            name="A second, independent query agrees",
            earned=cc_pts,
            maximum=15,
            status=cc_stat,
            detail=cc_det,
        )
    )

    total = sum(c.earned for c in checks)
    if total >= 85:
        label = "High trust"
    elif total >= 65:
        label = "Moderate trust"
    else:
        label = "Needs review"

    return TrustReport(total_score=total, label=label, checks=checks)
