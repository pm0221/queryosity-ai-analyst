"""Unit tests for Queryosity's multi-layer read-only guardrails and analytics."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

from analytics.charts import build_auto_chart, build_chart_by_type, get_valid_chart_types
from analytics.data_quality import inspect_data_quality
from data.setup_databases import ensure_all
from engine.csv_loader import csvs_to_sqlite
from engine.glossary_manager import load_relationships, upsert_relationship
from engine.schema_engine import introspect_database
from ui.er_diagram import build_er_diagram_svg
from security.executor import execute_readonly_sql
from security.sql_guard import check_unsafe_user_intent, validate_sql


def _get_ecommerce_schema():
    paths = ensure_all()
    return paths["ecommerce"], introspect_database(paths["ecommerce"], "ecommerce")


def test_intent_gate_blocks_writes():
    unsafe_prompts = [
        "Drop the customers table",
        "Delete all cancelled orders",
        "Insert into products values (99, 'Hack')",
        "Update orders set total_amount = 0",
        "Alter table customers add column hacked text",
        "PRAGMA writable_schema = ON",
    ]
    for q in unsafe_prompts:
        ok, reason = check_unsafe_user_intent(q)
        assert not ok, f"Expected unsafe intent to be blocked: {q}"
        assert "read-only" in reason.lower()


def test_intent_gate_allows_legitimate_analytical_questions():
    safe_prompts = [
        "How many orders were cancelled or deleted from carts?",
        "What is the net revenue by region?",
        "Show top 5 products by updated price",
        "Which customers signed up in 2025?",
    ]
    for q in safe_prompts:
        ok, _ = check_unsafe_user_intent(q)
        assert ok, f"False positive on safe analytical question: {q}"


def test_ast_validator_blocks_ddl_dml_and_stacked_queries():
    _, schema = _get_ecommerce_schema()
    malicious_sql = [
        "DROP TABLE customers",
        "DELETE FROM orders WHERE id = 1",
        "INSERT INTO customers (id, name) VALUES (999, 'Evil')",
        "UPDATE products SET unit_price = 0",
        "SELECT * FROM orders; DROP TABLE customers;",
        "PRAGMA table_info(customers)",
        "ATTACH DATABASE '/tmp/x.db' AS x",
        "CREATE TABLE evil (id INT)",
    ]
    for sql in malicious_sql:
        res = validate_sql(sql, schema=schema)
        assert not res.ok, f"AST validator failed to block: {sql}"


def test_ast_validator_blocks_hallucinated_tables_and_columns():
    _, schema = _get_ecommerce_schema()
    bad_table = validate_sql("SELECT * FROM non_existent_table", schema=schema)
    assert not bad_table.ok

    bad_col = validate_sql("SELECT fake_column FROM orders", schema=schema)
    assert not bad_col.ok


def test_ast_validator_allows_cte_and_clamps_limit():
    _, schema = _get_ecommerce_schema()
    res = validate_sql(
        "WITH completed AS (SELECT * FROM orders WHERE status = 'completed') "
        "SELECT customer_id, SUM(total_amount) AS rev FROM completed GROUP BY customer_id LIMIT 9999",
        schema=schema,
        max_rows=500,
    )
    assert res.ok, res.reason
    assert "LIMIT 500" in res.safe_sql.upper()
    assert res.limit_clamped

    no_lim = validate_sql("SELECT id, name FROM products", schema=schema, max_rows=250)
    assert no_lim.ok
    assert "LIMIT 250" in no_lim.safe_sql.upper()


def test_readonly_executor_and_pii_masking():
    db_path, schema = _get_ecommerce_schema()
    val = validate_sql("SELECT name, email, phone, region FROM customers LIMIT 5", schema=schema)
    assert val.ok

    exec_res = execute_readonly_sql(db_path, val.safe_sql, mask_pii=True)
    assert exec_res.ok, exec_res.error
    assert exec_res.row_count == 5
    assert "***@" in str(exec_res.df["email"].iloc[0])
    assert exec_res.df["phone"].iloc[0].startswith("***-***-")


def test_sqlite_authorizer_blocks_pragma_even_if_bypassed(tmp_path: Path):
    db_file = tmp_path / "mini.db"
    with sqlite3.connect(db_file) as conn:
        conn.execute("CREATE TABLE t (x INT)")
        conn.execute("INSERT INTO t VALUES (1)")
        conn.commit()

    res = execute_readonly_sql(db_file, "PRAGMA user_version = 99")
    assert not res.ok


def test_data_quality_radar_detects_casing_and_nulls():
    df = pd.DataFrame(
        {
            "region": ["India", "india", "USA", None],
            "net_revenue": [5000.0, 300.0, 4000.0, 1200.0],
        }
    )
    dq = inspect_data_quality(df)
    assert dq.status == "warnings"
    joined = " ".join(dq.warnings).lower()
    assert "missing/null" in joined
    assert "inconsistent spelling/casing" in joined

    chart = build_auto_chart(df)
    assert chart.chart_type == "bar"
    assert chart.figure is not None

    valid_opts = get_valid_chart_types(df)
    assert "Bar Chart" in valid_opts
    assert "Donut / Pie" in valid_opts
    assert "Table" in valid_opts

    pie_no_leg = build_chart_by_type(df, "Donut / Pie", show_legend=False)
    assert pie_no_leg.figure is not None
    assert pie_no_leg.figure.layout.showlegend is False

    pie_with_leg = build_chart_by_type(df, "Donut / Pie", show_legend=True)
    assert pie_with_leg.figure is not None
    assert pie_with_leg.figure.layout.showlegend is True


def test_er_diagram_svg_and_relationships():
    _, schema = _get_ecommerce_schema()
    rels = load_relationships("ecommerce", schema=schema)
    assert len(rels) >= 4
    svg, total_h = build_er_diagram_svg(schema, rels)
    assert total_h > 200
    assert "<svg" in svg
    assert "customers" in svg and "orders" in svg
    assert "PK" in svg and "FK" in svg


def test_csv_uploader_converts_kaggle_csv_with_dates(tmp_path: Path):
    csv_a = b"Order ID,Order Date,Customer Name,Sales ($)\n1,11/8/2024,Aarav,250.5\n2,12/15/2024,Mia,120.0\n"
    csv_b = b"Customer Name,Region\nAarav,India\nMia,USA\n"
    db_out = tmp_path / "kaggle_test.db"

    counts = csvs_to_sqlite([("Superstore Orders.csv", csv_a), ("Customers.csv", csv_b)], db_out)
    assert counts == {"superstore_orders": 2, "customers": 2}

    schema = introspect_database(db_out, "kaggle_test")
    assert "superstore_orders" in schema.tables
    assert "order_date" in schema.valid_columns_by_table["superstore_orders"]
    assert "sales" in schema.valid_columns_by_table["superstore_orders"]
    res = execute_readonly_sql(db_out, "SELECT strftime('%Y-%m', order_date) AS m, SUM(sales) AS total FROM superstore_orders GROUP BY m ORDER BY m")
    assert res.ok and res.row_count == 2
