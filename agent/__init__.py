"""Paytm Overlord agent package: 3-way trade reconciliation & NBFC credit engine."""

from agent.credit_engine import (
    NBFC_PARTNERS,
    SAFE_DAILY_DEDUCTION_RATIO,
    generate_verified_trade_hash,
    rank_nbfc_offers,
    simulate_closed_loop_disbursement,
)
from agent.graph import (
    build_overlord_graph,
    generate_underwriting_brief_markdown,
    get_recent_ledger_entries,
    record_disbursement_in_ledger,
    run_overlord_pipeline,
)

__all__ = [
    "NBFC_PARTNERS",
    "SAFE_DAILY_DEDUCTION_RATIO",
    "build_overlord_graph",
    "generate_underwriting_brief_markdown",
    "generate_verified_trade_hash",
    "get_recent_ledger_entries",
    "rank_nbfc_offers",
    "record_disbursement_in_ledger",
    "run_overlord_pipeline",
    "simulate_closed_loop_disbursement",
]
