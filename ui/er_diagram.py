"""Pure-SVG Entity-Relationship diagram renderer with proper table boxes & PK/FK lines."""

from __future__ import annotations

import html
from typing import Any

from engine.schema_engine import DatabaseSchema


def _esc(s: object) -> str:
    return html.escape(str(s))


def build_er_diagram_svg(
    schema: DatabaseSchema,
    relationships: list[dict[str, Any]],
) -> tuple[str, int]:
    """Render all tables as bordered boxes with columns inside and curved FK->PK lines."""
    table_names = list(schema.tables.keys())
    if not table_names:
        return "<p>No tables found.</p>", 120

    cols_per_row = 3
    box_w = 270
    col_gap = 65
    row_gap = 46
    header_h = 34
    col_h = 24
    pad_x = 24
    pad_y = 24

    fk_lookup: set[tuple[str, str]] = {
        (str(r["from_table"]).lower(), str(r["from_col"]).lower())
        for r in relationships
    }
    pk_target_lookup: set[tuple[str, str]] = {
        (str(r["to_table"]).lower(), str(r["to_col"]).lower())
        for r in relationships
    }

    # Group into rows to compute y offsets cleanly
    rows_of_tables: list[list[str]] = [
        table_names[i : i + cols_per_row]
        for i in range(0, len(table_names), cols_per_row)
    ]

    box_pos: dict[str, tuple[int, int, int]] = {}  # table -> (x, y, h)
    col_anchors: dict[tuple[str, str], tuple[int, int, int]] = {}  # (tbl, col) -> (left_x, right_x, mid_y)

    curr_y = pad_y
    max_width = pad_x * 2 + min(len(table_names), cols_per_row) * box_w + max(0, min(len(table_names), cols_per_row) - 1) * col_gap

    for row_tbls in rows_of_tables:
        max_h_in_row = 0
        for c_idx, t_name in enumerate(row_tbls):
            t_info = schema.tables[t_name]
            n_cols = len(t_info.columns)
            box_h = header_h + max(1, n_cols) * col_h + 8
            x = pad_x + c_idx * (box_w + col_gap)
            y = curr_y
            box_pos[t_name] = (x, y, box_h)
            max_h_in_row = max(max_h_in_row, box_h)

            for k_idx, col in enumerate(t_info.columns):
                mid_y = y + header_h + k_idx * col_h + (col_h // 2) + 2
                col_anchors[(t_name.lower(), col["name"].lower())] = (x, x + box_w, mid_y)

        curr_y += max_h_in_row + row_gap

    total_h = curr_y + 10
    total_w = max(960, max_width)

    svg_parts: list[str] = [
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<style>'
        'body{margin:0;padding:8px;background:#FAF7F2;font-family:Inter,-apple-system,sans-serif;}'
        '.wrap{width:100%;overflow:auto;background:#FAF7F2;border:1px solid #DDD2C0;border-radius:14px;padding:10px;box-sizing:border-box;}'
        '</style></head><body><div class="wrap">',
        f'<svg viewBox="0 0 {total_w} {total_h}" width="100%" '
        f'style="min-width:{min(total_w, 860)}px;height:auto;display:block;">',
        """
        <defs>
            <marker id="q-arrow-olive" markerWidth="9" markerHeight="7" refX="8" refY="3.5" orient="auto">
                <polygon points="0 0, 9 3.5, 0 7" fill="#5C6740"/>
            </marker>
            <marker id="q-arrow-sand" markerWidth="9" markerHeight="7" refX="8" refY="3.5" orient="auto">
                <polygon points="0 0, 9 3.5, 0 7" fill="#9E825D"/>
            </marker>
        </defs>
        """,
    ]

    # 1. Draw Relationship Connector Lines behind boxes (or softly routed around edges)
    for r_idx, rel in enumerate(relationships):
        ft = str(rel.get("from_table", "")).lower()
        fc = str(rel.get("from_col", "")).lower()
        tt = str(rel.get("to_table", "")).lower()
        tc = str(rel.get("to_col", "")).lower()
        src = col_anchors.get((ft, fc))
        dst = col_anchors.get((tt, tc))
        if not src or not dst:
            continue

        s_left, s_right, sy = src
        d_left, d_right, dy = dst

        # Pick nearest sides for clean routing
        if s_right < d_left:
            x1, x2 = s_right, d_left
            c1x, c2x = x1 + 42, x2 - 42
        elif d_right < s_left:
            x1, x2 = s_left, d_right
            c1x, c2x = x1 - 42, x2 + 42
        else:
            # Same column stack: route neatly along right gutter
            gutter_offset = 24 + (r_idx % 4) * 10
            x1, x2 = s_right, d_right
            c1x, c2x = x1 + gutter_offset, x2 + gutter_offset

        is_custom = rel.get("source") in ("custom", "edited")
        stroke = "#5C6740" if is_custom else "#9E825D"
        marker = "url(#q-arrow-olive)" if is_custom else "url(#q-arrow-sand)"
        dash = ' stroke-dasharray="5,3"' if is_custom else ""
        tip = _esc(f"{rel['from_table']}.{rel['from_col']} -> {rel['to_table']}.{rel['to_col']} ({rel.get('cardinality', 'Many-to-One')})")

        svg_parts.append(
            f'<g><title>{tip}</title>'
            f'<path d="M {x1} {sy} C {c1x} {sy}, {c2x} {dy}, {x2} {dy}" '
            f'fill="none" stroke="{stroke}" stroke-width="2"{dash} marker-end="{marker}" opacity="0.88"/>'
            f'<circle cx="{x1}" cy="{sy}" r="3.5" fill="{stroke}"/>'
            f'</g>'
        )

    # 2. Draw Table Boxes with Columns Inside
    for t_name in table_names:
        t_info = schema.tables[t_name]
        x, y, box_h = box_pos[t_name]

        svg_parts.append(
            f'<g>'
            f'<rect x="{x}" y="{y}" width="{box_w}" height="{box_h}" rx="10" '
            f'fill="#FFFFFF" stroke="#C8B08E" stroke-width="1.4"/>'
            # Header bar (top corners rounded cleanly via clip or overlay)
            f'<rect x="{x}" y="{y}" width="{box_w}" height="{header_h}" rx="10" fill="#23201C"/>'
            f'<rect x="{x}" y="{y + header_h - 10}" width="{box_w}" height="10" fill="#23201C"/>'
            f'<text x="{x + 12}" y="{y + 22}" fill="#FAF7F2" font-size="13" font-weight="700">{_esc(t_name)}</text>'
            f'<text x="{x + box_w - 10}" y="{y + 21}" fill="#C8B08E" font-size="10.5" font-weight="600" text-anchor="end">{t_info.row_count:,} rows</text>'
        )

        for k_idx, col in enumerate(t_info.columns):
            cy = y + header_h + k_idx * col_h + 2
            c_name = col["name"]
            c_type = (col["type"] or "TEXT").upper()[:10]
            is_pk = bool(col["pk"]) or (t_name.lower(), c_name.lower()) in pk_target_lookup
            is_fk = (t_name.lower(), c_name.lower()) in fk_lookup

            row_bg = "#FAF7F2" if k_idx % 2 == 1 else "#FFFFFF"
            svg_parts.append(
                f'<rect x="{x + 1}" y="{cy}" width="{box_w - 2}" height="{col_h}" fill="{row_bg}"/>'
            )

            label_x = x + 12
            if is_pk:
                svg_parts.append(
                    f'<rect x="{label_x}" y="{cy + 4}" width="24" height="15" rx="4" fill="rgba(92,103,64,0.18)"/>'
                    f'<text x="{label_x + 12}" y="{cy + 15}" fill="#3E4828" font-size="9" font-weight="700" text-anchor="middle">PK</text>'
                )
                label_x += 29
            if is_fk:
                svg_parts.append(
                    f'<rect x="{label_x}" y="{cy + 4}" width="24" height="15" rx="4" fill="rgba(200,176,142,0.42)"/>'
                    f'<text x="{label_x + 12}" y="{cy + 15}" fill="#5E4B32" font-size="9" font-weight="700" text-anchor="middle">FK</text>'
                )
                label_x += 29

            disp_name = c_name if len(c_name) <= 18 else c_name[:17] + "…"
            svg_parts.append(
                f'<text x="{label_x}" y="{cy + 16}" fill="#23201C" font-size="11.5" font-weight="500">{_esc(disp_name)}</text>'
                f'<text x="{x + box_w - 10}" y="{cy + 16}" fill="#6E665B" font-size="10" font-family="JetBrains Mono,monospace" text-anchor="end">{_esc(c_type)}</text>'
            )

        svg_parts.append("</g>")

    svg_parts.append("</svg></div></body></html>")
    return "\n".join(svg_parts), total_h
