"""Escalation triggers and non-order records (FR-35 to FR-37, FR-43)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

ESCALATE_INTENTS = {"wants_human": "retailer asked for a person",
                    "complaint": "complaint about a previous order",
                    "discount_request": "discount or scheme requested (agent cannot grant)"}


class EscalationTracker:
    def __init__(self, cfg: dict):
        self.max_fail = cfg["policy"]["max_failed_clarifications"]
        self.failed: dict[str, int] = {}
        self.low_conf = 0
        self.annoyed = 0

    def clarification_failed(self, item: str) -> bool:
        self.failed[item] = self.failed.get(item, 0) + 1
        return self.failed[item] >= self.max_fail

    def check(self, intent: str | None, signals: set[str], stt_confidence: float | None = None,
              outlier_order: bool = False) -> str | None:
        """Return an escalation reason, or None. Called once per retailer turn."""
        if intent in ESCALATE_INTENTS:
            return ESCALATE_INTENTS[intent]
        for s in ("wants_human", "complaint", "discount_request"):
            if s in signals:
                return ESCALATE_INTENTS[s]
        if stt_confidence is not None and stt_confidence < 0.5:
            self.low_conf += 1
            if self.low_conf >= 2:
                return "speech unclear on repeated turns"
        if "annoyed" in signals:
            self.annoyed += 1
            if self.annoyed >= 2:
                return "retailer annoyed on two turns"
        if any(v >= 4 for v in self.failed.values()):
            return "three failed clarifications on the same item"
        if outlier_order:
            return "outlier order needs a human check"
        return None


class CallRecords:
    """Everything a call produces besides the order: one JSON log per call."""

    def __init__(self, call_id: str, retailer_id: str, out_dir: Path | None = None):
        self.dir = out_dir or ROOT / "outputs" / "calls"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.log = {"call_id": call_id, "retailer_id": retailer_id,
                    "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "plan_reason": None, "recommendations_offered": [], "accepted": [],
                    "refused": [], "signals": [], "events": [], "records": [],
                    "outcome": None}

    def event(self, kind: str, **data):
        self.log["events"].append({"kind": kind, **data})

    def record(self, kind: str, **data):
        """kind: callback | complaint | escalation | dnc_request | market_insight | wrong_person"""
        rec = {"type": kind, "retailer_id": self.log["retailer_id"],
               "call_id": self.log["call_id"],
               "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **data}
        self.log["records"].append(rec)
        return rec

    def kinds(self) -> set[str]:
        return {r["type"] for r in self.log["records"]}

    def close(self, outcome: str):
        self.log["outcome"] = outcome
        (self.dir / f"{self.log['call_id']}.json").write_text(json.dumps(self.log, indent=2))
        return self.log
