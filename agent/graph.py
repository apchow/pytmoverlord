"""
Paytm Overlord — Autonomous 3-Way Trade Reconciliation & Credit Underwriting Graph.

LangGraph 4-node state machine:
  1. extract_docs      -> Parses PO, GRN/Challan, and Supplier GST Invoice (JSON, TXT, or files).
                          Uses Gemini (google-genai) when GEMINI_API_KEY is configured,
                          with seamless Zero-Failure fallback to deterministic parsing.
  2. reconcile_3way    -> Line-item comparison of SKU, quantity, unit price, GST, and totals.
                          Outputs APPROVED or FLAGGED with exact INR discrepancy breakdown.
  3. credit_underwrite -> Generates SHA-256 Verified Trade Hash & ranks partner NBFC offers
                          if APPROVED, or returns CREDIT_BLOCKED with fraud-savings report.
  4. log_ledger        -> Persists audit + credit decision to SQLite (data/overlord_ledger.db).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, TypedDict

from dotenv import load_dotenv
from langgraph.graph import END, START, StateGraph

from agent.credit_engine import (
    generate_verified_trade_hash,
    rank_nbfc_offers,
)

load_dotenv()

IST = timezone(timedelta(hours=5, minutes=30))
# Vercel's filesystem is read-only except /tmp (ledger is ephemeral there).
DEFAULT_DB_PATH = os.getenv(
    "OVERLORD_DB_PATH",
    "/tmp/overlord_ledger.db" if os.getenv("VERCEL") else "data/overlord_ledger.db",
)
PRICE_TOLERANCE_INR = 1.00  # CGST Sec 170 rounding tolerance


class OverlordState(TypedDict, total=False):
    # Inputs
    po_input: Any
    grn_input: Any
    invoice_input: Any
    daily_qr_volume: float
    db_path: str

    # Node 1: extract_docs
    po_doc: dict[str, Any]
    grn_doc: dict[str, Any]
    invoice_doc: dict[str, Any]
    extraction_mode: str

    # Node 2: reconcile_3way
    reconciliation_status: str  # "APPROVED" | "FLAGGED"
    line_audit: list[dict[str, Any]]
    discrepancies: list[dict[str, Any]]
    invoiced_amount: float
    verified_amount: float
    fraud_prevented_amount: float
    audit_summary: str

    # Node 3: credit_underwrite
    credit_decision: str  # "CREDIT_OFFERS_READY" | "CREDIT_BLOCKED"
    verified_trade_hash: str | None
    nbfc_result: dict[str, Any] | None
    fraud_savings_report: dict[str, Any] | None

    # Node 4: log_ledger
    ledger_record_id: int


def _get_gemini_api_key() -> str | None:
    key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not key or key.lower().startswith("your_"):
        return None
    return key


def _read_raw_input(doc_input: Any) -> tuple[str | None, dict[str, Any] | None]:
    """Accept a dict, Path/file path string, or raw JSON/TXT content."""
    if isinstance(doc_input, dict):
        return None, doc_input
    if isinstance(doc_input, Path):
        return doc_input.read_text(encoding="utf-8"), None
    if isinstance(doc_input, str):
        stripped = doc_input.strip()
        # Check if it's an existing file path
        if len(stripped) < 512 and "\n" not in stripped and os.path.isfile(stripped):
            return Path(stripped).read_text(encoding="utf-8"), None
        return stripped, None
    raise ValueError(f"Unsupported document input type: {type(doc_input)}")


def _parse_txt_document(raw_text: str, expected_doc_type: str) -> dict[str, Any]:
    """
    Deterministic parser for plain-text PO, GRN/Challan, or GST Invoice documents.

    Supports key: value headers and pipe-delimited line items:
      ITEM: SKU | Description | Qty | UnitPrice | GSTRate
    """
    doc: dict[str, Any] = {
        "doc_type": expected_doc_type,
        "doc_number": "UNKNOWN",
        "date": datetime.now(IST).strftime("%Y-%m-%d"),
        "merchant": {"name": "Paytm Merchant", "paytm_mid": "N/A", "gstin": "N/A"},
        "supplier": {"name": "Verified Supplier", "gstin": "N/A", "upi_id": "supplier@paytm"},
        "items": [],
        "subtotal": 0.0,
        "total_gst": 0.0,
        "grand_total": 0.0,
    }

    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        upper = stripped.upper()

        if upper.startswith("ITEM:"):
            parts = [p.strip() for p in stripped[5:].split("|")]
            if len(parts) >= 3:
                sku = parts[0]
                desc = parts[1]
                qty = float(re.sub(r"[^\d.]", "", parts[2]) or 0)
                unit_price = (
                    float(re.sub(r"[^\d.]", "", parts[3]) or 0) if len(parts) >= 4 else 0.0
                )
                gst_rate = (
                    float(re.sub(r"[^\d.]", "", parts[4]) or 0) if len(parts) >= 5 else 0.0
                )
                taxable = round(qty * unit_price, 2)
                gst_amt = round(taxable * (gst_rate / 100.0), 2)
                line_total = round(taxable + gst_amt, 2)
                item: dict[str, Any] = {
                    "sku": sku,
                    "description": desc,
                    "qty": int(qty) if qty.is_integer() else qty,
                }
                if expected_doc_type != "GOODS_RECEIPT_NOTE":
                    item.update(
                        {
                            "unit_price": unit_price,
                            "gst_rate": gst_rate,
                            "taxable_value": taxable,
                            "gst_amount": gst_amt,
                            "line_total": line_total,
                        }
                    )
                doc["items"].append(item)
            continue

        if ":" in stripped:
            k, v = stripped.split(":", 1)
            key = k.strip().lower().replace(" ", "_")
            val = v.strip()
            if key in ("doc_number", "po_number", "grn_number", "invoice_number"):
                doc["doc_number"] = val
            elif key == "date":
                doc["date"] = val
            elif key in ("merchant", "merchant_name"):
                doc["merchant"]["name"] = val
            elif key in ("paytm_mid", "mid"):
                doc["merchant"]["paytm_mid"] = val
            elif key in ("supplier", "supplier_name"):
                doc["supplier"]["name"] = val
            elif key == "supplier_gstin":
                doc["supplier"]["gstin"] = val
            elif key == "supplier_upi":
                doc["supplier"]["upi_id"] = val
            elif key == "grand_total":
                doc["grand_total"] = float(re.sub(r"[^\d.]", "", val) or 0)

    if doc["items"] and expected_doc_type != "GOODS_RECEIPT_NOTE":
        doc["subtotal"] = round(sum(i.get("taxable_value", 0.0) for i in doc["items"]), 2)
        doc["total_gst"] = round(sum(i.get("gst_amount", 0.0) for i in doc["items"]), 2)
        computed_total = round(sum(i.get("line_total", 0.0) for i in doc["items"]), 2)
        if doc["grand_total"] == 0.0:
            doc["grand_total"] = computed_total

    return doc


def _parse_document_deterministic(doc_input: Any, expected_doc_type: str) -> dict[str, Any]:
    """Deterministic parser supporting dicts, JSON files/strings, and structured TXT."""
    raw_text, parsed_dict = _read_raw_input(doc_input)
    if parsed_dict is not None:
        return parsed_dict
    assert raw_text is not None
    try:
        loaded = json.loads(raw_text)
        if isinstance(loaded, dict):
            return loaded
    except json.JSONDecodeError:
        pass
    return _parse_txt_document(raw_text, expected_doc_type)


def _extract_with_gemini(raw_text: str, expected_doc_type: str, api_key: str) -> dict[str, Any]:
    """
    Use google-genai (Gemini) to extract structured trade JSON from raw text.
    Raises on failure so caller can fall back cleanly to deterministic parsing.
    """
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    prompt = (
        f"You are an Indian GST B2B trade document parser for Paytm Overlord.\n"
        f"Extract the following {expected_doc_type} into strict JSON with keys: "
        f"doc_type, doc_number, date, merchant (name, paytm_mid, gstin), "
        f"supplier (name, gstin, upi_id, bank_account), "
        f"items (list of sku, description, qty, unit_price, gst_rate, taxable_value, gst_amount, line_total), "
        f"subtotal, total_gst, grand_total.\n"
        f"Preserve all numbers exactly without modifying quantities or prices.\n\n"
        f"DOCUMENT:\n{raw_text}"
    )
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.0,
        ),
    )
    return json.loads(response.text)


def _generate_gemini_audit_reasoning(
    reconciliation_status: str,
    discrepancies: list[dict[str, Any]],
    invoiced_amount: float,
    verified_amount: float,
    fraud_prevented_amount: float,
    api_key: str,
) -> str | None:
    """Optionally enrich audit summary using Gemini; returns None on any error."""
    try:
        from google import genai

        client = genai.Client(api_key=api_key)
        prompt = (
            "Write a crisp 2-sentence Paytm credit-underwriting audit note in INR (₹) "
            f"for a 3-way trade reconciliation.\n"
            f"Status: {reconciliation_status}\n"
            f"Invoiced: ₹{invoiced_amount:,.2f} | Verified: ₹{verified_amount:,.2f} | "
            f"Fraud/Overbill Prevented: ₹{fraud_prevented_amount:,.2f}\n"
            f"Discrepancies: {json.dumps(discrepancies)}\n"
            "Be concise, factual, and underwriter-ready."
        )
        resp = client.models.generate_content(model="gemini-2.5-flash", contents=prompt)
        text = (resp.text or "").strip()
        return text if text else None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# LangGraph Node 1: extract_docs
# ---------------------------------------------------------------------------
def extract_docs_node(state: OverlordState) -> dict[str, Any]:
    """Parse PO, GRN/Challan, and Supplier GST Invoice (Gemini with Zero-Failure fallback)."""
    api_key = _get_gemini_api_key()
    used_gemini = False

    def _extract_one(doc_input: Any, expected_type: str) -> dict[str, Any]:
        nonlocal used_gemini
        raw_text, parsed_dict = _read_raw_input(doc_input)
        if parsed_dict is not None:
            return parsed_dict
        assert raw_text is not None
        if api_key:
            try:
                result = _extract_with_gemini(raw_text, expected_type, api_key)
                if isinstance(result, dict) and result.get("items"):
                    used_gemini = True
                    return result
            except Exception:
                pass
        return _parse_document_deterministic(raw_text, expected_type)

    po_doc = _extract_one(state["po_input"], "PURCHASE_ORDER")
    grn_doc = _extract_one(state["grn_input"], "GOODS_RECEIPT_NOTE")
    invoice_doc = _extract_one(state["invoice_input"], "GST_INVOICE")

    return {
        "po_doc": po_doc,
        "grn_doc": grn_doc,
        "invoice_doc": invoice_doc,
        "extraction_mode": "gemini" if used_gemini else "deterministic_fallback",
    }


def _compute_line_total(item: dict[str, Any]) -> float:
    if item.get("line_total") is not None:
        return round(float(item["line_total"]), 2)
    qty = float(item.get("qty", 0))
    unit_price = float(item.get("unit_price", 0))
    gst_rate = float(item.get("gst_rate", 0))
    taxable = round(qty * unit_price, 2)
    gst_amt = round(taxable * (gst_rate / 100.0), 2)
    return round(taxable + gst_amt, 2)


# ---------------------------------------------------------------------------
# LangGraph Node 2: reconcile_3way
# ---------------------------------------------------------------------------
def reconcile_3way_node(state: OverlordState) -> dict[str, Any]:
    """Perform line-item 3-way match across PO, GRN/Challan, and Supplier GST Invoice."""
    po_doc = state["po_doc"]
    grn_doc = state["grn_doc"]
    invoice_doc = state["invoice_doc"]

    po_items = {item["sku"]: item for item in po_doc.get("items", [])}
    grn_items = {item["sku"]: item for item in grn_doc.get("items", [])}
    inv_items = {item["sku"]: item for item in invoice_doc.get("items", [])}

    all_skus = list(dict.fromkeys([*po_items.keys(), *grn_items.keys(), *inv_items.keys()]))

    line_audit: list[dict[str, Any]] = []
    discrepancies: list[dict[str, Any]] = []
    total_verified = 0.0
    total_invoiced = 0.0

    for sku in all_skus:
        po_item = po_items.get(sku)
        grn_item = grn_items.get(sku)
        inv_item = inv_items.get(sku)

        desc = (
            (po_item or inv_item or grn_item or {}).get("description", sku)
        )
        po_qty = float(po_item["qty"]) if po_item else 0.0
        grn_qty = float(grn_item["qty"]) if grn_item else 0.0
        inv_qty = float(inv_item["qty"]) if inv_item else 0.0

        po_price = float(po_item.get("unit_price", 0.0)) if po_item else 0.0
        inv_price = float(inv_item.get("unit_price", 0.0)) if inv_item else 0.0
        po_gst_rate = float(po_item.get("gst_rate", 0.0)) if po_item else 0.0
        inv_gst_rate = float(inv_item.get("gst_rate", 0.0)) if inv_item else 0.0

        po_line_total = _compute_line_total(po_item) if po_item else 0.0
        inv_line_total = _compute_line_total(inv_item) if inv_item else 0.0
        total_invoiced += inv_line_total

        # Per-unit landed value (incl. GST) based on PO terms
        if po_item and po_qty > 0:
            po_unit_gross = po_line_total / po_qty
        elif inv_item and inv_qty > 0:
            po_unit_gross = inv_line_total / inv_qty
        else:
            po_unit_gross = 0.0

        # Verified payable qty is the minimum of PO ordered and GRN physically received
        verified_qty = min(po_qty, grn_qty) if (po_item and grn_item) else 0.0
        verified_line_total = round(verified_qty * po_unit_gross, 2)
        total_verified += verified_line_total

        issues: list[str] = []

        if po_item is None:
            issues.append("Unordered SKU on Invoice (missing from PO)")
        if grn_item is None:
            issues.append("Item not received on GRN/Challan")
        if inv_item is None:
            issues.append("SKU missing from GST Invoice")

        if po_item and grn_item and inv_item:
            if inv_qty != grn_qty:
                short_qty = inv_qty - grn_qty
                issues.append(
                    f"Qty Short-Delivery: Invoiced {int(inv_qty)} vs GRN Received {int(grn_qty)} "
                    f"({int(abs(short_qty))} unit variance)"
                )
            elif inv_qty != po_qty:
                issues.append(
                    f"PO/Invoice Qty Mismatch: PO {int(po_qty)} vs Invoice {int(inv_qty)}"
                )

            if abs(inv_price - po_price) > 0.01:
                issues.append(
                    f"Price Overbill/Mismatch: PO ₹{po_price:,.2f} vs Invoice ₹{inv_price:,.2f}"
                )

            if abs(inv_gst_rate - po_gst_rate) > 0.01:
                issues.append(
                    f"GST Rate Mismatch: PO {po_gst_rate:.1f}% vs Invoice {inv_gst_rate:.1f}%"
                )

            # Verify invoice GST arithmetic against CGST Sec 170 rounding tolerance
            inv_taxable = float(inv_item.get("taxable_value", round(inv_qty * inv_price, 2)))
            inv_gst_amt = float(
                inv_item.get("gst_amount", round(inv_taxable * (inv_gst_rate / 100.0), 2))
            )
            expected_gst = round(inv_taxable * (inv_gst_rate / 100.0), 2)
            if abs(inv_gst_amt - expected_gst) > PRICE_TOLERANCE_INR:
                issues.append(
                    f"GST Math Error: Declared ₹{inv_gst_amt:,.2f} vs Expected ₹{expected_gst:,.2f}"
                )

        variance_inr = round(inv_line_total - verified_line_total, 2)
        status = "MATCHED" if not issues and abs(variance_inr) <= PRICE_TOLERANCE_INR else "MISMATCH"

        if status == "MISMATCH":
            if not issues:
                issues.append(f"Line Total Variance of ₹{variance_inr:,.2f}")
            discrepancies.append(
                {
                    "sku": sku,
                    "description": desc,
                    "po_qty": int(po_qty),
                    "grn_qty": int(grn_qty),
                    "inv_qty": int(inv_qty),
                    "invoiced_line_total": inv_line_total,
                    "verified_line_total": verified_line_total,
                    "variance_inr": variance_inr,
                    "reasons": issues,
                }
            )

        line_audit.append(
            {
                "sku": sku,
                "description": desc,
                "po_qty": int(po_qty),
                "grn_qty": int(grn_qty),
                "inv_qty": int(inv_qty),
                "po_unit_price": round(po_price, 2),
                "inv_unit_price": round(inv_price, 2),
                "gst_rate_pct": round(inv_gst_rate or po_gst_rate, 1),
                "invoiced_total": inv_line_total,
                "verified_total": verified_line_total,
                "variance_inr": variance_inr,
                "status": status,
                "notes": "; ".join(issues) if issues else "Exact 3-Way Match",
            }
        )

    # Header-level grand total sanity check
    declared_inv_total = round(float(invoice_doc.get("grand_total", total_invoiced)), 2)
    total_invoiced = round(total_invoiced, 2)
    total_verified = round(total_verified, 2)

    if abs(declared_inv_total - total_invoiced) > PRICE_TOLERANCE_INR:
        diff = round(declared_inv_total - total_invoiced, 2)
        discrepancies.append(
            {
                "sku": "INVOICE-HEADER",
                "description": "Invoice Grand Total Header Mismatch",
                "po_qty": 0,
                "grn_qty": 0,
                "inv_qty": 0,
                "invoiced_line_total": declared_inv_total,
                "verified_line_total": total_invoiced,
                "variance_inr": diff,
                "reasons": [
                    f"Declared Grand Total ₹{declared_inv_total:,.2f} != Line Sum ₹{total_invoiced:,.2f}"
                ],
            }
        )
        total_invoiced = declared_inv_total

    reconciliation_status = "APPROVED" if not discrepancies else "FLAGGED"
    fraud_prevented = (
        0.0
        if reconciliation_status == "APPROVED"
        else round(max(0.0, total_invoiced - total_verified), 2)
    )

    if reconciliation_status == "APPROVED":
        deterministic_summary = (
            f"100% 3-Way Trade Match verified across {len(line_audit)} SKU(s) "
            f"(PO {po_doc.get('doc_number', 'N/A')} = GRN {grn_doc.get('doc_number', 'N/A')} = "
            f"GST Invoice {invoice_doc.get('doc_number', 'N/A')}) for ₹{total_verified:,.2f}. "
            f"Cleared for instant SHA-256 Verified Trade Hash and NBFC working-capital underwriting."
        )
    else:
        reason_text = "; ".join(
            f"{d['sku']}: {', '.join(d['reasons'])}" for d in discrepancies
        )
        deterministic_summary = (
            f"3-Way Audit FLAGGED {len(discrepancies)} discrepancy(ies) on Invoice "
            f"{invoice_doc.get('doc_number', 'N/A')} (Invoiced ₹{total_invoiced:,.2f} vs "
            f"Verified GRN Value ₹{total_verified:,.2f}). Credit blocked to prevent "
            f"₹{fraud_prevented:,.2f} overbilling ({reason_text})."
        )

    api_key = _get_gemini_api_key()
    gemini_summary = (
        _generate_gemini_audit_reasoning(
            reconciliation_status,
            discrepancies,
            total_invoiced,
            total_verified,
            fraud_prevented,
            api_key,
        )
        if api_key
        else None
    )

    return {
        "reconciliation_status": reconciliation_status,
        "line_audit": line_audit,
        "discrepancies": discrepancies,
        "invoiced_amount": total_invoiced,
        "verified_amount": total_verified,
        "fraud_prevented_amount": fraud_prevented,
        "audit_summary": gemini_summary or deterministic_summary,
    }


# ---------------------------------------------------------------------------
# LangGraph Node 3: credit_underwrite
# ---------------------------------------------------------------------------
def credit_underwrite_node(state: OverlordState) -> dict[str, Any]:
    """Run NBFC credit ranking if APPROVED, or block credit with fraud-savings report."""
    status = state["reconciliation_status"]
    daily_qr = float(state.get("daily_qr_volume", 12000.0))

    if status == "APPROVED":
        trade_hash = generate_verified_trade_hash(
            state["po_doc"], state["grn_doc"], state["invoice_doc"]
        )
        nbfc_result = rank_nbfc_offers(
            verified_amount=state["verified_amount"],
            daily_qr_volume=daily_qr,
        )
        return {
            "credit_decision": "CREDIT_OFFERS_READY",
            "verified_trade_hash": trade_hash,
            "nbfc_result": nbfc_result,
            "fraud_savings_report": None,
        }

    fraud_report = {
        "status": "CREDIT_BLOCKED",
        "headline": "Credit Held — Trade Mismatch / Overbill Fraud Prevented",
        "invoiced_amount": state["invoiced_amount"],
        "verified_grn_amount": state["verified_amount"],
        "fraud_prevented_amount": state["fraud_prevented_amount"],
        "discrepancy_count": len(state["discrepancies"]),
        "discrepancies": state["discrepancies"],
        "recommended_action": (
            f"Do NOT disburse ₹{state['invoiced_amount']:,.2f}. Issue a GST Debit Note for "
            f"₹{state['fraud_prevented_amount']:,.2f} to {state['invoice_doc'].get('supplier', {}).get('name', 'supplier')} "
            f"or request a revised GST Invoice matching the physical GRN count."
        ),
    }
    return {
        "credit_decision": "CREDIT_BLOCKED",
        "verified_trade_hash": None,
        "nbfc_result": None,
        "fraud_savings_report": fraud_report,
    }


# ---------------------------------------------------------------------------
# SQLite Ledger Helpers & LangGraph Node 4: log_ledger
# ---------------------------------------------------------------------------
def init_ledger_db(db_path: str = DEFAULT_DB_PATH) -> None:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(path)) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS overlord_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp_ist TEXT NOT NULL,
                merchant_name TEXT NOT NULL,
                supplier_name TEXT NOT NULL,
                po_number TEXT,
                invoice_number TEXT,
                reconciliation_status TEXT NOT NULL,
                credit_decision TEXT NOT NULL,
                invoiced_amount REAL NOT NULL,
                verified_amount REAL NOT NULL,
                fraud_prevented_amount REAL NOT NULL,
                daily_qr_volume REAL NOT NULL,
                verified_trade_hash TEXT,
                extraction_mode TEXT NOT NULL,
                top_nbfc_offer TEXT,
                disbursement_utr TEXT,
                payload_json TEXT NOT NULL
            )
            """
        )
        conn.commit()


def log_ledger_node(state: OverlordState) -> dict[str, Any]:
    """Persist audit + credit underwriting decision to SQLite."""
    db_path = state.get("db_path") or DEFAULT_DB_PATH
    init_ledger_db(db_path)

    po_doc = state["po_doc"]
    invoice_doc = state["invoice_doc"]
    merchant_name = po_doc.get("merchant", {}).get("name", "Paytm Merchant")
    supplier_name = invoice_doc.get("supplier", {}).get("name", "Supplier")

    top_nbfc = None
    nbfc_result = state.get("nbfc_result")
    if nbfc_result and nbfc_result.get("offers"):
        best = nbfc_result["offers"][0]
        top_nbfc = f"{best['lender_name']} ({best['tenure_days']}D @ ₹{best['daily_soundbox_deduction']:,.2f}/day)"

    payload = {
        "audit_summary": state.get("audit_summary"),
        "line_audit": state.get("line_audit"),
        "discrepancies": state.get("discrepancies"),
        "nbfc_result": nbfc_result,
        "fraud_savings_report": state.get("fraud_savings_report"),
    }

    now_ist = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")
    with sqlite3.connect(str(db_path)) as conn:
        cur = conn.execute(
            """
            INSERT INTO overlord_ledger (
                timestamp_ist, merchant_name, supplier_name, po_number, invoice_number,
                reconciliation_status, credit_decision, invoiced_amount, verified_amount,
                fraud_prevented_amount, daily_qr_volume, verified_trade_hash,
                extraction_mode, top_nbfc_offer, disbursement_utr, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now_ist,
                merchant_name,
                supplier_name,
                po_doc.get("doc_number", "N/A"),
                invoice_doc.get("doc_number", "N/A"),
                state["reconciliation_status"],
                state["credit_decision"],
                state["invoiced_amount"],
                state["verified_amount"],
                state["fraud_prevented_amount"],
                float(state.get("daily_qr_volume", 12000.0)),
                state.get("verified_trade_hash"),
                state.get("extraction_mode", "deterministic_fallback"),
                top_nbfc,
                None,
                json.dumps(payload),
            ),
        )
        conn.commit()
        record_id = int(cur.lastrowid)

    return {"ledger_record_id": record_id}


def record_disbursement_in_ledger(
    record_id: int,
    disbursement_receipt: dict[str, Any],
    db_path: str = DEFAULT_DB_PATH,
) -> None:
    """Update an existing SQLite ledger row with the closed-loop disbursement UTR."""
    init_ledger_db(db_path)
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            """
            UPDATE overlord_ledger
            SET disbursement_utr = ?, credit_decision = 'DISBURSED_CLOSED_LOOP'
            WHERE id = ?
            """,
            (disbursement_receipt["utr_id"], record_id),
        )
        conn.commit()


def get_recent_ledger_entries(
    db_path: str = DEFAULT_DB_PATH,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Fetch recent audit and underwriting decisions from SQLite."""
    init_ledger_db(db_path)
    with sqlite3.connect(str(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT id, timestamp_ist, merchant_name, supplier_name, invoice_number,
                   reconciliation_status, credit_decision, invoiced_amount, verified_amount,
                   fraud_prevented_amount, verified_trade_hash, top_nbfc_offer, disbursement_utr
            FROM overlord_ledger
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_pilot_metrics(db_path: str = DEFAULT_DB_PATH) -> dict[str, Any]:
    """Pilot proof metrics computed from the ledger (no personal data returned)."""
    init_ledger_db(db_path)
    with sqlite3.connect(str(db_path)) as conn:
        total, blocked, disbursed, invoiced, fraud = conn.execute(
            """
            SELECT COUNT(*),
                   COALESCE(SUM(credit_decision = 'CREDIT_BLOCKED'), 0),
                   COALESCE(SUM(credit_decision = 'DISBURSED_CLOSED_LOOP'), 0),
                   COALESCE(SUM(invoiced_amount), 0),
                   COALESCE(SUM(fraud_prevented_amount), 0)
            FROM overlord_ledger
            """
        ).fetchone()
    return {
        "invoices_audited": total,
        "invoices_blocked": blocked,
        "invoices_disbursed": disbursed,
        "block_rate": round(blocked / total, 4) if total else 0.0,
        "total_invoiced_inr": round(invoiced, 2),
        "fraud_prevented_inr": round(fraud, 2),
        "overbilling_caught_pct": round(fraud / invoiced, 4) if invoiced else 0.0,
    }


# ---------------------------------------------------------------------------
# Graph Builder & Runner
# ---------------------------------------------------------------------------
def build_overlord_graph():
    """Compile the 4-node Paytm Overlord LangGraph state machine."""
    graph = StateGraph(OverlordState)
    graph.add_node("extract_docs", extract_docs_node)
    graph.add_node("reconcile_3way", reconcile_3way_node)
    graph.add_node("credit_underwrite", credit_underwrite_node)
    graph.add_node("log_ledger", log_ledger_node)

    graph.add_edge(START, "extract_docs")
    graph.add_edge("extract_docs", "reconcile_3way")
    graph.add_edge("reconcile_3way", "credit_underwrite")
    graph.add_edge("credit_underwrite", "log_ledger")
    graph.add_edge("log_ledger", END)

    return graph.compile()


_COMPILED_GRAPH = build_overlord_graph()


def run_overlord_pipeline(
    po_input: Any,
    grn_input: Any,
    invoice_input: Any,
    daily_qr_volume: float = 12000.0,
    db_path: str = DEFAULT_DB_PATH,
) -> OverlordState:
    """Execute the complete 4-node Paytm Overlord reconciliation & credit pipeline."""
    initial_state: OverlordState = {
        "po_input": po_input,
        "grn_input": grn_input,
        "invoice_input": invoice_input,
        "daily_qr_volume": float(daily_qr_volume),
        "db_path": db_path,
    }
    return _COMPILED_GRAPH.invoke(initial_state)


def generate_underwriting_brief_markdown(
    state: dict[str, Any],
    disbursement: dict[str, Any] | None = None,
) -> str:
    """Generate a clean, downloadable Markdown NBFC Underwriting & 3-Way Audit Brief."""
    po_doc = state.get("po_doc", {})
    grn_doc = state.get("grn_doc", {})
    inv_doc = state.get("invoice_doc", {})
    merchant = po_doc.get("merchant", {})
    supplier = inv_doc.get("supplier", {})

    lines = [
        "# Paytm Overlord — NBFC Underwriting & 3-Way Trade Audit Brief",
        "",
        f"**Generated:** {datetime.now(IST).strftime('%Y-%m-%d %H:%M:%S IST')}  ",
        f"**Ledger Record ID:** `#{state.get('ledger_record_id', 'N/A')}`  ",
        f"**Extraction Engine:** `{state.get('extraction_mode', 'deterministic_fallback')}`  ",
        f"**Reconciliation Status:** `{state.get('reconciliation_status', 'N/A')}`  ",
        f"**Credit Decision:** `{state.get('credit_decision', 'N/A')}`",
        "",
        "## 1. Merchant & Trade Counterparty Profile",
        f"- **Merchant:** {merchant.get('name', 'N/A')} (Paytm MID: `{merchant.get('paytm_mid', 'N/A')}`)",
        f"- **Merchant GSTIN:** `{merchant.get('gstin', 'N/A')}`",
        f"- **Avg. Daily Paytm QR/Soundbox Volume:** ₹{float(state.get('daily_qr_volume', 0)):,.2f}/day",
        f"- **Supplier:** {supplier.get('name', 'N/A')} (GSTIN: `{supplier.get('gstin', 'N/A')}`)",
        f"- **Supplier Closed-Loop UPI:** `{supplier.get('upi_id', 'N/A')}`",
        f"- **Document Set:** PO `{po_doc.get('doc_number', 'N/A')}` | GRN `{grn_doc.get('doc_number', 'N/A')}` | GST Invoice `{inv_doc.get('doc_number', 'N/A')}`",
        "",
        "## 2. Executive Audit Summary",
        f"> {state.get('audit_summary', '')}",
        "",
        f"- **Invoiced Total:** ₹{float(state.get('invoiced_amount', 0)):,.2f}",
        f"- **3-Way Verified Payable Value:** ₹{float(state.get('verified_amount', 0)):,.2f}",
        f"- **Fraud / Overbilling Prevented:** ₹{float(state.get('fraud_prevented_amount', 0)):,.2f}",
        "",
        "## 3. Line-Item 3-Way Reconciliation Table",
        "| SKU | Item | PO Qty | GRN Qty | Inv Qty | Unit Price (₹) | GST % | Invoiced (₹) | Verified (₹) | Variance (₹) | Status |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]

    for row in state.get("line_audit", []):
        lines.append(
            f"| `{row['sku']}` | {row['description']} | {row['po_qty']} | {row['grn_qty']} | "
            f"{row['inv_qty']} | ₹{row['inv_unit_price']:,.2f} | {row['gst_rate_pct']:.1f}% | "
            f"₹{row['invoiced_total']:,.2f} | ₹{row['verified_total']:,.2f} | "
            f"₹{row['variance_inr']:,.2f} | **{row['status']}** |"
        )

    lines.append("")

    if state.get("reconciliation_status") == "APPROVED" and state.get("nbfc_result"):
        nbfc = state["nbfc_result"]
        lines.extend(
            [
                "## 4. Cryptographic Verification & Partner NBFC Offers",
                f"- **SHA-256 Verified Trade Hash:** `{state.get('verified_trade_hash')}`",
                f"- **Safe Daily Soundbox Deduction Cap (25% of QR Volume):** ₹{nbfc['safe_daily_deduction_cap']:,.2f}/day",
                "",
                "| Rank | Partner NBFC | Tenure | Interest (₹) | Processing Fee (₹) | Total Repayable (₹) | Daily Soundbox Deduction (₹/day) | Eligibility |",
                "|---:|---|---:|---:|---:|---:|---:|---|",
            ]
        )
        for o in nbfc["offers"]:
            rec = " *(Recommended)*" if o.get("recommended") else ""
            lines.append(
                f"| #{o['rank']} | {o['lender_name']}{rec} | {o['tenure_days']} Days | "
                f"₹{o['interest_amount']:,.2f} | ₹{o['processing_fee']:,.2f} | "
                f"₹{o['total_repayable']:,.2f} | **₹{o['daily_soundbox_deduction']:,.2f}** ({o['qr_utilization_pct']:.1f}% QR) | "
                f"{o['eligibility_status']} |"
            )

        if disbursement:
            lines.extend(
                [
                    "",
                    "## 5. Closed-Loop Direct-to-Supplier Disbursement Confirmation",
                    f"- **Status:** `{disbursement['status']}`",
                    f"- **Mock UTR / Transaction ID:** `{disbursement['utr_id']}`",
                    f"- **Timestamp:** {disbursement['timestamp_ist']}",
                    f"- **Selected NBFC Lender:** {disbursement['lender_name']} ({disbursement['product_name']})",
                    f"- **Disbursed Directly to Supplier:** ₹{disbursement['disbursed_amount']:,.2f} → `{disbursement['supplier_upi']}`",
                    f"- **Auto-Repayment Schedule:** ₹{disbursement['daily_soundbox_deduction']:,.2f}/day via Paytm Soundbox settlements for {disbursement['tenure_days']} days",
                ]
            )
    else:
        report = state.get("fraud_savings_report") or {}
        lines.extend(
            [
                "## 4. Credit Hold & Fraud Prevention Report",
                f"- **Decision:** `CREDIT_BLOCKED`",
                f"- **Exact Fraud / Overbilling Prevented:** ₹{float(state.get('fraud_prevented_amount', 0)):,.2f}",
                f"- **Recommended Merchant Action:** {report.get('recommended_action', 'Withhold disbursement until revised invoice is received.')}",
            ]
        )

    return "\n".join(lines) + "\n"
