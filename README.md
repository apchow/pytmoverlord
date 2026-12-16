---
title: Paytm Overlord
emoji: ⚡
colorFrom: yellow
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
---

<div align="center">

# ⚡ Paytm Overlord

### Trade-Verified, Just-in-Time Merchant Credit

*3-way trade reconciliation that turns verified supplier invoices into instant, closed-loop NBFC credit.*

![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-4--node-1C3C3C)
![Gradio](https://img.shields.io/badge/Gradio-UI-FF7C00)
![Docker](https://img.shields.io/badge/Docker-HF%20Spaces-2496ED?logo=docker&logoColor=white)
![Tests](https://img.shields.io/badge/pytest-7%20tests-0A9EDC?logo=pytest&logoColor=white)

**Paytm Fintech Hackathon, Bengaluru · Track 3: Credit, Grow the Book and the Segments**

[Overview](#-overview) · [Architecture](#-architecture) · [Impact](#-business-impact) · [Quickstart](#-quickstart) · [API](#-api) · [Demo](#-60-second-demo) · [Deploy](#-deploy-free)

</div>

---

## 💡 Overview

Paytm already sees a merchant's **B2C inflows** (QR and Soundbox settlements) but has no view of **B2B supplier payables**. Millions of kiranas and MSMEs end up on informal, high-cost distributor credit, and partner NBFCs carry the risk of invoice inflation and cash-out diversion.

**Overlord** is an autonomous underwriting layer for *Paytm for Business*:

| Step | What happens |
| :-: | :--- |
| 📦 | Stock arrives. Overlord verifies **PO + GRN/Challan + Supplier GST Invoice**. |
| 🚫 | Overbilled or short-delivered invoices are **blocked on the spot**. |
| ✅ | 100% verified trade becomes an **instant, asset-light NBFC credit offer**. |
| 🔁 | Funds go **directly to the supplier** and are repaid from daily Soundbox inflows. |

---

## 🏗 Architecture

4-node LangGraph pipeline:

```text
+------------------------------------------------------------------------------+
|                   PAYTM FOR BUSINESS - OVERLORD WEB UI                       |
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
|                                                       - Exact Rs. Fraud Saved|
|                                                              |               |
|                                                              v               |
|                                                     [4. log_ledger]          |
|                                                SQLite (overlord_ledger.db)   |
+--------------------------------------+---------------------------------------+
                                       |
               +-----------------------+-----------------------+
               v                                               v
+-------------------------------+               +------------------------------+
| CLOSED-LOOP DISBURSEMENT      |               | EXPORTABLE UNDERWRITING      |
| Direct-to-Supplier UPI/IMPS   |               | Markdown NBFC Audit Brief    |
| (Zero Cash-Out Diversion)     |               | (Hash + Line Audit + UTR)    |
| Auto-Repaid via Soundbox T+0  |               +------------------------------+
+-------------------------------+
```

---

## 📈 Business Impact

| Dimension | Traditional Unsecured Loan | Paytm Overlord |
| :--- | :--- | :--- |
| **Underwriting signal** | B2C QR inflows only, blind to B2B inventory | **B2C Soundbox inflows + 3-way verified B2B trade** |
| **End-use and fraud risk** | Cash to merchant; diversion and fake-invoice risk | **Closed-loop direct-to-supplier UPI/IMPS** + pre-disbursement short-delivery blocking |
| **Balance sheet and RBI fit** | Capital-heavy if on-book | **Asset-light, multi-lender neutral** (Poonawalla Fincorp, Credit Saison India, SMFG India Credit) |
| **Repayment** | Fixed monthly EMI stress | **Dynamic 25% safe cap** swept from daily Soundbox settlements |
| **New segment unlocked** | Thin-file kiranas often rejected | **15/30/45-day invoice credit** backed by a `SHA-256 Verified Trade Hash` |

---

## 🚀 Quickstart

Runs **out of the box with no API keys** (deterministic parser). Add `GEMINI_API_KEY` for live Gemini extraction and underwriting commentary.

```bash
# 1. Create a virtual environment and install dependencies
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2. (Optional) Configure the Gemini API key
cp .env.example .env             # then set GEMINI_API_KEY=your_key

# 3. Run the test suite
pytest -v

# 4. Launch the app
python3 app.py
```

Open **http://localhost:7860** (Gradio workbench at **/gradio**).

---

## 🔌 API

| Method | Endpoint | Purpose |
| :-: | :--- | :--- |
| `GET` | `/` | Single-page UI |
| `GET` | `/api/health` | Health check |
| `POST` | `/api/run-preset` | Run a bundled sample through the pipeline |
| `POST` | `/api/run-upload` | Run uploaded PO / GRN / GST invoice |
| `POST` | `/api/recalculate` | Re-rank NBFC offers for a new daily QR volume |
| `POST` | `/api/disburse` | Closed-loop disbursement, returns a UTR |
| `GET` | `/api/ledger` | SQLite ledger entries |
| `POST` | `/api/export-brief` | Downloadable Markdown NBFC underwriting brief |

---

## 🗂 Repository Structure

```text
.
├── agent/
│   ├── __init__.py
│   ├── credit_engine.py       # SHA-256 Trade Hash, 25% QR cap, NBFC ranking, closed-loop UTR
│   └── graph.py               # 4-node LangGraph, Gemini/fallback parsers, SQLite ledger
├── data/                      # Runtime SQLite ledger (data/overlord_ledger.db)
├── samples/
│   ├── kirana_clean/          # Rs. 48,000 FMCG restock, 100% match, instant NBFC offers
│   └── electronics_mismatch/  # Rs. 1,20,000 accessories bill, 18/20 received, Rs. 12,000 blocked
├── static/
│   └── index.html             # Single-page UI wired to the API
├── tests/
│   └── test_overlord.py       # 7 pytest tests
├── app.py                     # FastAPI + mounted Gradio app
├── Dockerfile                 # HF Spaces compatible (non-root UID 1000, port 7860)
├── pytest.ini
├── requirements.txt
├── .env.example
└── README.md
```

---

## 🎬 60-Second Demo

1. **Clean match and instant credit (Kirana restock)**
   - Load **Kirana Clean Match (₹48,000)** to see the green 3-way audit across 4 FMCG SKUs and the **SHA-256 Verified Trade Hash**.
   - Drag the **Daily Paytm QR / Soundbox Volume** slider from `₹12,000` down to `₹6,000` and watch the 25% cap re-rank the 3 NBFCs live.
   - **Disburse Directly to Supplier** to generate a closed-loop **UTR** paid to `metrowholesale.blr@paytm` and logged to SQLite.
2. **Fraud prevention (SP Road electronics short-delivery)**
   - Load **Electronics Overbill Fraud (₹1,20,000)**: 20 units invoiced vs 18 received triggers **`CREDIT_BLOCKED`** and **₹12,000 Fraud Prevented**, with a suggested GST Debit Note.
3. **Underwriter handoff**
   - **Export NBFC Underwriting Brief (.md)** downloads the audit, hash and UTR packet.

---

## ☁️ Deploy Free

On **Hugging Face Spaces** (about 2 minutes):

1. Go to https://huggingface.co/new-space, name it `paytm-overlord`, choose **SDK: Docker (Blank)** and **CPU Basic (Free)**.
2. Upload this repo's files (or `git push` to the Space repo).
3. *(Optional)* Add a secret `GEMINI_API_KEY` under **Settings → Variables and secrets**.
4. After the ~90 s Docker build, the app is live at `/` and Gradio at `/gradio`.

Or locally with Docker:

```bash
docker build -t paytm-overlord .
docker run -p 7860:7860 paytm-overlord
```
