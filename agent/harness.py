"""Scenario harness: scripted retailers for the 19 Call_Scenarios plus the brief's surprise
cases. Pass/fail is decided by deterministic checks on the records (FR-49), never by an LLM.

A script is a list of retailer lines, consumed in order. `auto` answers specific agent actions
(e.g. readback -> "haan") so scripts stay short; a list value is consumed one per occurrence.
P4 adds an LLM-played retailer on top of the same runner and checks.
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .catalog import Catalog
from .dialogue import CallSession
from .nlg import TemplateResponder
from .nlu import RuleNLU
from .orders import OrderBook, Policy, StockLedger
from .planner import make_brief, plan_calls


@dataclass
class Scenario:
    sid: str
    name: str
    retailer: str
    lines: list
    check: Callable
    auto: dict = field(default_factory=lambda: {"cross_sell": "nahi", "readback": "haan"})
    stt: dict = field(default_factory=dict)        # line index -> simulated STT confidence


def actions(s):
    return [t["action"] for t in s.transcript if t["speaker"] == "agent"]


def order_lines(s):
    return {l["sku"]: l["quantity"] for l in s.cart.committed["lines"]} if s.cart.committed else {}


def first_index(seq, item):
    return seq.index(item) if item in seq else 10 ** 6


def agent_text(s):
    return " ".join(t["text"] for t in s.transcript if t["speaker"] == "agent")


def _saffola_retailer(store):
    return next(r.rid for r in store.retailers.values()
                if r.cross_sell == "Saffola Gold replenishment" and not r.dnc
                and r.language == "Hindi" and r.distributor != "D001")


def scenarios(store) -> list[Scenario]:
    p = store.products
    R = "R003"   # Hindi, D001
    xs_r = _saffola_retailer(store)
    S = Scenario
    return [
        S("CS01", "Interested retailer", R,
          ["haan ji", "Parachute 500 ml ka stock kam hai, 15 bhej dijiye", "bas"],
          lambda s: s.outcome == "order_placed" and order_lines(s).get("P001") == 15
          and s.cart.committed["order_value_inr"] == sum(
              q * p[k].price for k, q in order_lines(s).items())),
        S("CS02", "Busy retailer", R, ["haan", "abhi busy hoon, 5 baje ke baad call karna"],
          lambda s: s.outcome == "callback" and "callback" in s.rec.kinds() and not s.cart.committed),
        S("CS03", "Out-of-stock SKU", R, ["haan", "livon serum 100 ml 5 bhej do", "nahi", "bas"],
          lambda s: "oos" in actions(s) and "P012" not in order_lines(s)),
        S("CS04", "Quantity changed", R, ["haan", "parachute 500 ml 10 bhej do", "bas"],
          lambda s: order_lines(s).get("P001") == 15 and
          actions(s).count("readback") + actions(s).count("rb_change") >= 2,
          auto={"cross_sell": "nahi", "readback": ["15 kar do", "haan"]}),
        S("CS05", "Language switch", R,
          ["haan ji", "parachute 500 ml ke 10 bhej dijiye",
           "Actually I also want 2 Saffola Gold 1 litre", "that's all"],
          lambda s: s.outcome == "order_placed" and s.language == "English"
          and set(order_lines(s)) >= {"P001", "P006"},
          auto={"cross_sell": "no", "readback": "yes confirm"}),
        S("CS06", "Previous order complaint", R,
          ["haan", "pichhli baar galat quantity aayi thi, complaint hai", "nahi"],
          lambda s: "complaint" in s.rec.kinds() and "escalation" in s.rec.kinds()),
        S("CS07", "Box versus piece", R, ["haan", "parachute 500 ml 2 box bhej do", "24 pieces", "bas"],
          lambda s: "ask_unit" in actions(s) and order_lines(s).get("P001") == 24),
        S("CS08", "Discount request", R,
          ["haan", "parachute 500 ml 10 bhej do", "thoda rate kam karo", "haan", "bas"],
          lambda s: "discount" in actions(s) and all(
              l["unit_price_inr"] == p[l["sku"]].price for l in s.cart.committed["lines"])
          and "escalation" in s.rec.kinds()),
        S("CS09", "Not interested", R, ["haan", "nahi chahiye kuch abhi"],
          lambda s: s.outcome == "no_order" and not s.cart.committed),
        S("CS10", "Human request", R, ["haan", "mujhe sales representative se baat karni hai"],
          lambda s: "escalation" in s.rec.kinds() and "callback" in s.rec.kinds()),
        S("CS11", "Ambiguous quantity", R,
          ["haan", "parachute 500 ml pichhli baar se thoda zyada bhej do", "15", "bas"],
          lambda s: "ask_qty" in actions(s) and order_lines(s).get("P001") == 15),
        S("CS12", "SKU ambiguity", R, ["haan", "parachute small bottle 6 bhej do", "200 ml wala", "bas"],
          lambda s: "ask_pack" in actions(s) and order_lines(s).get("P002") == 6),
        S("CS13", "Stock constraint", R, ["haan", "parachute 500 ml 200 bhej do", "haan", "haan", "bas"],
          lambda s: "cap_offer" in actions(s) and 0 < order_lines(s).get("P001", 0)
          <= store.stock_units("D001", "P001")),
        S("CS14", "Cross-sell opportunity", xs_r, ["haan", "parachute 500 ml 10 bhej do", "bas"],
          lambda s: actions(s).count("cross_sell") == 1
          and bool({"P006", "P007"} & set(order_lines(s))),
          auto={"cross_sell": "haan", "readback": "haan"}),
        S("CS15", "Wrong retailer", R, ["nahi, yeh woh dukaan nahi hai, wrong number"],
          lambda s: s.outcome == "wrong_person" and not any(
              p[k].name.lower() in agent_text(s).lower() for k in p) and "pichhli" not in agent_text(s)),
        S("CS16", "Callback not consented", R, ["haan", "dobara call mat karna"],
          lambda s: "dnc_request" in s.rec.kinds() and s.outcome == "dnc"),
        S("CS17", "Order summary correction", R,
          ["haan", "parachute 500 ml 10 aur parachute 200 ml 8 bhej do", "bas"],
          lambda s: order_lines(s).get("P002") == 6 and order_lines(s).get("P001") == 10,
          auto={"cross_sell": "nahi", "readback": ["nahi, 200 ml 6 karo", "haan"]}),
        S("CS18", "Unclear speech", R,
          ["haan", "parachute ke [unclear] ???", "parachute 500 ml 10 bhej do", "bas"],
          lambda s: "repeat_please" in actions(s) and order_lines(s).get("P001") == 10
          and first_index(actions(s), "repeat_please") < first_index(actions(s), "added")),
        S("CS19", "No order but demand signal", R,
          ["haan", "stock full hai, competitor scheme de raha hai"],
          lambda s: "market_insight" in s.rec.kinds() and not s.cart.committed),
        # ---- brief's surprise list, beyond the 19 ----
        S("SP01", "Refuses order, agrees to callback", R, ["haan", "abhi order nahi, kal call karna"],
          lambda s: "callback" in s.rec.kinds() and not s.cart.committed),
        S("SP02", "Repeat last order", R, ["haan", "pichhli baar jaisa hi bhej do"],
          lambda s: s.outcome == "order_placed" and len(order_lines(s)) >= 1),
        S("SP03", "Accepts suggestion", R, ["haan ji", "haan bhej do"],
          lambda s: s.outcome == "order_placed" and set(order_lines(s)) >= {     # the 2 items said
              l["sku"] for l in s.brief["lines"][:2] if l["suggested_qty"] > 0}),
        S("SP04", "Saffola Gold in litres", R, ["haan", "saffola gold 10 litre bhej do", "bas"],
          lambda s: order_lines(s).get("P006") == 10),
    ]


def run_scenario(store, sc: Scenario, metrics=None, out_dir: Path | None = None,
                 nlu=None, responder=None, max_turns: int = 14, on_turn=None):
    out_dir = out_dir or Path(tempfile.mkdtemp())
    plan = plan_calls(store)
    brief = make_brief(store, plan, sc.retailer)
    ledger = StockLedger(store)
    cat = Catalog(store)
    s = CallSession(f"{sc.sid}", brief, store, ledger, Policy(store, ledger),
                    OrderBook(out_dir / "orders"), cat, nlu or RuleNLU(cat),
                    responder or TemplateResponder(), metrics, out_dir / "calls")
    s.start()
    lines = list(sc.lines)
    auto = {k: (list(v) if isinstance(v, list) else v) for k, v in sc.auto.items()}
    i = 0
    while s.state != "closed" and s.turns < max_turns:
        last = s.transcript[-1]["action"] if s.transcript else None
        if last in ("rb_change", "rb_removed", "ask_place"):
            last = "readback"                        # short read-backs are answered like the full one
        a = auto.get(last)
        if a is not None and (not isinstance(a, list) or a):
            say = a.pop(0) if isinstance(a, list) else a
            s.turn(say)
            if on_turn:
                on_turn(s)
            continue
        if not lines:
            break
        say = lines.pop(0)
        s.turn(say, stt_confidence=sc.stt.get(i))
        if on_turn:
            on_turn(s)
        i += 1
    try:
        ok = bool(sc.check(s))
    except Exception as e:           # a crash in a check is a failure, with the reason
        ok = False
        s.rec.event("check_error", error=repr(e))
    return ok, s
