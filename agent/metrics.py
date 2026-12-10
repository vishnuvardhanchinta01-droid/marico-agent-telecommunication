"""Metrics recorder used by every phase.

Three kinds of numbers per phase:
  - latency: timings of named operations (ms), summarised as n / mean / p50 / p95 / max
  - cost:    usage units x unit price from config (unknown price -> cost reported as None)
  - business/quality: any named value (counts, ratios, rates)

Each phase writes reports/metrics_<phase>.json, and reports/metrics_summary.md
collects all phases into one table.
"""
from __future__ import annotations

import json
import statistics
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"


def _pct(values, q):
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


class Metrics:
    def __init__(self, phase: str, config: dict | None = None):
        self.phase = phase
        self.cost_prices = (config or {}).get("costs_inr", {})
        self.timings: dict[str, list[float]] = {}
        self.values: dict[str, object] = {}
        self.usage: dict[str, float] = {}
        self.notes: list[str] = []

    # ---- latency ----
    @contextmanager
    def timer(self, name: str):
        t0 = time.perf_counter()
        try:
            yield
        finally:
            self.timings.setdefault(name, []).append((time.perf_counter() - t0) * 1000)

    def add_timing(self, name: str, ms: float):
        self.timings.setdefault(name, []).append(ms)

    def latency_summary(self):
        out = {}
        for k, v in self.timings.items():
            out[k] = {
                "n": len(v),
                "mean_ms": round(statistics.fmean(v), 3),
                "p50_ms": round(_pct(v, 0.5), 3),
                "p95_ms": round(_pct(v, 0.95), 3),
                "max_ms": round(max(v), 3),
            }
        return out

    # ---- cost ----
    def add_usage(self, unit: str, amount: float):
        """unit must match a key in config costs_inr, e.g. stt_per_minute (amount in minutes)."""
        self.usage[unit] = self.usage.get(unit, 0) + amount

    def cost_summary(self):
        lines, total, complete = {}, 0.0, True
        for unit, amount in self.usage.items():
            price = self.cost_prices.get(unit)
            if price is None:
                complete = False
                lines[unit] = {"usage": amount, "price_inr": None, "cost_inr": None}
            else:
                # *_per_1k_* prices are per 1000 units
                cost = amount * price / (1000 if "_per_1k_" in unit else 1)
                total += cost
                lines[unit] = {"usage": amount, "price_inr": price, "cost_inr": round(cost, 4)}
        return {"lines": lines, "total_inr": round(total, 4) if complete else None,
                "complete": complete}

    # ---- business / quality ----
    def set(self, name: str, value):
        self.values[name] = value

    def note(self, text: str):
        self.notes.append(text)

    # ---- output ----
    def to_dict(self):
        return {
            "phase": self.phase,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "latency": self.latency_summary(),
            "cost": self.cost_summary(),
            "values": self.values,
            "notes": self.notes,
        }

    def save(self):
        REPORTS.mkdir(exist_ok=True)
        path = REPORTS / f"metrics_{self.phase}.json"
        path.write_text(json.dumps(self.to_dict(), indent=2, default=str))
        write_summary()
        return path


def write_summary():
    """One markdown table per phase, from every metrics_*.json present."""
    parts = ["# Phase metrics summary\n",
             "Generated from reports/metrics_*.json. Latency in ms. "
             "Simulated results are directional, not proof of impact.\n"]
    for f in sorted(REPORTS.glob("metrics_*.json")):
        d = json.loads(f.read_text())
        parts.append(f"\n## {d['phase']}\n")
        if d["latency"]:
            parts.append("\n| Operation | n | p50 | p95 | max |\n| --- | --- | --- | --- | --- |")
            for k, v in d["latency"].items():
                parts.append(f"| {k} | {v['n']} | {v['p50_ms']} | {v['p95_ms']} | {v['max_ms']} |")
        c = d["cost"]
        if c["lines"]:
            parts.append("\n| Cost item | Usage | Price (INR) | Cost (INR) |\n| --- | --- | --- | --- |")
            for k, v in c["lines"].items():
                parts.append(f"| {k} | {v['usage']} | {v['price_inr']} | {v['cost_inr']} |")
            parts.append(f"\nTotal cost: {c['total_inr'] if c['complete'] else 'unknown (prices not set)'}")
        if d["values"]:
            parts.append("\n| Metric | Value |\n| --- | --- |")
            for k, v in d["values"].items():
                if isinstance(v, (dict, list)):
                    v = json.dumps(v)
                parts.append(f"| {k} | {v} |")
        for n in d["notes"]:
            parts.append(f"\n- {n}")
    (REPORTS / "metrics_summary.md").write_text("\n".join(parts) + "\n")
