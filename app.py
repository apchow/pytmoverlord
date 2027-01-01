"""
Paytm Overlord — End-to-End FastAPI + Gradio Application Server.

Serves:
  - `/`                 -> Flagship Neo-Brutalist UI (static/index.html) wired 100% end-to-end
  - `/api/health`       -> Live Gemini / Zero-Failure engine status
  - `/api/run-preset`   -> 4-node LangGraph audit on Kirana (₹48K) or Electronics (₹1.2L) presets
  - `/api/run-upload`   -> 4-node LangGraph audit on uploaded PO, GRN/Challan, and GST Invoice (.json/.txt)
  - `/api/recalculate`  -> Live 25% daily Soundbox safe-cap & 3-NBFC offer re-ranking
  - `/api/disburse`     -> Closed-loop direct-to-supplier disbursement + SQLite UTR persistence
  - `/api/ledger`       -> Live SQLite audit & underwriting ledger feed
  - `/api/pilot-metrics`-> Pilot proof metrics (blocks, fraud prevented) from the ledger
  - `/api/export-brief` -> Downloadable Markdown NBFC Underwriting & Audit Brief
  - `/gradio`           -> Mounted Gradio workbench UI
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

import gradio as gr
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

from agent.credit_engine import (
    SAFE_DAILY_DEDUCTION_RATIO,
    rank_nbfc_offers,
    simulate_closed_loop_disbursement,
)
from agent.graph import (
    DEFAULT_DB_PATH,
    generate_underwriting_brief_markdown,
    get_pilot_metrics,
    get_recent_ledger_entries,
    record_disbursement_in_ledger,
    run_overlord_pipeline,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_INDEX = BASE_DIR / "static" / "index.html"
MAX_UPLOAD_BYTES = 2 * 1024 * 1024
KIRANA_DIR = BASE_DIR / "samples" / "kirana_clean"
ELECTRONICS_DIR = BASE_DIR / "samples" / "electronics_mismatch"

load_dotenv(BASE_DIR / ".env")


def _ensure_env_file() -> None:
    """Create an empty .env template on first local launch if one does not exist."""
    env_path = BASE_DIR / ".env"
    example_path = BASE_DIR / ".env.example"
    if not env_path.exists() and example_path.exists():
        try:
            env_path.write_text("GEMINI_API_KEY=\nOVERLORD_DB_PATH=data/overlord_ledger.db\n", encoding="utf-8")
        except OSError:
            pass


def _is_gemini_configured() -> bool:
    key = (os.getenv("GEMINI_API_KEY") or "").strip()
    return bool(key and not key.lower().startswith("your_"))


def _get_db_path() -> str:
    return os.getenv("OVERLORD_DB_PATH", DEFAULT_DB_PATH)


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------
class PresetRequest(BaseModel):
    preset: str = "kirana"
    daily_qr_volume: float = 15000.0


class RecalculateRequest(BaseModel):
    verified_amount: float
    daily_qr_volume: float


class DisburseRequest(BaseModel):
    ledger_record_id: int | None = None
    verified_trade_hash: str
    selected_lender_id: str | None = None
    verified_amount: float
    daily_qr_volume: float
    supplier: dict[str, Any] = {}
    merchant: dict[str, Any] = {}


class ExportBriefRequest(BaseModel):
    state: dict[str, Any]
    disbursement: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# FastAPI Application & End-to-End Endpoints
# ---------------------------------------------------------------------------
def create_fastapi_app() -> FastAPI:
    api = FastAPI(
        title="Paytm Overlord — Trade-Verified Merchant Credit API",
        version="1.0.0",
    )

    @api.get("/")
    def serve_index():
        if not STATIC_INDEX.exists():
            raise HTTPException(status_code=404, detail="Frontend static/index.html not found.")
        return FileResponse(str(STATIC_INDEX), media_type="text/html")

    @api.get("/api/health")
    def health_check():
        gemini_on = _is_gemini_configured()
        return {
            "status": "ok",
            "gemini_configured": gemini_on,
            "extraction_mode": "gemini" if gemini_on else "deterministic_fallback",
            "safe_daily_deduction_ratio": SAFE_DAILY_DEDUCTION_RATIO,
        }

    @api.post("/api/run-preset")
    def api_run_preset(req: PresetRequest):
        key = req.preset.strip().lower()
        if key == "kirana":
            folder = KIRANA_DIR
        elif key == "electronics":
            folder = ELECTRONICS_DIR
        else:
            raise HTTPException(status_code=400, detail=f"Unknown preset: {req.preset}")

        state = run_overlord_pipeline(
            po_input=folder / "po.json",
            grn_input=folder / "grn.json",
            invoice_input=folder / "gst_invoice.json",
            daily_qr_volume=req.daily_qr_volume,
            db_path=_get_db_path(),
        )
        return _serialize_state(state)

    @api.post("/api/run-upload")
    async def api_run_upload(
        po_file: UploadFile = File(...),
        grn_file: UploadFile = File(...),
        invoice_file: UploadFile = File(...),
        daily_qr_volume: float = Form(15000.0),
    ):
        raw_files: dict[str, bytes] = {}
        for label, upload in (("PO", po_file), ("GRN", grn_file), ("invoice", invoice_file)):
            data = await upload.read(MAX_UPLOAD_BYTES + 1)
            if len(data) > MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"Uploaded {label} file exceeds 2 MB limit.",
                )
            raw_files[label] = data
        try:
            po_text = raw_files["PO"].decode("utf-8")
            grn_text = raw_files["GRN"].decode("utf-8")
            inv_text = raw_files["invoice"].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=400, detail="Uploaded files must be UTF-8 JSON or TXT.") from exc

        state = run_overlord_pipeline(
            po_input=po_text,
            grn_input=grn_text,
            invoice_input=inv_text,
            daily_qr_volume=float(daily_qr_volume),
            db_path=_get_db_path(),
        )
        return _serialize_state(state)

    @api.post("/api/recalculate")
    def api_recalculate(req: RecalculateRequest):
        try:
            return rank_nbfc_offers(
                verified_amount=req.verified_amount,
                daily_qr_volume=req.daily_qr_volume,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/disburse")
    def api_disburse(req: DisburseRequest):
        ranked = rank_nbfc_offers(
            verified_amount=req.verified_amount,
            daily_qr_volume=req.daily_qr_volume,
        )
        offers = ranked["offers"]
        chosen = offers[0]
        if req.selected_lender_id:
            for o in offers:
                if o["lender_id"] == req.selected_lender_id:
                    chosen = o
                    break

        if not chosen["within_safe_cap"]:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"{chosen['lender_name']} requires ₹{chosen['daily_soundbox_deduction']:,.2f}/day, "
                    f"which exceeds the 25% safe daily Soundbox cap of ₹{ranked['safe_daily_deduction_cap']:,.2f}/day."
                ),
            )

        receipt = simulate_closed_loop_disbursement(
            verified_trade_hash=req.verified_trade_hash,
            selected_offer=chosen,
            supplier_info=req.supplier,
            merchant_info=req.merchant,
        )
        if req.ledger_record_id is not None:
            record_disbursement_in_ledger(
                req.ledger_record_id,
                receipt,
                db_path=_get_db_path(),
            )
        return receipt

    @api.get("/api/ledger")
    def api_ledger(limit: int = 10):
        return get_recent_ledger_entries(db_path=_get_db_path(), limit=limit)

    @api.get("/api/pilot-metrics")
    def api_pilot_metrics():
        return get_pilot_metrics(db_path=_get_db_path())

    @api.post("/api/export-brief")
    def api_export_brief(req: ExportBriefRequest):
        md = generate_underwriting_brief_markdown(req.state, disbursement=req.disbursement)
        return PlainTextResponse(
            content=md,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="overlord_underwriting_brief.md"'},
        )

    return api


def _serialize_state(state: dict[str, Any]) -> dict[str, Any]:
    """Strip raw input Path objects so state is 100% JSON serializable."""
    return {
        "po_doc": state.get("po_doc"),
        "grn_doc": state.get("grn_doc"),
        "invoice_doc": state.get("invoice_doc"),
        "extraction_mode": state.get("extraction_mode"),
        "reconciliation_status": state.get("reconciliation_status"),
        "line_audit": state.get("line_audit"),
        "discrepancies": state.get("discrepancies"),
        "invoiced_amount": state.get("invoiced_amount"),
        "verified_amount": state.get("verified_amount"),
        "fraud_prevented_amount": state.get("fraud_prevented_amount"),
        "audit_summary": state.get("audit_summary"),
        "credit_decision": state.get("credit_decision"),
        "verified_trade_hash": state.get("verified_trade_hash"),
        "nbfc_result": state.get("nbfc_result"),
        "fraud_savings_report": state.get("fraud_savings_report"),
        "daily_qr_volume": state.get("daily_qr_volume"),
        "ledger_record_id": state.get("ledger_record_id"),
    }


# ---------------------------------------------------------------------------
# Mounted Gradio Workbench (/gradio)
# ---------------------------------------------------------------------------
def build_gradio_demo() -> gr.Blocks:
    def _run_preset_gr(preset: str, qr_vol: float):
        folder = KIRANA_DIR if preset == "kirana" else ELECTRONICS_DIR
        st = run_overlord_pipeline(
            po_input=folder / "po.json",
            grn_input=folder / "grn.json",
            invoice_input=folder / "gst_invoice.json",
            daily_qr_volume=qr_vol,
            db_path=_get_db_path(),
        )
        brief_md = generate_underwriting_brief_markdown(st)
        brief_file = Path(tempfile.gettempdir()) / "overlord_underwriting_brief.md"
        brief_file.write_text(brief_md, encoding="utf-8")
        return st, brief_md, str(brief_file)

    with gr.Blocks(title="Paytm Overlord — Gradio Workbench") as demo:
        gr.Markdown("# Paytm Overlord · Gradio Workbench\nFlagship Neo-Brutalist UI is live at `/`")
        qr_slider = gr.Slider(2000, 50000, value=15000, step=1000, label="Merchant Daily Paytm QR Volume (₹)")
        with gr.Row():
            btn_k = gr.Button("Load Kirana Clean Match (₹48,000)", variant="primary")
            btn_e = gr.Button("Load Electronics Overbill Fraud (₹1,20,000)", variant="stop")
        state_box = gr.State()
        md_out = gr.Markdown()
        dl_btn = gr.DownloadButton("Export NBFC Underwriting Brief (.md)")

        btn_k.click(lambda q: _run_preset_gr("kirana", q), inputs=[qr_slider], outputs=[state_box, md_out, dl_btn])
        btn_e.click(lambda q: _run_preset_gr("electronics", q), inputs=[qr_slider], outputs=[state_box, md_out, dl_btn])

    return demo


def build_app() -> FastAPI:
    api = create_fastapi_app()
    demo = build_gradio_demo()
    return gr.mount_gradio_app(api, demo, path="/gradio")


app = build_app()


def launch_app(host: str = "0.0.0.0", port: int | None = None) -> None:
    port = port or int(os.getenv("PORT", "7860"))
    _ensure_env_file()
    print(f"\nPaytm Overlord live at http://localhost:{port} (Gradio at http://localhost:{port}/gradio)\n")
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    launch_app()
