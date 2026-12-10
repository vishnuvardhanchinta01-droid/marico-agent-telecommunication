"""P1: call planning, stock allocation and pre-call briefs (FR-04 to FR-11).

All batch, no LLM (NFR-03). Every number in a brief carries the rule that produced it (NFR-20).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .crosssell import pick_cross_sell
from .data import DataStore, Retailer


@dataclass
class SkuEstimate:
    sku: str
    rate_per_day: float
    units_left: float          # can be negative: retailer likely out already
    days_cover: float
    cycle_demand: float
    suggested_raw: int
    cap_last: int
    stock: int
    suggested: int             # after caps (before allocation)
    price: float

    @property
    def value(self):
        return self.suggested * self.price


@dataclass
class Plan:
    eligible: list[str]
    excluded: dict[str, list[str]]
    priority: dict[str, float]
    requests: dict[str, dict[str, int]]          # rid -> sku -> requested qty (pre-allocation)
    allocation: dict[str, dict[str, int]]        # rid -> sku -> allocated qty
    briefs: dict[str, dict] = field(default_factory=dict)
    constrained_pairs: list[tuple[str, str]] = field(default_factory=list)

    def call_list(self, store=None, window: str | None = None) -> list[str]:
        """Eligible retailers, highest priority first (value of due SKUs x segment weight);
        optionally only those whose preferred window is `window`."""
        rids = sorted(self.eligible, key=lambda r: -self.priority[r])
        if window and store:
            rids = [r for r in rids if store.retailers[r].window == window]
        return rids


def eligibility(ret: Retailer, recent_call_days: int | None = None, cool_off: int = 3,
                pending_callback: bool = False) -> list[str]:
    """FR-04: reasons to NOT call. Empty list = eligible. Calling window is a scheduling slot,
    not an exclusion, at plan time: calls are placed only inside ret.window."""
    reasons = []
    if ret.dnc:
        reasons.append("do_not_call")
    if recent_call_days is not None and recent_call_days < cool_off and not pending_callback:
        reasons.append("cool_off")
    if not ret.history:
        reasons.append("no_purchase_history")
    return reasons


def in_window(ret: Retailer, hhmm: str) -> bool:
    start, end = ret.window.split("-")
    return start <= hhmm < end


def estimate_skus(store: DataStore, ret: Retailer, stock_fn=None) -> list[SkuEstimate]:
    """FR-05 and FR-10 per SKU in this retailer's history."""
    cfg = store.cfg["brief"]
    stock_fn = stock_fn or store.stock_units
    out = []
    for sku, h in ret.history.items():
        rate = h.avg_monthly / 30
        left = h.last_qty - rate * h.days_since
        cover = max(left, 0) / rate if rate else 999
        cycle = rate * ret.frequency_days
        raw = math.ceil(cycle - max(left, 0))
        cap_last = math.ceil(cfg["qty_cap_vs_last_order"] * h.last_qty)
        stock = stock_fn(ret.distributor, sku)
        p = store.products[sku]
        sug = min(max(raw, p.moq, cfg["min_suggested_units"]), cap_last, stock)
        out.append(SkuEstimate(sku, rate, left, cover, cycle, raw, cap_last, stock, max(sug, 0),
                               p.price))
    # rank: least cover first, then higher value (rank, never filter)
    out.sort(key=lambda e: (e.days_cover, -e.suggested * e.price))
    return out


def build_basket(store: DataStore, ret: Retailer, ests: list[SkuEstimate],
                 qty_override: dict[str, int] | None = None) -> list[dict]:
    """FR-08/FR-09: top SKUs until basket reaches ~Typical_Order_Value."""
    cfg = store.cfg["brief"]
    target = ret.typical_order_value * cfg["basket_target_ratio"]
    lines, total = [], 0.0
    for e in ests:
        if len(lines) >= cfg["max_skus"] or total >= target:
            break
        qty = e.suggested if qty_override is None else qty_override.get(e.sku, 0)
        # never let one line push the basket far past the typical order (overshoot cap)
        room = target * cfg["basket_overshoot_tolerance"] - total
        if qty * e.price > room:
            qty = min(qty, int(room // e.price))
        if qty < 1:
            continue
        h = ret.history[e.sku]
        lines.append({
            "sku": e.sku, "label": store.products[e.sku].label, "suggested_qty": qty,
            "last_qty": h.last_qty, "unit_price": e.price, "line_value": qty * e.price,
            "days_cover": round(e.days_cover, 1), "est_units_left": round(e.units_left, 1),
            "reason": (f"~{max(e.units_left,0):.0f} left, {e.days_cover:.0f} days cover; "
                       f"cycle {ret.frequency_days}d needs ~{e.cycle_demand:.0f}; "
                       f"capped at 1.2x last ({e.cap_last}) and stock"),
        })
        total += qty * e.price
    return lines


def plan_calls(store: DataStore, rule: str = "priority") -> Plan:
    """FR-04 to FR-07. rule='priority' allocates scarce stock by retailer priority;
    rule='fcfs' allocates in retailer-ID order (stand-in for call order) for comparison."""
    w = store.cfg["planning"]["segment_weight"]
    eligible, excluded, priority, requests = [], {}, {}, {}
    for rid, ret in store.retailers.items():
        reasons = eligibility(ret)
        if reasons:
            excluded[rid] = reasons
            continue
        eligible.append(rid)
        basket = build_basket(store, ret, estimate_skus(store, ret))
        requests[rid] = {l["sku"]: l["suggested_qty"] for l in basket}
        value = sum(l["line_value"] for l in basket)
        priority[rid] = round(value * w.get(ret.segment, 1.0), 2)          # FR-06

    # FR-07 allocation per distributor-SKU
    demand: dict[tuple[str, str], list[tuple[str, int]]] = {}
    for rid, req in requests.items():
        d = store.retailers[rid].distributor
        for sku, q in req.items():
            demand.setdefault((d, sku), []).append((rid, q))
    allocation = {rid: {} for rid in requests}
    constrained = []
    for (d, sku), reqs in demand.items():
        stock = store.stock_units(d, sku)
        if sum(q for _, q in reqs) > stock:
            constrained.append((d, sku))
        order = sorted(reqs, key=lambda x: -priority[x[0]]) if rule == "priority" \
            else sorted(reqs, key=lambda x: x[0])
        left = stock
        for rid, q in order:
            give = min(q, left)
            allocation[rid][sku] = give
            left -= give
    plan = Plan(eligible, excluded, priority, requests, allocation, constrained_pairs=constrained)
    return plan


def make_brief(store: DataStore, plan: Plan, rid: str) -> dict:
    """FR-08 to FR-11: the ONLY retailer data the LLM ever sees."""
    ret = store.retailers[rid]
    alloc = plan.allocation.get(rid, {})
    ests = estimate_skus(store, ret)
    lines = build_basket(store, ret, ests, qty_override=alloc)
    for l in lines:
        l["allocated_stock"] = alloc.get(l["sku"], 0)
    in_basket = {l["sku"] for l in lines}
    xs = pick_cross_sell(store, ret, in_cart=in_basket)
    provisional = any(store.stock[(ret.distributor, l["sku"])].provisional for l in lines)
    return {
        "retailer_id": rid, "retailer_name": ret.name, "city": ret.city,
        "language": ret.language, "distributor_id": ret.distributor,
        "calling_window": ret.window, "segment": ret.segment,
        "typical_order_value": ret.typical_order_value,
        "lines": lines, "basket_value": round(sum(l["line_value"] for l in lines), 2),
        "cross_sell": xs,
        "last_order_skus": {s: h.last_qty for s, h in ret.history.items()},
        "delivery_slot": "next distributor beat (placeholder)",
        "stock_provisional": provisional,
        "plan_reason": (f"priority {plan.priority.get(rid)}: basket value x segment weight "
                        f"({ret.segment}); {len(lines)} due SKUs"),
    }
