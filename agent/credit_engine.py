"""
Paytm Overlord — Asset-Light, Multi-Lender NBFC Credit & Closed-Loop Disbursement Engine.

Implements:
- Deterministic SHA-256 Verified Trade Hash over matched PO + GRN + GST Invoice.
- Safe Daily Paytm Soundbox auto-deduction cap (max 25% of average daily QR inflows).
- RBI multi-lender neutral ranking across 3 partner NBFCs.
- Closed-loop direct-to-supplier disbursement simulation with mock UTR confirmation.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

SAFE_DAILY_DEDUCTION_RATIO: float = 0.25  # Max 25% of daily Paytm QR/Soundbox volume

NBFC_PARTNERS: list[dict[str, Any]] = [
    {
        "lender_id": "NBFC-POONAWALLA",
        "lender_name": "Poonawalla Fincorp",
        "product_name": "Express Stock-In Credit (15D)",
        "tenure_days": 15,
        "annual_interest_rate_pct": 14.5,
        "processing_fee_pct": 0.75,
        "settlement_rail": "Paytm Soundbox Auto-Deduct (Daily T+0)",
    },
    {
        "lender_id": "NBFC-CREDIT-SAISON",
        "lender_name": "Credit Saison India",
        "product_name": "Merchant Working Capital (30D)",
        "tenure_days": 30,
        "annual_interest_rate_pct": 15.5,
        "processing_fee_pct": 1.00,
        "settlement_rail": "Paytm Soundbox Auto-Deduct (Daily T+0)",
    },
    {
        "lender_id": "NBFC-SMFG",
        "lender_name": "SMFG India Credit",
        "product_name": "Flexi Inventory Line (45D)",
        "tenure_days": 45,
        "annual_interest_rate_pct": 16.5,
        "processing_fee_pct": 1.25,
        "settlement_rail": "Paytm Soundbox Auto-Deduct (Daily T+0)",
    },
]

IST = timezone(timedelta(hours=5, minutes=30))


def generate_verified_trade_hash(
    po_doc: dict[str, Any],
    grn_doc: dict[str, Any],
    invoice_doc: dict[str, Any],
) -> str:
    """
    Generate a tamper-evident SHA-256 Verified Trade Hash from the 3 matched documents.

    Uses canonical sorted-key JSON serialization so identical trade packets
    always yield the exact same 64-character hex digest.
    """
    canonical_payload = {
        "po": po_doc,
        "grn": grn_doc,
        "gst_invoice": invoice_doc,
    }
    serialized = json.dumps(canonical_payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def rank_nbfc_offers(
    verified_amount: float,
    daily_qr_volume: float,
) -> dict[str, Any]:
    """
    Calculate safe daily Soundbox deduction cap (25% of daily QR volume) and
    rank partner NBFC working-capital offers in an RBI multi-lender neutral manner.

    Ranking criteria:
      1. Affordability first: offers whose daily Soundbox deduction <= 25% cap.
      2. Lowest total cost of credit (interest + processing fee).
      3. Shortest tenure as tie-breaker.
    """
    if verified_amount <= 0:
        raise ValueError("verified_amount must be greater than 0.")
    if daily_qr_volume <= 0:
        raise ValueError("daily_qr_volume must be greater than 0.")

    safe_daily_cap = round(daily_qr_volume * SAFE_DAILY_DEDUCTION_RATIO, 2)
    evaluated_offers: list[dict[str, Any]] = []

    for partner in NBFC_PARTNERS:
        tenure = int(partner["tenure_days"])
        annual_rate = float(partner["annual_interest_rate_pct"])
        fee_pct = float(partner["processing_fee_pct"])

        interest_amount = round(verified_amount * (annual_rate / 100.0) * (tenure / 365.0), 2)
        processing_fee = round(verified_amount * (fee_pct / 100.0), 2)
        total_cost_of_credit = round(interest_amount + processing_fee, 2)
        total_repayable = round(verified_amount + total_cost_of_credit, 2)
        daily_deduction = round(total_repayable / tenure, 2)
        qr_utilization_pct = round((daily_deduction / daily_qr_volume) * 100.0, 2)
        within_safe_cap = daily_deduction <= safe_daily_cap

        evaluated_offers.append(
            {
                "lender_id": partner["lender_id"],
                "lender_name": partner["lender_name"],
                "product_name": partner["product_name"],
                "tenure_days": tenure,
                "annual_interest_rate_pct": annual_rate,
                "processing_fee_pct": fee_pct,
                "principal_amount": round(verified_amount, 2),
                "processing_fee": processing_fee,
                "interest_amount": interest_amount,
                "total_cost_of_credit": total_cost_of_credit,
                "total_repayable": total_repayable,
                "daily_soundbox_deduction": daily_deduction,
                "qr_utilization_pct": qr_utilization_pct,
                "within_safe_cap": within_safe_cap,
                "eligibility_status": (
                    "PRE-APPROVED" if within_safe_cap else "EXCEEDS 25% SAFE CAP"
                ),
                "settlement_rail": partner["settlement_rail"],
            }
        )

    # Sort: affordable offers first, then lowest total cost of credit, then shortest tenure
    evaluated_offers.sort(
        key=lambda o: (not o["within_safe_cap"], o["total_cost_of_credit"], o["tenure_days"])
    )

    eligible_count = sum(1 for o in evaluated_offers if o["within_safe_cap"])
    for idx, offer in enumerate(evaluated_offers, start=1):
        offer["rank"] = idx
        offer["recommended"] = idx == 1 and offer["within_safe_cap"]

    # Calculate max safely fundable principal on the longest (45D) tenure
    longest_partner = max(NBFC_PARTNERS, key=lambda p: p["tenure_days"])
    cost_factor = 1.0 + (
        (longest_partner["annual_interest_rate_pct"] / 100.0)
        * (longest_partner["tenure_days"] / 365.0)
        + (longest_partner["processing_fee_pct"] / 100.0)
    )
    max_safe_principal_45d = round(
        (safe_daily_cap * longest_partner["tenure_days"]) / cost_factor, 2
    )

    return {
        "verified_amount": round(verified_amount, 2),
        "daily_qr_volume": round(daily_qr_volume, 2),
        "safe_daily_deduction_cap": safe_daily_cap,
        "safe_deduction_ratio_pct": int(SAFE_DAILY_DEDUCTION_RATIO * 100),
        "eligible_offer_count": eligible_count,
        "max_safe_principal_45d": max_safe_principal_45d,
        "offers": evaluated_offers,
    }


def simulate_closed_loop_disbursement(
    verified_trade_hash: str,
    selected_offer: dict[str, Any],
    supplier_info: dict[str, Any],
    merchant_info: dict[str, Any],
) -> dict[str, Any]:
    """
    Simulate closed-loop direct-to-supplier disbursement via Paytm Credit rails.

    Funds are routed directly to the verified supplier's UPI/Bank account
    (preventing end-use diversion) and repaid automatically via daily Paytm
    Soundbox settlement sweeps.
    """
    now_ist = datetime.now(IST)
    date_part = now_ist.strftime("%Y%m%d")
    unique_suffix = uuid.uuid4().hex[:8].upper()
    utr_id = f"PTMOVL{date_part}{unique_suffix}"

    return {
        "status": "DISBURSED_CLOSED_LOOP",
        "utr_id": utr_id,
        "timestamp_ist": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
        "disbursement_rail": "Closed-Loop Direct-to-Supplier UPI/IMPS (Zero Cash-Out)",
        "lender_name": selected_offer["lender_name"],
        "product_name": selected_offer["product_name"],
        "disbursed_amount": selected_offer["principal_amount"],
        "total_repayable": selected_offer["total_repayable"],
        "tenure_days": selected_offer["tenure_days"],
        "daily_soundbox_deduction": selected_offer["daily_soundbox_deduction"],
        "verified_trade_hash": verified_trade_hash,
        "supplier_name": supplier_info.get("name", "Verified Supplier"),
        "supplier_gstin": supplier_info.get("gstin", "N/A"),
        "supplier_upi": supplier_info.get("upi_id", "supplier@paytm"),
        "supplier_bank_account": supplier_info.get("bank_account", "Verified Bank A/C"),
        "merchant_name": merchant_info.get("name", "Paytm Merchant"),
        "merchant_paytm_mid": merchant_info.get("paytm_mid", "N/A"),
    }
