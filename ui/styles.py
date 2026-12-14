"""Champagne & Ivory + Sandstone & Olive theme styling and brand header for Queryosity."""

from __future__ import annotations

import base64
import html
from pathlib import Path

import streamlit as st

LOGO_PATH = Path(__file__).resolve().parent.parent / "assets" / "queryosity_logo.png"

CUSTOM_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Cormorant+Garamond:wght@600;700&family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500&display=swap');

:root {
    --ivory: #FAF7F2;
    --champagne: #EFE6D8;
    --champagne-soft: #F5EFE5;
    --sandstone: #C8B08E;
    --sandstone-border: #DDD2C0;
    --olive: #5C6740;
    --sage: #6F7D4E;
    --charcoal: #23201C;
    --muted: #6E665B;
}

html, body, [class*="css"] {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
    color: var(--charcoal);
}

/* 55% Ivory main canvas with subtle Champagne & Sandstone warmth */
.stApp {
    background:
        radial-gradient(ellipse 75% 40% at 50% 0%, rgba(200, 176, 142, 0.20), transparent 70%),
        linear-gradient(to right, rgba(200, 176, 142, 0.14) 1px, transparent 1px),
        linear-gradient(to bottom, rgba(200, 176, 142, 0.14) 1px, transparent 1px),
        var(--ivory);
    background-size: 100% 100%, 44px 44px, 44px 44px, 100% 100%;
    color: var(--charcoal);
}

/* 20% Champagne Sidebar */
section[data-testid="stSidebar"] {
    background-color: var(--champagne);
    border-right: 1px solid var(--sandstone-border);
}

section[data-testid="stSidebar"] * {
    color: var(--charcoal);
}

/* Top Brand Banner with Scroll-Fade */
@keyframes queryosityScrollFade {
    0% {
        opacity: 1;
        transform: translateY(0px) scale(1);
    }
    18% {
        opacity: 0.25;
        transform: translateY(-6px) scale(0.985);
    }
    32%, 100% {
        opacity: 0.08;
        transform: translateY(-10px) scale(0.975);
    }
}

.q-brand-banner {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 18px;
    background: linear-gradient(135deg, #FFFFFF 0%, var(--champagne-soft) 100%);
    border: 1px solid var(--sandstone-border);
    border-radius: 16px;
    padding: 14px 24px;
    margin-bottom: 18px;
    box-shadow: 0 8px 24px -14px rgba(35, 32, 28, 0.14);
    transition: opacity 0.3s ease;
}

@supports (animation-timeline: scroll()) {
    .q-brand-banner {
        animation: queryosityScrollFade linear both;
        animation-timeline: scroll(root);
        animation-range: 0px 340px;
    }
}

.q-brand-logo-img {
    height: 58px;
    width: auto;
    object-fit: contain;
    mix-blend-mode: multiply;
}

.q-brand-tagline {
    font-family: 'Cormorant Garamond', Georgia, serif;
    font-size: 20px;
    font-weight: 700;
    color: var(--olive);
    letter-spacing: 0.01em;
}

.q-brand-sub {
    font-size: 12px;
    color: var(--muted);
    margin-top: 2px;
}

/* Cards */
.q-card {
    background: #FFFFFF;
    border: 1px solid var(--sandstone-border);
    border-radius: 14px;
    padding: 18px 20px;
    margin-bottom: 14px;
    box-shadow: 0 4px 16px -10px rgba(35, 32, 28, 0.10);
}

.q-card-champagne {
    background: var(--champagne-soft);
    border: 1px solid var(--sandstone-border);
    border-radius: 14px;
    padding: 18px 20px;
    margin-bottom: 14px;
}

.q-card-glow {
    background: linear-gradient(145deg, #FFFFFF, var(--champagne-soft));
    border: 1px solid var(--sandstone);
    border-radius: 16px;
    padding: 20px 22px;
    box-shadow: 0 12px 30px -14px rgba(92, 103, 64, 0.18);
    margin-bottom: 14px;
}

/* Badges */
.q-badge-olive {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: rgba(92, 103, 64, 0.12);
    border: 1px solid rgba(92, 103, 64, 0.42);
    color: #3E4828;
    padding: 4px 12px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
}

.q-badge-sand {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: rgba(200, 176, 142, 0.24);
    border: 1px solid #B89B74;
    color: #5E4B32;
    padding: 4px 12px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
}

.q-badge-red {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: rgba(180, 62, 52, 0.10);
    border: 1px solid rgba(180, 62, 52, 0.42);
    color: #992B22;
    padding: 4px 12px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
}

.q-badge-slate {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: var(--champagne);
    border: 1px solid var(--sandstone-border);
    color: var(--charcoal);
    padding: 4px 11px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 500;
}

.q-dq-banner {
    background: rgba(200, 176, 142, 0.22);
    border: 1px solid #B89B74;
    border-radius: 10px;
    padding: 11px 14px;
    color: #4A3820;
    font-size: 13px;
    margin: 10px 0;
}

.q-proof-box {
    background: rgba(92, 103, 64, 0.08);
    border: 1px solid rgba(92, 103, 64, 0.30);
    border-radius: 12px;
    padding: 10px 14px;
    margin-top: 10px;
}

.q-user-bubble {
    background: var(--charcoal);
    border: 1px solid #3D3832;
    color: #FAF7F2;
    border-radius: 14px 14px 4px 14px;
    padding: 10px 16px;
    font-size: 14px;
    font-weight: 500;
    display: inline-block;
    margin-bottom: 10px;
}

.q-audit-item {
    background: #FFFFFF;
    border: 1px solid var(--sandstone-border);
    border-radius: 10px;
    padding: 10px 12px;
    margin-bottom: 8px;
    font-size: 12px;
}

.q-hero-title {
    font-family: 'Cormorant Garamond', Georgia, serif;
    font-size: 3.0rem;
    font-weight: 700;
    line-height: 1.08;
    letter-spacing: -0.02em;
    color: var(--charcoal);
    margin-bottom: 12px;
}

.q-hero-olive {
    color: var(--olive);
}

.q-step-num {
    color: var(--sandstone);
    font-family: 'JetBrains Mono', monospace;
    font-size: 13px;
    font-weight: 700;
}

.q-trust-bar-bg {
    width: 100%;
    height: 8px;
    background: var(--champagne);
    border-radius: 999px;
    overflow: hidden;
    margin-top: 5px;
    margin-bottom: 10px;
}

.q-trust-bar-fill {
    height: 100%;
    background: linear-gradient(90deg, #5C6740, #8A9A5B);
    border-radius: 999px;
}

.q-kpi-box {
    background: #FFFFFF;
    border: 1px solid var(--sandstone-border);
    border-radius: 12px;
    padding: 14px 16px;
}

.q-kpi-box-sand {
    background: linear-gradient(135deg, #C8B08E, #B89B74);
    border: 1px solid #A88B64;
    border-radius: 12px;
    padding: 14px 16px;
    color: #23201C;
}

.q-kpi-val {
    font-size: 26px;
    font-weight: 800;
    color: var(--olive);
    line-height: 1.15;
}

.q-kpi-lbl {
    font-size: 11px;
    color: var(--muted);
    text-transform: uppercase;
    letter-spacing: 0.05em;
    margin-bottom: 4px;
    font-weight: 600;
}

/* Olive primary button + warm secondary buttons */
div.stButton > button[kind="primary"] {
    background: var(--olive);
    color: #FAF7F2;
    font-weight: 600;
    border: none;
    border-radius: 9px;
}
div.stButton > button[kind="primary"]:hover {
    background: #4A5432;
    color: #FAF7F2;
}
div.stButton > button {
    border-radius: 9px;
    border-color: var(--sandstone-border);
}

/* Schema Table Box Cards */
.q-er-box {
    background: #FFFFFF;
    border: 1px solid var(--sandstone);
    border-radius: 12px;
    overflow: hidden;
    margin-bottom: 14px;
    box-shadow: 0 4px 14px -8px rgba(35, 32, 28, 0.12);
}

.q-er-header {
    background: var(--charcoal);
    color: #FAF7F2;
    padding: 9px 14px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-weight: 700;
    font-size: 13.5px;
}

.q-er-rows-count {
    font-size: 11px;
    font-weight: 500;
    color: var(--sandstone);
}

.q-er-col {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 6px 14px;
    border-bottom: 1px solid #F1EAE0;
    font-size: 12.5px;
}

.q-er-col:last-child {
    border-bottom: none;
}

.q-er-type {
    font-family: 'JetBrains Mono', monospace;
    font-size: 11px;
    color: var(--muted);
}

.q-key-pk {
    background: rgba(92, 103, 64, 0.15);
    color: #3E4828;
    font-size: 10px;
    font-weight: 700;
    padding: 1px 6px;
    border-radius: 5px;
    margin-right: 5px;
}

.q-key-fk {
    background: rgba(200, 176, 142, 0.35);
    color: #5E4B32;
    font-size: 10px;
    font-weight: 700;
    padding: 1px 6px;
    border-radius: 5px;
    margin-right: 5px;
}

/* Floating Bottom-Right Copilot Icon Button (zero layout impact) */
.st-key-copilot_fab_wrap {
    position: fixed !important;
    bottom: 24px !important;
    right: 26px !important;
    width: auto !important;
    z-index: 9999 !important;
}

.st-key-copilot_fab_wrap button {
    background: #23201C !important;
    color: #FAF7F2 !important;
    border: 1px solid #C8B08E !important;
    border-radius: 999px !important;
    padding: 10px 18px !important;
    font-size: 13px !important;
    font-weight: 600 !important;
    box-shadow: 0 10px 26px -6px rgba(35, 32, 28, 0.35) !important;
    width: auto !important;
    min-height: 42px !important;
    transition: transform 0.15s ease, background 0.15s ease !important;
}

.st-key-copilot_fab_wrap button:hover {
    background: #5C6740 !important;
    border-color: #5C6740 !important;
    transform: translateY(-2px);
}

/* Minimalistic, translucent, faded suggestion lines inside Copilot dialog */
.st-key-cop_sugs_wrap button {
    background: rgba(239, 230, 216, 0.32) !important;
    border: 1px solid rgba(200, 176, 142, 0.35) !important;
    color: rgba(35, 32, 28, 0.58) !important;
    font-size: 12px !important;
    font-weight: 500 !important;
    padding: 4px 10px !important;
    min-height: 30px !important;
    border-radius: 8px !important;
    justify-content: flex-start !important;
    text-align: left !important;
    box-shadow: none !important;
    transition: all 0.15s ease !important;
}

.st-key-cop_sugs_wrap button:hover {
    background: rgba(239, 230, 216, 0.72) !important;
    border-color: rgba(92, 103, 64, 0.45) !important;
    color: rgba(35, 32, 28, 0.92) !important;
}
</style>
"""


def inject_styles() -> None:
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)


def esc(text: object) -> str:
    return html.escape(str(text))


def get_logo_data_uri() -> str:
    if not LOGO_PATH.exists():
        return ""
    b64 = base64.b64encode(LOGO_PATH.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def render_brand_banner(active_db_name: str = "") -> None:
    """Render the full Queryosity wordmark logo at the top of the webpage (fades on scroll)."""
    uri = get_logo_data_uri()
    logo_html = (
        f'<img src="{uri}" class="q-brand-logo-img" alt="Queryosity AI Analytics Platform"/>'
        if uri
        else '<span style="font-size:24px;font-weight:800;">Queryosity</span>'
    )
    db_pill = (
        f'<span class="q-badge-olive">● Connected: {esc(active_db_name)} · Read-Only</span>'
        if active_db_name
        else ""
    )
    st.markdown(
        f"""
        <div class="q-brand-banner">
            <div style="display:flex;align-items:center;gap:18px;flex-wrap:wrap;">
                {logo_html}
            </div>
            <div style="text-align:right;">
                <div class="q-brand-tagline">Clarity behind every query.</div>
                <div class="q-brand-sub" style="margin-top:4px;">{db_pill}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_trust_badge(score: int, label: str) -> str:
    if score >= 85:
        cls = "q-badge-olive"
        icon = "🛡️"
    elif score >= 65:
        cls = "q-badge-sand"
        icon = "⚠️"
    else:
        cls = "q-badge-red"
        icon = "🚩"
    return f'<span class="{cls}">{icon} Trust score {score} / 100 · {esc(label)}</span>'


def render_footer() -> None:
    """Render a subtle editorial copyright footer at the bottom of every page."""
    st.markdown(
        """
        <div style="margin-top:42px;padding:16px 0 8px 0;border-top:1px solid #DDD2C0;
        display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;
        font-size:12px;color:#6E665B;">
            <span><strong style="color:#23201C;">Queryosity</strong> · Clarity behind every query.</span>
            <span>&copy; 2026 <strong style="color:#23201C;">Prayag Maru</strong>. All rights reserved.</span>
        </div>
        """,
        unsafe_allow_html=True,
    )
