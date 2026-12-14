"""Database setup utility for Queryosity.

Ensures both built-in SQLite databases exist:
1. data/chinook.db - Standard Chinook music store relational database.
2. data/ecommerce.db - Deterministically generated 2024-2026 online shop DB
   with realistic order statuses and intentional data-quality quirks.
Also seeds default glossary, corrections, and saved questions JSON files.
"""

from __future__ import annotations

import json
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import requests

DATA_DIR = Path(__file__).resolve().parent
CHINOOK_PATH = DATA_DIR / "chinook.db"
ECOMMERCE_PATH = DATA_DIR / "ecommerce.db"
GLOSSARY_PATH = DATA_DIR / "glossary.json"
CORRECTIONS_PATH = DATA_DIR / "corrections.json"
SAVED_QUESTIONS_PATH = DATA_DIR / "saved_questions.json"

CHINOOK_URL = (
    "https://raw.githubusercontent.com/lerocha/chinook-database/"
    "master/ChinookDatabase/DataSources/Chinook_Sqlite.sqlite"
)


def ensure_chinook(force: bool = False) -> Path:
    """Download Chinook SQLite database if missing or empty."""
    if CHINOOK_PATH.exists() and CHINOOK_PATH.stat().st_size > 100_000 and not force:
        return CHINOOK_PATH

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    resp = requests.get(CHINOOK_URL, timeout=30)
    resp.raise_for_status()
    CHINOOK_PATH.write_bytes(resp.content)

    # Verify integrity
    with sqlite3.connect(CHINOOK_PATH) as conn:
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        ]
    if "Invoice" not in tables or "Customer" not in tables:
        raise RuntimeError(f"Downloaded chinook.db looks invalid. Tables: {tables}")
    return CHINOOK_PATH


def ensure_ecommerce(force: bool = False) -> Path:
    """Deterministically generate a 2024-2026 modern e-commerce database."""
    if ECOMMERCE_PATH.exists() and ECOMMERCE_PATH.stat().st_size > 50_000 and not force:
        return ECOMMERCE_PATH

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if ECOMMERCE_PATH.exists():
        ECOMMERCE_PATH.unlink()

    rng = random.Random(42)
    conn = sqlite3.connect(ECOMMERCE_PATH)
    cur = conn.cursor()

    cur.executescript(
        """
        PRAGMA foreign_keys = ON;

        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            phone TEXT NOT NULL,
            region TEXT,
            segment TEXT NOT NULL,
            signup_date TEXT NOT NULL
        );

        CREATE TABLE products (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            unit_price REAL NOT NULL,
            cost_price REAL NOT NULL,
            stock_qty INTEGER NOT NULL
        );

        CREATE TABLE orders (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL,
            order_date TEXT NOT NULL,
            status TEXT NOT NULL,
            payment_method TEXT NOT NULL,
            shipping_fee REAL NOT NULL,
            total_amount REAL NOT NULL,
            FOREIGN KEY (customer_id) REFERENCES customers(id)
        );

        CREATE TABLE order_items (
            id INTEGER PRIMARY KEY,
            order_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL,
            unit_price REAL NOT NULL,
            discount_pct REAL NOT NULL,
            FOREIGN KEY (order_id) REFERENCES orders(id),
            FOREIGN KEY (product_id) REFERENCES products(id)
        );

        CREATE TABLE reviews (
            id INTEGER PRIMARY KEY,
            product_id INTEGER NOT NULL,
            customer_id INTEGER NOT NULL,
            rating INTEGER NOT NULL,
            review_date TEXT NOT NULL,
            verified_purchase INTEGER NOT NULL,
            FOREIGN KEY (product_id) REFERENCES products(id),
            FOREIGN KEY (customer_id) REFERENCES customers(id)
        );
        """
    )

    first_names = [
        "Aarav", "Priya", "Rohan", "Ananya", "Liam", "Emma", "Noah", "Olivia",
        "Sophia", "Lucas", "Mia", "Ethan", "Zara", "Kabir", "Maya", "Vikram",
        "Hannah", "Daniel", "Neha", "Arjun", "Elena", "Mateo", "Chloe", "Dev",
    ]
    last_names = [
        "Sharma", "Patel", "Verma", "Nair", "Smith", "Johnson", "Brown", "Taylor",
        "Muller", "Weber", "Al-Mansoor", "Khan", "Chen", "Singh", "Kapoor", "Wilson",
    ]
    regions_weighted = (
        ["India"] * 32
        + ["india"] * 4       # Intentional casing quirk for Data Quality Radar
        + ["USA"] * 24
        + ["usa"] * 3         # Intentional casing quirk
        + ["UK"] * 16
        + ["Germany"] * 12
        + ["UAE"] * 8
        + ["Canada"] * 6
        + [None] * 5          # Intentional NULLs for Data Quality Radar
    )
    segments = ["Consumer", "Consumer", "SMB", "Enterprise"]

    customers = []
    start_signup = date(2023, 6, 1)
    for cid in range(1, 121):
        fn = rng.choice(first_names)
        ln = rng.choice(last_names)
        name = f"{fn} {ln}"
        email = f"{fn.lower()}.{ln.lower()}{cid}@example.com"
        phone = f"+1-555-{rng.randint(100, 999)}-{rng.randint(1000, 9999)}"
        region = rng.choice(regions_weighted)
        segment = rng.choice(segments)
        signup = (start_signup + timedelta(days=rng.randint(0, 900))).isoformat()
        customers.append((cid, name, email, phone, region, segment, signup))

    cur.executemany(
        "INSERT INTO customers VALUES (?, ?, ?, ?, ?, ?, ?)",
        customers,
    )

    product_catalog = [
        ("Noise-Cancelling Headphones", "Electronics", 199.0, 95.0, 140),
        ("4K USB-C Monitor 27\"", "Electronics", 379.0, 210.0, 55),
        ("Mechanical Keyboard Pro", "Workspace", 149.0, 62.0, 190),
        ("Ergonomic Wireless Mouse", "Workspace", 79.0, 28.0, 240),
        ("Standing Desk Converter", "Workspace", 259.0, 130.0, 65),
        ("Smart LED Desk Lamp", "Smart Home", 64.0, 24.0, 210),
        ("Wi-Fi 6E Mesh Router", "Electronics", 229.0, 118.0, 80),
        ("Thunderbolt 4 Dock", "Electronics", 219.0, 110.0, 95),
        ("Laptop Aluminum Stand", "Workspace", 49.0, 16.0, 320),
        ("Portable SSD 2TB", "Electronics", 169.0, 88.0, 175),
        ("Merino Wool Hoodie", "Apparel", 115.0, 42.0, 150),
        ("Tech Commuter Backpack", "Accessories", 129.0, 48.0, 160),
        ("Insulated Travel Tumbler", "Accessories", 34.0, 11.0, 400),
        ("Smart Air Purifier", "Smart Home", 189.0, 92.0, 70),
        ("Wireless Charging Pad", "Accessories", 39.0, 12.0, 350),
        ("Webcam 4K Studio", "Electronics", 139.0, 58.0, 125),
        ("Blue-Light Glasses", "Accessories", 45.0, 14.0, 260),
        ("Smart Thermostat Mini", "Smart Home", 149.0, 71.0, 88),
        ("Minimalist Leather Sleeve", "Accessories", 59.0, 20.0, 195),
        ("Cotton Oxford Shirt", "Apparel", 85.0, 29.0, 180),
        ("Desk Felt Mat XL", "Workspace", 29.0, 9.0, 380),
        ("Bluetooth Tracker Tag 4-Pack", "Smart Home", 79.0, 30.0, 220),
        ("USB-C GaN Charger 100W", "Accessories", 69.0, 25.0, 270),
        ("Studio Condenser Mic", "Electronics", 159.0, 68.0, 90),
    ]
    products = [
        (pid, name, cat, price, cost, stock)
        for pid, (name, cat, price, cost, stock) in enumerate(product_catalog, start=1)
    ]
    cur.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?, ?)", products)

    # Generate ~680 orders from 2024-01-01 to 2026-11-30 with upward trend
    statuses = ["completed"] * 78 + ["cancelled"] * 12 + ["refunded"] * 10
    payment_methods = ["Card", "Card", "UPI", "PayPal", "Bank Transfer"]
    order_start = date(2024, 1, 1)
    order_end = date(2026, 11, 30)
    total_days = (order_end - order_start).days

    orders = []
    order_items = []
    item_id = 1

    for oid in range(1, 681):
        # Skew slightly toward more recent dates to create an organic upward sales trend
        t = rng.random() ** 0.78
        odate = (order_start + timedelta(days=int(t * total_days))).isoformat()
        cid = rng.randint(1, 120)
        status = rng.choice(statuses)
        pm = rng.choice(payment_methods)
        shipping = 0.0 if rng.random() < 0.45 else rng.choice([7.99, 12.99, 19.99])

        n_items = rng.choices([1, 2, 3, 4], weights=[48, 32, 14, 6])[0]
        chosen_pids = rng.sample(range(1, len(products) + 1), k=n_items)

        subtotal = 0.0
        for pid in chosen_pids:
            qty = rng.choices([1, 2, 3], weights=[72, 20, 8])[0]
            uprice = products[pid - 1][3]
            disc = rng.choice([0.0, 0.0, 0.0, 0.05, 0.10, 0.15])
            line_total = round(qty * uprice * (1.0 - disc), 2)
            subtotal += line_total
            order_items.append((item_id, oid, pid, qty, uprice, disc))
            item_id += 1

        total_amount = round(subtotal + shipping, 2)
        orders.append((oid, cid, odate, status, pm, shipping, total_amount))

    cur.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?)", orders)
    cur.executemany("INSERT INTO order_items VALUES (?, ?, ?, ?, ?, ?)", order_items)

    reviews = []
    for rid in range(1, 321):
        pid = rng.randint(1, len(products))
        cid = rng.randint(1, 120)
        rating = rng.choices([1, 2, 3, 4, 5], weights=[5, 7, 15, 33, 40])[0]
        rdate = (date(2024, 2, 1) + timedelta(days=rng.randint(0, 1020))).isoformat()
        verified = 1 if rng.random() < 0.85 else 0
        reviews.append((rid, pid, cid, rating, rdate, verified))

    cur.executemany("INSERT INTO reviews VALUES (?, ?, ?, ?, ?, ?)", reviews)

    conn.commit()
    conn.close()
    return ECOMMERCE_PATH


def ensure_default_configs() -> None:
    """Create default glossary, corrections, and saved questions JSON files if missing."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    if not GLOSSARY_PATH.exists():
        default_glossary: dict[str, dict[str, Any]] = {
            "chinook": {
                "Revenue / Sales": "SUM(Invoice.Total) or SUM(InvoiceLine.UnitPrice * InvoiceLine.Quantity)",
                "Top Customer": "Customer ranked by total invoice spend (SUM(Invoice.Total) DESC)",
                "Active Customer": "Customer with at least 1 invoice in the dataset",
                "Average Order Value (AOV)": "AVG(Invoice.Total)",
                "Track Sales Revenue": "SUM(InvoiceLine.UnitPrice * InvoiceLine.Quantity)",
            },
            "ecommerce": {
                "Net Revenue": "SUM(orders.total_amount) WHERE orders.status = 'completed' (excludes cancelled and refunded orders)",
                "Gross Revenue": "SUM(orders.total_amount) across all orders regardless of status",
                "Product Revenue": "SUM(order_items.quantity * order_items.unit_price * (1 - order_items.discount_pct)) joined to orders WHERE orders.status = 'completed'",
                "Top Customer": "Customer ranked by net revenue (SUM(orders.total_amount) WHERE status = 'completed' DESC)",
                "Cancellation Rate": "COUNT(CASE WHEN status = 'cancelled' THEN 1 END) * 100.0 / COUNT(*)",
                "Profit Margin": "SUM((order_items.unit_price * (1 - order_items.discount_pct) - products.cost_price) * order_items.quantity) WHERE orders.status = 'completed'",
            },
        }
        GLOSSARY_PATH.write_text(json.dumps(default_glossary, indent=2), encoding="utf-8")

    if not CORRECTIONS_PATH.exists():
        CORRECTIONS_PATH.write_text(json.dumps([], indent=2), encoding="utf-8")

    if not SAVED_QUESTIONS_PATH.exists():
        default_saved = {
            "chinook": [
                {
                    "id": "ch_1",
                    "title": "Top 5 Countries by Revenue",
                    "question": "Which 5 countries generate the highest total invoice revenue?",
                    "cadence": "Weekly",
                },
                {
                    "id": "ch_2",
                    "title": "Revenue by Music Genre",
                    "question": "Show total track sales revenue by music genre, ranked highest to lowest.",
                    "cadence": "Monthly",
                },
                {
                    "id": "ch_3",
                    "title": "Top 10 Customers",
                    "question": "Who are our top 10 customers by total spending?",
                    "cadence": "Weekly",
                },
                {
                    "id": "ch_4",
                    "title": "Monthly Revenue Trend (2024)",
                    "question": "Show monthly invoice revenue trend for the year 2024.",
                    "cadence": "Daily",
                },
            ],
            "ecommerce": [
                {
                    "id": "ec_1",
                    "title": "Net Revenue by Region",
                    "question": "What is net revenue by customer region for completed orders?",
                    "cadence": "Weekly",
                },
                {
                    "id": "ec_2",
                    "title": "Monthly Net Revenue Trend (2025)",
                    "question": "Show monthly net revenue trend for 2025.",
                    "cadence": "Daily",
                },
                {
                    "id": "ec_3",
                    "title": "Top 8 Products by Revenue",
                    "question": "Which 8 products generated the highest product revenue?",
                    "cadence": "Weekly",
                },
                {
                    "id": "ec_4",
                    "title": "Order Status Breakdown",
                    "question": "How many orders and how much total amount are in each order status?",
                    "cadence": "Daily",
                },
            ],
        }
        SAVED_QUESTIONS_PATH.write_text(
            json.dumps(default_saved, indent=2), encoding="utf-8"
        )


def ensure_all() -> dict[str, Path]:
    """Initialize all bundled databases and config files."""
    ensure_default_configs()
    chinook = ensure_chinook()
    ecommerce = ensure_ecommerce()
    return {"chinook": chinook, "ecommerce": ecommerce}


if __name__ == "__main__":
    paths = ensure_all()
    for name, path in paths.items():
        print(f"[OK] {name}: {path} ({path.stat().st_size:,} bytes)")
