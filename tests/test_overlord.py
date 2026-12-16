"""
Pytest verification suite for Paytm Overlord (Track 3: Credit).

Verifies:
1. Clean match approval on Kirana ₹48,000 wholesale restock dataset.
2. Mismatch blocking & exact ₹12,000 fraud prevention on Electronics ₹1,20,000 dataset.
3. Deterministic SHA-256 Verified Trade Hash generation & tamper sensitivity.
4. Daily Paytm Soundbox 25% safe-cap repayment math and NBFC offer ranking.
5. Closed-loop direct-to-supplier disbursement UTR generation & SQLite ledger persistence.
6. Plain-text (.txt) document ingestion in Zero-Failure Demo Mode.
7. Full end-to-end FastAPI web app & button workflows (/, /api/health, /api/run-preset,
   /api/run-upload, /api/recalculate, /api/disburse, /api/ledger, /api/export-brief).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent.credit_engine import (
    generate_verified_trade_hash,
    rank_nbfc_offers,
    simulate_closed_loop_disbursement,
)
from agent.graph import (
    generate_underwriting_brief_markdown,
    get_recent_ledger_entries,
    record_disbursement_in_ledger,
    run_overlord_pipeline,
)
from app import create_fastapi_app

ROOT_DIR = Path(__file__).resolve().parent.parent
KIRANA_DIR = ROOT_DIR / "samples" / "kirana_clean"
ELECTRONICS_DIR = ROOT_DIR / "samples" / "electronics_mismatch"


def test_kirana_clean_match_approval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """₹48,000 Kirana FMCG restock should achieve 100% 3-way match and unlock NBFC offers."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    db_file = str(tmp_path / "test_ledger.db")

    result = run_overlord_pipeline(
        po_input=KIRANA_DIR / "po.json",
        grn_input=KIRANA_DIR / "grn.json",
        invoice_input=KIRANA_DIR / "gst_invoice.json",
        daily_qr_volume=15000.0,
        db_path=db_file,
    )

    assert result["extraction_mode"] == "deterministic_fallback"
    assert result["reconciliation_status"] == "APPROVED"
    assert result["credit_decision"] == "CREDIT_OFFERS_READY"
    assert result["invoiced_amount"] == 48000.00
    assert result["verified_amount"] == 48000.00
    assert result["fraud_prevented_amount"] == 0.00
    assert len(result["discrepancies"]) == 0
    assert all(row["status"] == "MATCHED" for row in result["line_audit"])
    assert result["verified_trade_hash"] is not None
    assert len(result["verified_trade_hash"]) == 64
    assert result["nbfc_result"] is not None
    assert len(result["nbfc_result"]["offers"]) == 3


def test_electronics_mismatch_blocks_credit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """₹1,20,000 Electronics bill with 18/20 units received must block credit & prevent ₹12,000 overbill."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    db_file = str(tmp_path / "test_ledger.db")

    result = run_overlord_pipeline(
        po_input=ELECTRONICS_DIR / "po.json",
        grn_input=ELECTRONICS_DIR / "grn.json",
        invoice_input=ELECTRONICS_DIR / "gst_invoice.json",
        daily_qr_volume=25000.0,
        db_path=db_file,
    )

    assert result["reconciliation_status"] == "FLAGGED"
    assert result["credit_decision"] == "CREDIT_BLOCKED"
    assert result["invoiced_amount"] == 120000.00
    assert result["verified_amount"] == 108000.00
    assert result["fraud_prevented_amount"] == 12000.00
    assert result["verified_trade_hash"] is None
    assert result["nbfc_result"] is None
    assert result["fraud_savings_report"] is not None
    assert result["fraud_savings_report"]["fraud_prevented_amount"] == 12000.00
    assert len(result["discrepancies"]) == 1
    assert result["discrepancies"][0]["grn_qty"] == 18
    assert result["discrepancies"][0]["inv_qty"] == 20


def test_verified_trade_hash_deterministic_and_tamper_evident() -> None:
    """SHA-256 Verified Trade Hash must be deterministic and change on any single-field tamper."""
    po = json.loads((KIRANA_DIR / "po.json").read_text(encoding="utf-8"))
    grn = json.loads((KIRANA_DIR / "grn.json").read_text(encoding="utf-8"))
    inv = json.loads((KIRANA_DIR / "gst_invoice.json").read_text(encoding="utf-8"))

    hash_a = generate_verified_trade_hash(po, grn, inv)
    hash_b = generate_verified_trade_hash(po, grn, inv)
    assert hash_a == hash_b
    assert len(hash_a) == 64

    tampered_inv = json.loads((KIRANA_DIR / "gst_invoice.json").read_text(encoding="utf-8"))
    tampered_inv["grand_total"] = 48001.00
    hash_tampered = generate_verified_trade_hash(po, grn, tampered_inv)
    assert hash_tampered != hash_a


def test_daily_soundbox_repayment_math_and_ranking() -> None:
    """Safe daily cap must equal 25% of QR volume and rank affordable lowest-cost NBFC first."""
    high_qr = rank_nbfc_offers(verified_amount=48000.0, daily_qr_volume=20000.0)
    assert high_qr["safe_daily_deduction_cap"] == 5000.00
    assert high_qr["eligible_offer_count"] == 3
    assert high_qr["offers"][0]["lender_name"] == "Poonawalla Fincorp"
    assert high_qr["offers"][0]["recommended"] is True

    top = high_qr["offers"][0]
    expected_interest = round(48000.0 * 0.145 * (15 / 365.0), 2)
    expected_fee = round(48000.0 * 0.0075, 2)
    expected_total = round(48000.0 + expected_interest + expected_fee, 2)
    expected_daily = round(expected_total / 15, 2)
    assert top["interest_amount"] == expected_interest
    assert top["processing_fee"] == expected_fee
    assert top["total_repayable"] == expected_total
    assert top["daily_soundbox_deduction"] == expected_daily

    tight_qr = rank_nbfc_offers(verified_amount=48000.0, daily_qr_volume=6000.0)
    assert tight_qr["safe_daily_deduction_cap"] == 1500.00
    assert tight_qr["eligible_offer_count"] == 1
    assert tight_qr["offers"][0]["lender_name"] == "SMFG India Credit"
    assert tight_qr["offers"][0]["within_safe_cap"] is True
    assert tight_qr["offers"][1]["within_safe_cap"] is False


def test_sqlite_ledger_logging_and_closed_loop_disbursement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SQLite ledger must persist audit runs and update with closed-loop UTR on disbursement."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    db_file = str(tmp_path / "overlord_test.db")

    result = run_overlord_pipeline(
        po_input=KIRANA_DIR / "po.json",
        grn_input=KIRANA_DIR / "grn.json",
        invoice_input=KIRANA_DIR / "gst_invoice.json",
        daily_qr_volume=12000.0,
        db_path=db_file,
    )
    record_id = result["ledger_record_id"]
    assert isinstance(record_id, int) and record_id >= 1

    top_offer = result["nbfc_result"]["offers"][0]
    receipt = simulate_closed_loop_disbursement(
        verified_trade_hash=result["verified_trade_hash"],
        selected_offer=top_offer,
        supplier_info=result["invoice_doc"]["supplier"],
        merchant_info=result["po_doc"]["merchant"],
    )
    assert receipt["status"] == "DISBURSED_CLOSED_LOOP"
    assert receipt["utr_id"].startswith("PTMOVL")

    record_disbursement_in_ledger(record_id, receipt, db_path=db_file)

    entries = get_recent_ledger_entries(db_path=db_file, limit=5)
    assert len(entries) == 1
    assert entries[0]["disbursement_utr"] == receipt["utr_id"]

    with sqlite3.connect(db_file) as conn:
        count = conn.execute("SELECT COUNT(*) FROM overlord_ledger").fetchone()[0]
    assert count == 1

    brief = generate_underwriting_brief_markdown(result, disbursement=receipt)
    assert result["verified_trade_hash"] in brief
    assert receipt["utr_id"] in brief


def test_plain_txt_document_parsing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Deterministic parser must support plain-text PO/GRN/Invoice inputs cleanly."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    db_file = str(tmp_path / "txt_test.db")

    po_txt = """
    doc_number: PO-TXT-101
    merchant_name: Bangalore Spice Mart
    supplier_name: Karnataka Agro Traders
    supplier_upi: agrotraders@paytm
    ITEM: SKU-RICE-25K | Sona Masoori 25kg | 10 | 1200 | 5
    """
    grn_txt = """
    doc_number: GRN-TXT-101
    ITEM: SKU-RICE-25K | Sona Masoori 25kg | 10
    """
    inv_txt = """
    doc_number: INV-TXT-101
    supplier_name: Karnataka Agro Traders
    supplier_upi: agrotraders@paytm
    ITEM: SKU-RICE-25K | Sona Masoori 25kg | 10 | 1200 | 5
    """

    res = run_overlord_pipeline(
        po_input=po_txt,
        grn_input=grn_txt,
        invoice_input=inv_txt,
        daily_qr_volume=10000.0,
        db_path=db_file,
    )
    assert res["reconciliation_status"] == "APPROVED"
    assert res["verified_amount"] == 12600.00


def test_end_to_end_web_api_all_buttons(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify every frontend button's backing FastAPI endpoint works end-to-end."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("OVERLORD_DB_PATH", str(tmp_path / "e2e_ledger.db"))

    client = TestClient(create_fastapi_app())

    # 1. Index HTML & Health
    r_idx = client.get("/")
    assert r_idx.status_code == 200
    assert "PAYTM OVERLORD" in r_idx.text

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    # 2. Kirana Preset Button
    r_k = client.post("/api/run-preset", json={"preset": "kirana", "daily_qr_volume": 15000})
    assert r_k.status_code == 200
    k_data = r_k.json()
    assert k_data["reconciliation_status"] == "APPROVED"
    assert k_data["verified_amount"] == 48000.0

    # 3. Slider Recalculate
    r_recalc = client.post("/api/recalculate", json={"verified_amount": 48000.0, "daily_qr_volume": 6000.0})
    assert r_recalc.status_code == 200
    assert r_recalc.json()["eligible_offer_count"] == 1

    # 4. Disburse Button -> Closed-Loop UTR + SQLite Update
    r_disb = client.post(
        "/api/disburse",
        json={
            "ledger_record_id": k_data["ledger_record_id"],
            "verified_trade_hash": k_data["verified_trade_hash"],
            "selected_lender_id": "NBFC-POONAWALLA",
            "verified_amount": 48000.0,
            "daily_qr_volume": 15000.0,
            "supplier": k_data["invoice_doc"]["supplier"],
            "merchant": k_data["po_doc"]["merchant"],
        },
    )
    assert r_disb.status_code == 200
    receipt = r_disb.json()
    assert receipt["utr_id"].startswith("PTMOVL")

    # 5. Electronics Fraud Preset Button
    r_e = client.post("/api/run-preset", json={"preset": "electronics", "daily_qr_volume": 25000})
    assert r_e.status_code == 200
    assert r_e.json()["fraud_prevented_amount"] == 12000.0

    # 6. Custom File Upload Button
    r_up = client.post(
        "/api/run-upload",
        data={"daily_qr_volume": "12000"},
        files={
            "po_file": ("po.json", (KIRANA_DIR / "po.json").read_bytes(), "application/json"),
            "grn_file": ("grn.json", (KIRANA_DIR / "grn.json").read_bytes(), "application/json"),
            "invoice_file": ("inv.json", (KIRANA_DIR / "gst_invoice.json").read_bytes(), "application/json"),
        },
    )
    assert r_up.status_code == 200
    assert r_up.json()["reconciliation_status"] == "APPROVED"

    # 7. Ledger Feed & Export Brief Button
    r_led = client.get("/api/ledger")
    assert r_led.status_code == 200
    assert len(r_led.json()) == 3

    r_exp = client.post("/api/export-brief", json={"state": k_data, "disbursement": receipt})
    assert r_exp.status_code == 200
    assert receipt["utr_id"] in r_exp.text


def test_pilot_metrics_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("OVERLORD_DB_PATH", str(tmp_path / "pilot.db"))
    client = TestClient(create_fastapi_app())
    client.post("/api/run-preset", json={"preset": "kirana", "daily_qr_volume": 15000})
    client.post("/api/run-preset", json={"preset": "electronics", "daily_qr_volume": 15000})
    m = client.get("/api/pilot-metrics").json()
    assert m["invoices_audited"] == 2
    assert m["invoices_blocked"] == 1
    assert m["fraud_prevented_inr"] == 12000.0
