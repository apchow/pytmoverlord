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

---

## Architecture (4-Node LangGraph Pipeline)

```text
+------------------------------------------------------------------------------+
|                   PAYTM FOR BUSINESS — OVERLORD GRADIO UI                    |
|   [1-Click MSME Presets]  [PO/GRN/GST Uploads]  [Daily Soundbox QR Slider]   |
+--------------------------------------+---------------------------------------+
                                       |
                                       v
+------------------------------------------------------------------------------+
|                        LANGGRAPH 4-NODE STATE MACHINE                        |
|                                                                              |
|  [1. extract_docs]  --->  [2. reconcile_3way]  --->  [3. credit_underwrite]  |
|   Gemini API (if key)      SKU, Qty, Price,           APPROVED:              |
|   or Zero-Failure          GST & Total Match          - SHA-256 Trade Hash   |
|   Deterministic Parser                                - 25% Daily QR Cap     |
|                                                       - Rank 3 Partner NBFCs |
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

## Repository Structure

```text
paytm-overlord/
├── agent/
│   ├── __init__.py
│   ├── credit_engine.py       # SHA-256 Trade Hash, 25% QR Cap, 3-NBFC Ranking, Closed-Loop UTR
│   └── graph.py               # 4-node LangGraph StateGraph + Gemini/Fallback Parser + SQLite Ledger
├── data/
│   └── .gitkeep               # Runtime SQLite ledger created at data/overlord_ledger.db
├── samples/
│   ├── kirana_clean/          # ₹48,000 FMCG restock (100% 3-way match -> Instant NBFC offers)
│   └── electronics_mismatch/  # ₹1,20,000 SP Road accessories bill (18/20 received -> ₹12,000 blocked)
├── tests/
│   └── test_overlord.py       # Pytest verification suite
├── app.py                     # Paytm-themed Gradio UI
├── requirements.txt
├── .env.example
└── README.md
```

---

## Quickstart (Zero-Failure Demo Mode)

Works **out of the box with zero API keys** (automatically uses deterministic parsing), or add a `GEMINI_API_KEY` in `.env` for live Gemini 2.5 Flash extraction and underwriting commentary.

```bash
# 1. Create virtual environment & install dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. (Optional) Configure Gemini API key
cp .env.example .env
# Edit .env and set GEMINI_API_KEY=your_key

# 3. Run automated test suite
pytest -v

# 4. Launch the Paytm Overlord Gradio app
python3 app.py
```

Open **http://localhost:7860** in your browser.

---

## 60-Second Live Hackathon Demo Script

1. **Clean Match & Instant Credit (Kirana Restock):**
   - Click **"Load Kirana Clean Match (₹48,000)"**.
   - Show the **100% green 3-way audit table** across 4 FMCG SKUs and the **SHA-256 Verified Trade Hash**.
   - Drag the **"Merchant Daily Paytm QR / Soundbox Volume"** slider from `₹12,000/day` down to `₹6,000/day` and watch the 25% safe-cap guardrail dynamically re-rank the 3 partner NBFCs (*Poonawalla Fincorp*, *Credit Saison India*, *SMFG India Credit*) in real time.
   - Click **"Disburse Directly to Supplier via Paytm Credit"** to generate a live closed-loop **UTR** paid straight to `metrowholesale.blr@paytm` and logged to SQLite.
2. **Fraud Prevention (SP Road Electronics Short-Delivery):**
   - Click **"Load Electronics Overbill Fraud (₹1,20,000)"**.
   - Show Overlord catching **20 units invoiced vs. 18 units physically received on GRN**, immediately triggering **`CREDIT_BLOCKED`** and highlighting **₹12,000.00 Fraud Prevented** with a recommended GST Debit Note action.
3. **Underwriter Handoff:**
   - Click **"Export NBFC Underwriting Brief (.md)"** to download the complete audit + hash + UTR packet.

---

## Deploy Free on Hugging Face Spaces (2 Minutes)

1. Go to **https://huggingface.co/new-space**, name it `paytm-overlord`, and select **SDK: Docker (Blank)** + **CPU Basic (Free)**.
2. Upload all files from this folder (or `git push` to the Space repo).
3. *(Optional)* In **Space Settings → Variables and secrets**, add a **New secret**: `GEMINI_API_KEY`.
4. Wait ~90 seconds for the Docker build to finish—your live Neo-Brutalist app opens at `/` and Gradio at `/gradio`.
