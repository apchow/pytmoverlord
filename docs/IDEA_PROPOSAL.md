# Paytm Overlord: Idea Proposal

**Theme:** Credit (Track 3: Grow the book and the segments)

## 1. Team and Theme
- **Team name:** _TBD_
- **Members:** _TBD_
- **Theme:** Credit, new merchant segment via trade-verified working-capital loans.

## 2. Customer and Problem
Kirana stores and small MSME retailers buy stock from distributors on informal credit (often 2-3% per month equivalent, cash discounts lost). Paytm sees their B2C QR/Soundbox inflows but **not their B2B payables**, so thin-file merchants are rejected or under-served. Partner NBFCs fear invoice inflation (billed 20, received 18) and cash-out diversion (loan cash not used for stock).

## 3. The Idea
When stock arrives, the merchant uploads or photographs the **PO, GRN/challan and supplier GST invoice**. Overlord reconciles all three (SKU, quantity, price, GST, total), blocks overbilled invoices, and for fully verified trade offers instant NBFC credit paid **directly to the supplier**, repaid by a capped share (25%) of daily Soundbox settlements.

**AI as core:** an LLM (Gemini) extracts line items from messy, multilingual documents, and a LangGraph agent reconciles and explains discrepancies and writes the underwriting brief. Without the AI there is no structured trade data, so no verified-trade signal and no product. (A deterministic parser keeps the demo working offline; production relies on the LLM extraction.)

## 4. Market and Capture
All figures below are **working assumptions to validate in the pilot**, not sourced data.
- **Segment:** Paytm merchants (kirana/MSME retail) who restock from GST-registered distributors.
- **Addressable market:** Paytm's merchant base (tens of lakhs of QR/Soundbox merchants) x average monthly restock spend x credit share. Illustratively: 10 lakh eligible merchants x Rs. 50,000 monthly restock x 40% financed is about Rs. 2,000 crore of monthly financed purchases.
- **12-24 month capture:** 1-3% of eligible merchants, i.e. Rs. 20-60 crore monthly volume, on an asset-light (NBFC-funded) model earning distribution and servicing fees.

## 5. Why Paytm
- **Distribution:** millions of merchants already onboarded via QR and Soundbox.
- **Data:** daily settlement history gives repayment capacity; Overlord adds the missing B2B trade signal.
- **Repayment rail:** auto-sweep from Soundbox settlements (T+0) lowers default risk.
- **Partners:** existing NBFC lending partners; a multi-lender marketplace keeps Paytm balance-sheet light.

## 6. Regulatory and Partner Route
- **Lending:** Paytm acts as a lending service provider; credit is originated and disbursed by **RBI-regulated NBFC partners** under the Digital Lending Directions (disbursal directly to the supplier's account, no pooling in Paytm accounts, key fact statement to borrower).
- **Payments:** supplier payout via UPI/IMPS through Paytm's existing authorised payment routes (NPCI rules).
- **Data and AI:** merchant **consent captured before document processing** (DPDP Act), purpose-limited use, retention limits, deletion on request; LLM calls must avoid sending unnecessary personal data.
- **GST:** invoice checks use data the merchant provides; optional GSTN e-invoice/IRN verification is an open integration question.
- **Open questions:** which NBFC partners accept document-verified trade as a credit signal; SMS/Whatsapp vs. in-app capture; liability split for AI extraction errors.

## 7. First Pilot (30-60 days)
- **Scope:** 200-500 kirana merchants in one city (e.g. Bengaluru) with 2-3 partner distributors, one NBFC partner.
- **Proof metric:** **share of fraudulent or incorrect invoices caught before disbursement, with delinquency (30+ DPD) at or below the NBFC's existing unsecured book.**
- **Targets (assumed):** at least 90% of seeded/audited invoice discrepancies caught; extraction accuracy of at least 95% on line items; 30+ DPD under 3%; at least 60% of approved merchants take credit a second time within 30 days.
- **Kill criteria:** extraction accuracy under 85% or delinquency above the existing book.
- **In this build:** `GET /api/pilot-metrics` reports invoices audited, blocked, disbursed and Rs. fraud prevented from the ledger.

## 8. What You Need
- **People:** 2 engineers, 1 product manager, 1 credit/risk analyst, ops support for merchant onboarding.
- **Budget:** LLM/OCR usage and pilot ops (small; estimate in case study).
- **Data access:** merchant settlement history (with consent), distributor invoice samples.
- **Partners:** one NBFC for the pilot, 2-3 distributors, legal/compliance review.
