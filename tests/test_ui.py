"""Headless Streamlit UI smoke test covering all 7 pages of Queryosity + Copilot."""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

APP_PATH = Path(__file__).resolve().parent.parent / "app.py"


def test_streamlit_all_pages_render_cleanly():
    at = AppTest.from_file(str(APP_PATH), default_timeout=25)
    at.run()
    assert not at.exception, f"Overview exception: {at.exception}"

    pages = [
        "Ask Queryosity",
        "Analysis Notebook",
        "SQL Workbench",
        "Schema & Glossary",
        "Saved & Digests",
        "Security & Audit",
        "30-Q Benchmark",
    ]
    for page in pages:
        at.sidebar.radio[0].set_value(page).run()
        assert not at.exception, f"Page '{page}' raised exception: {at.exception}"

    # Verify Analysis Notebook can add and execute a SQL cell cleanly
    at.sidebar.radio[0].set_value("Analysis Notebook").run()
    add_sql_btns = [b for b in at.button if b.label == "＋ SQL"]
    assert add_sql_btns, "Expected + SQL button on Analysis Notebook"
    add_sql_btns[0].click().run()
    assert not at.exception
    run_btns_nb = [b for b in at.button if "▶ Run" in b.label]
    assert run_btns_nb
    run_btns_nb[-1].click().run()
    assert not at.exception

    # Verify SQL Workbench executes a read-only SELECT query cleanly
    at.sidebar.radio[0].set_value("SQL Workbench").run()
    run_btns = [b for b in at.button if "Run Read-Only SQL" in b.label]
    assert run_btns, "Expected Run Read-Only SQL button on SQL Workbench"
    run_btns[0].click().run()
    assert not at.exception

    # Verify floating Copilot button opens compact dialog cleanly
    fab_btns = [b for b in at.button if "Any help" in b.label]
    assert fab_btns, "Expected floating Any help? Copilot button"
    fab_btns[0].click().run()
    assert not at.exception

    # Verify clicking an attack sandbox button on Security & Audit executes cleanly
    at.sidebar.radio[0].set_value("Security & Audit").run()
    attack_btns = [b for b in at.button if "Test DROP TABLE" in b.label]
    assert attack_btns, "Expected Test DROP TABLE button on Security & Audit page"
    attack_btns[0].click().run()
    assert not at.exception
    assert at.success, "Expected success alert showing all 3 layers blocked attack"
