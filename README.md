# 🔍 Queryosity — Self-Verifying, Context-Aware AI Data Analyst

**Queryosity** (*curiosity + query*) turns plain-English business questions into **safe, read-only SQL**, explains the answer with math-verified insights, selects the right Plotly visualization, flags source data-quality issues, and computes a deterministic **0–100 Trust Score** on every result.

---

## ✨ Key Capabilities

1. **Zero-Setup Business Glossary & Clarification Gate**
   - Ships with an editable business glossary (`data/glossary.json`) and one-click **Auto-Draft Glossary** for uploaded `.db` files.
   - Asks clarifying questions when business intent is ambiguous instead of silently guessing, and refuses out-of-scope questions honestly.
   - Every answer lists its **assumptions** with an inline **`Change`** button that updates the glossary and re-runs.

2. **3-Layer Defense-in-Depth Read-Only Security**
   - **Layer 1 (Intent Gate):** Deterministic pre-LLM check rejects write/DDL/injection requests before calling the model.
   - **Layer 2 (`sqlglot` AST Static Validator):** Parses SQL into an Abstract Syntax Tree, enforces a single `SELECT` / `WITH...SELECT` statement, blocks `INSERT`/`UPDATE`/`DELETE`/`DROP`/`ALTER`/`CREATE`/`ATTACH`/`PRAGMA`, verifies every table and column against the live schema, and injects/clamps `LIMIT 500`.
   - **Layer 3 (SQLite Execution Sandbox):** Connects via read-only URI (`?mode=ro`), enables `PRAGMA query_only = ON`, registers a strict `set_authorizer` callback, enforces a **5-second progress-handler timeout**, and optionally masks PII columns (`email`, `phone`, `address`).

3. **Post-Execution Intelligence & Deterministic Trust Score (0–100)**
   - **Data Quality Radar:** Flags `NULL` values, inconsistent category casing (e.g., `"India"` vs. `"india"`), unexpected negatives, and row truncation.
   - **Math-Grounded Insights:** Computes exact totals, shares, ratios, and period deltas in Pandas before displaying text—no hallucinated arithmetic.
   - **Deterministic Auto-Charting:** Selects KPI Card, Line/Area, Bar/Horizontal Bar, Donut, Scatter, or Table based on result column types and cardinality.
   - **Optional Dual-Query Cross-Check:** Runs a second independent SQL formulation and verifies result-set equivalence (`✓ Cross-check passed` vs. `⚠ Interpretations disagree`).

4. **Built-In Datasets & Dynamic `.db` Upload**
   - **Online Shop (2024–2026):** Generated relational store (`customers`, `products`, `orders`, `order_items`, `reviews`) with order statuses (`completed`, `cancelled`, `refunded`) and realistic data-quality quirks.
   - **Music Store (Chinook):** Classic 11-table relational benchmark dataset.
   - **Custom Upload:** Upload any `.db` / `.sqlite` file from the sidebar for instant dynamic schema discovery.

5. **30-Question A/B Benchmark, Audit Trail & Bonus Features**
   - Live **Audit Trail** rail (`logs/audit.db`) + one-click **Attack Sandbox** tests.
   - **30-Question Benchmark (`eval/test_suite.json`):** Compares *Baseline* vs. *Full Queryosity* using execution result equivalence across 25 analytical queries + 5 adversarial safety/refusal prompts.
   - **Bonus:** Learned Corrections Memory (`👍/👎`), Saved Questions Library, CSV Export, and Simulated Scheduled Report Digests.

---

## 🛠️ Quick Start (Local)

```bash
# 1. Create virtual environment and install dependencies
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
# source .venv/bin/activate

pip install -r requirements.txt

# 2. Configure API key
cp .env.example .env
# Edit .env and add your free GROQ_API_KEY (from https://console.groq.com)
# (Or select Gemini / local Ollama inside the sidebar)

# 3. Initialize databases (Chinook + Online Shop)
python -m data.setup_databases

# 4. Run guardrail & pipeline unit tests
pytest -v

# 5. Launch Queryosity
streamlit run app.py
```

---

## 🚀 Deploy Live (GitHub + Streamlit Community Cloud — Free)

1. Push this repository to GitHub (`.env` and `logs/audit.db` are gitignored).
2. Go to [share.streamlit.io](https://share.streamlit.io), select your repository, and set the main file path to `app.py`.
3. Under **App Settings → Secrets**, add:
   ```toml
   LLM_PROVIDER = "groq"
   GROQ_API_KEY = "gsk_..."
   GROQ_MODEL = "openai/gpt-oss-120b"
   ```
4. Click **Deploy**.

---

## 📊 Running the 30-Question Benchmark via CLI

```bash
python -m eval.benchmark --mode both --delay 1.0
```

---

## 📄 Copyright

© 2026 **Prayag Maru**. Built originally as **Queryosity** (*Clarity behind every query.*).

