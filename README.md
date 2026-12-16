---
title: Paytm Overlord
emoji: ⚡
colorFrom: yellow
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
---

# Paytm Overlord — Trade-Verified Just-in-Time Merchant Credit

> **Paytm Fintech Hackathon (Bengaluru) · Track 3: Credit — Grow the Book and the Segments**

Paytm already sees a merchant's **B2C inflows** (QR & Soundbox settlements), but has zero visibility into **B2B supplier payables**—leaving millions of Indian kiranas and MSMEs stuck with informal high-cost distributor credit while exposing partner NBFCs to invoice inflation and cash-out diversion risk.

**Paytm Overlord** is an autonomous **3-way trade reconciliation & just-in-time working-capital underwriting layer** built for *Paytm for Business*. When stock arrives, Overlord verifies the **Purchase Order (PO) + Goods Receipt Note (GRN/Challan) + Supplier GST Invoice**, blocks overbilled invoices on the spot, and turns 100% verified trade into an instant, asset-light, closed-loop NBFC credit disbursement repaid automatically from daily Paytm Soundbox inflows.

**Live surfaces**

| Path | What it is |
| :--- | :--- |
| `/` | Flagship Neo-Brutalist single-page UI (`static/index.html`) — presets, uploads, QR slider, disbursement, ledger, export |
| `/gradio` | Secondary Gradio workbench for the same pipeline |
| `/docs` | Auto-generated OpenAPI docs for every endpoint below |

---

## Architecture

```text
+------------------------------------------------------------------------------+
|              PAYTM FOR BUSINESS — OVERLORD UI (FastAPI, port 7860)           |
|   /                -> Neo-Brutalist UI: presets, PO/GRN/GST upload,          |
|                        Daily Soundbox QR slider, disburse, ledger, export    |
|   /gradio          -> Gradio workbench (preset runs + Markdown brief)        |
|   /api/*           -> JSON endpoints used by both frontends                  |
+--------------------------------------+---------------------------------------+
                                       |
                                       v
+------------------------------------------------------------------------------+
|                        LANGGRAPH 4-NODE STATE MACHINE                        |
|                                                                              |
|  [1. extract_docs]  --->  [2. reconcile_3way]  --->  [3. credit_underwrite]  |
|   Gemini 2.5 Flash         SKU, Qty, Price,           APPROVED:              |
|   (if GEMINI_API_KEY)      GST & Total Match          - SHA-256 Trade Hash   |
|   or deterministic                                    - 25% Daily QR Cap     |
|   fallback parser                                     - Rank 3 Partner NBFCs |
|                                                       FLAGGED:               |
|                                                       - CREDIT_BLOCKED       |
|                                                       - Exact ₹ Fraud Saved  |
|                                                              |               |
|                                                              v               |
|                                                     [4. log_ledger]          |
|                                                SQLite (overlord_ledger.db)   |
+--------------------------------------+---------------------------------------+
                                       |
               +-----------------------+-----------------------+
               |                                               |
               v                                               v
+-------------------------------+               +------------------------------+
| CLOSED-LOOP DISBURSEMENT      |               | EXPORTABLE UNDERWRITING      |
| Direct-to-Supplier UPI/IMPS   |               | Markdown NBFC Audit Brief    |
| (Zero Cash-Out Diversion)     |               | (Hash + Line Audit + UTR)    |
| Auto-Repaid via Soundbox T+0  |               +------------------------------+
+-------------------------------+
```

### The four nodes

1. **`extract_docs`** — normalises PO, GRN/Challan and GST Invoice from JSON dicts, JSON/TXT strings, or file paths. Uses Gemini (`gemini-2.5-flash`, `google-genai`) when `GEMINI_API_KEY` is set, otherwise falls back to a deterministic JSON / `key: value` + `ITEM: SKU | Desc | Qty | Price | GST%` parser. The pipeline never fails because of a missing or broken API key.
2. **`reconcile_3way`** — per-SKU comparison of ordered qty, received qty, invoiced qty, PO vs invoice unit price, GST rate, and GST arithmetic (₹1.00 CGST Sec 170 rounding tolerance). Verified payable quantity is `min(PO qty, GRN qty)`. Also sanity-checks the invoice header grand total against the line-item sum. Emits `APPROVED` or `FLAGGED` with exact INR variance per line.
3. **`credit_underwrite`** — on `APPROVED`, generates the **SHA-256 Verified Trade Hash** over the canonical (sorted-key) JSON of all three documents and ranks the three partner NBFC offers. On `FLAGGED`, returns `CREDIT_BLOCKED` plus a fraud-savings report and a recommended GST Debit Note action.
4. **`log_ledger`** — appends the audit, decision, hash and top offer to SQLite; the disbursement UTR is written back to the same row.

### Credit mechanics

| Rule | Implementation |
| :--- | :--- |
| Safe daily repayment cap | `25% × average daily Paytm QR/Soundbox volume` (`SAFE_DAILY_DEDUCTION_RATIO = 0.25`) |
| Per-offer cost | `interest = P × APR × tenure/365`, `fee = P × processing_fee%`, `daily deduction = (P + interest + fee) / tenure` |
| Ranking | affordable first (`daily deduction ≤ cap`) → lowest total cost of credit → shortest tenure |
| Max safely fundable principal | computed on the longest (45-day) tenure product |

Partner NBFCs (RBI multi-lender neutral, asset-light):

| Partner | Product | Tenure | APR | Fee |
| :--- | :--- | ---: | ---: | ---: |
| Poonawalla Fincorp | Express Stock-In Credit | 15 days | 14.5% | 0.75% |
| Credit Saison India | Merchant Working Capital | 30 days | 15.5% | 1.00% |
| SMFG India Credit | Flexi Inventory Line | 45 days | 16.5% | 1.25% |

---

## Business Impact for Paytm (Track 3 Judges)

| Dimension | Traditional Unsecured Merchant Loan | Paytm Overlord (Trade-Verified Credit) |
| :--- | :--- | :--- |
| **Underwriting Signal** | Only B2C QR inflows (blind to B2B inventory) | **B2C Soundbox inflows + 3-Way Verified B2B Trade** |
| **End-Use & Fraud Risk** | Cash disbursed to merchant; high diversion & fake-invoice risk | **Closed-loop direct-to-supplier UPI/IMPS** + pre-disbursement short-delivery blocking |
| **Balance Sheet & RBI Fit** | Capital-heavy if on-book | **100% Asset-Light & RBI Multi-Lender Neutral** (Poonawalla Fincorp, Credit Saison India, SMFG India Credit) |
| **Repayment Discipline** | Fixed monthly EMI stress | **Dynamic 25% Safe Cap** swept automatically from daily Paytm Soundbox settlements |
| **New Credit Segment Unlocked** | Thin-file kiranas & micro-retailers often rejected | **Just-in-time 15/30/45-day invoice credit** backed by cryptographic `SHA-256 Verified Trade Hash` |

---

## API Reference

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/` | Neo-Brutalist UI |
| `GET` | `/api/health` | Engine status: Gemini vs deterministic fallback, safe-cap ratio |
| `POST` | `/api/run-preset` | `{preset: "kirana" \| "electronics", daily_qr_volume}` → full pipeline state |
| `POST` | `/api/run-upload` | multipart `po_file`, `grn_file`, `invoice_file` (UTF-8 JSON/TXT) + `daily_qr_volume` |
| `POST` | `/api/recalculate` | `{verified_amount, daily_qr_volume}` → re-rank offers against the 25% cap |
| `POST` | `/api/disburse` | Closed-loop direct-to-supplier disbursement; writes UTR back to the ledger row |
| `GET` | `/api/ledger?limit=10` | Recent audit/underwriting ledger entries |
| `POST` | `/api/export-brief` | `{state, disbursement}` → downloadable Markdown NBFC underwriting brief |

---

## Repository Structure

```text
.
├── agent/
│   ├── __init__.py              # Public API of the credit + graph package
│   ├── credit_engine.py         # SHA-256 trade hash, 25% QR cap, NBFC ranking, closed-loop UTR
│   └── graph.py                 # 4-node LangGraph, Gemini/fallback parsers, SQLite ledger, MD brief
├── samples/
│   ├── kirana_clean/            # ₹48,000 FMCG restock → 100% 3-way match → NBFC offers
│   └── electronics_mismatch/    # ₹1,20,000 accessories bill, 18/20 received → ₹12,000 blocked
├── static/
│   └── index.html               # Neo-Brutalist single-page UI wired to the API
├── tests/
│   └── test_overlord.py         # 7 pytest tests: engine math + full web API button flows
├── app.py                       # FastAPI + mounted Gradio app (`app:app`)
├── Dockerfile                   # HF Spaces compatible (non-root UID 1000, port 7860)
├── .env.example                 # Optional GEMINI_API_KEY and OVERLORD_DB_PATH
├── pytest.ini                   # pythonpath = ., testpaths = tests
├── requirements.txt
└── README.md
```

The SQLite ledger is created on first run at `OVERLORD_DB_PATH` (default `data/overlord_ledger.db`).

---

## Quickstart

Runs **out of the box with zero API keys** — the deterministic parser is the default. Add a `GEMINI_API_KEY` only if you want live Gemini extraction and underwriting commentary.

```bash
# 1. Create a virtual environment and install dependencies
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2. (Optional) Enable Gemini extraction
cp .env.example .env               # then set GEMINI_API_KEY in .env
# or: export GEMINI_API_KEY="your_key"   (Windows: $env:GEMINI_API_KEY="your_key")

# 3. Run the test suite
pytest -v

# 4. Launch the app
python3 app.py
```

Open **http://localhost:7860** for the main UI, **/gradio** for the Gradio workbench, **/docs** for the API.

| Env var | Default | Meaning |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | *(unset)* | Enables Gemini 2.5 Flash extraction + audit commentary |
| `OVERLORD_DB_PATH` | `data/overlord_ledger.db` | SQLite ledger location |
| `PORT` | `7860` | HTTP port |

### Docker

```bash
docker build -t paytm-overlord .
docker run -p 7860:7860 paytm-overlord
```

---

## 60-Second Live Demo Script

1. **Clean match → instant credit (Kirana restock):**
   - Click **"Try Kirana ₹48K Match"**.
   - Show the **100% green 3-way audit table** across the 4 FMCG SKUs and the **SHA-256 Verified Trade Hash**.
   - Drag the **Daily Paytm QR / Soundbox volume** slider from `₹15,000/day` down to `₹6,000/day` and watch the 25% safe-cap guardrail re-rank the three NBFCs in real time (at `₹6,000/day` only the 45-day SMFG line stays affordable).
   - Click **"Disburse directly to supplier"** to generate a live closed-loop **UTR** (`PTMOVL…`) paid straight to the supplier's UPI and persisted to the SQLite ledger.
2. **Fraud prevention (electronics short delivery):**
   - Click **"Test ₹12K Fraud Block"**.
   - Show Overlord catching **20 units invoiced vs 18 units physically received on the GRN**, triggering **`CREDIT_BLOCKED`** and **₹12,000.00 fraud prevented**, with a GST Debit Note recommendation.
3. **Underwriter handoff:**
   - Click **"Export NBFC Underwriting Brief"** to download the full audit + hash + UTR packet as Markdown.

---

## Sample Datasets

| Preset | Invoiced | Verified | Outcome |
| :--- | ---: | ---: | :--- |
| `kirana_clean` | ₹48,000 | ₹48,000 | `APPROVED` → `CREDIT_OFFERS_READY`, 3 NBFC offers |
| `electronics_mismatch` | ₹1,20,000 | ₹1,08,000 | `FLAGGED` → `CREDIT_BLOCKED`, ₹12,000 overbill prevented |

Both are synthetic documents shaped like real PO / GRN / GST invoice packets — no merchant data is included.

---

## Tests

`pytest -v` covers the engine and the full UI surface:

- Clean kirana match → approval, 64-char trade hash, 3 offers.
- Electronics short delivery → `CREDIT_BLOCKED`, ₹12,000 prevented, 20 vs 18 unit variance.
- Trade hash determinism and single-field tamper sensitivity.
- 25% safe-cap math and NBFC ranking at `₹20,000/day` vs `₹6,000/day` QR volume.
- SQLite ledger insert + UTR write-back + Markdown brief generation.
- Plain-text (`.txt`) document ingestion.
- End-to-end FastAPI flows for every button: `/`, `/api/health`, `/api/run-preset`, `/api/run-upload`, `/api/recalculate`, `/api/disburse`, `/api/ledger`, `/api/export-brief`.

---

## Deploy Free on Hugging Face Spaces (2 Minutes)

1. Go to **https://huggingface.co/new-space**, name it `paytm-overlord`, and select **SDK: Docker (Blank)** + **CPU Basic (Free)**.
2. Upload this repository's contents (or `git push` to the Space repo). The `Dockerfile` and the YAML header of this README are already Space-ready.
3. *(Optional)* In **Space Settings → Variables and secrets**, add a **New secret**: `GEMINI_API_KEY`.
4. Wait ~90 seconds for the Docker build — the Neo-Brutalist UI opens at `/` and Gradio at `/gradio`.

---

## Scope & Disclaimers

- Disbursements, UTRs and NBFC offers are **simulated**; no live Paytm, UPI or NBFC API is called.
- Gemini is used only for document extraction and audit commentary; all credit decisions are deterministic and reproducible.
- Sample documents are synthetic and do not contain real merchant or supplier data.
