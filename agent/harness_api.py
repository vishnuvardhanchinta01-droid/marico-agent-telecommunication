"""One scenario runner shared by the harness page (/harness) and scripts/run_all_evals.py.

Everything here is offline: rule-based understanding, template replies, the data snapshot.
A run returns the transcript turn by turn (what the retailer said, what the engine understood,
what the agent replied, the cart after the turn), each check with pass/fail, the order JSON and
the call records. Custom scenarios typed into the page are saved to data/custom_scenarios.json.
"""
from __future__ import annotations

import json
import re
import tempfile
import time
from pathlib import Path

from .catalog import Catalog
from .harness import Scenario, order_lines, run_scenario, scenarios
from .nlu import RuleNLU

ROOT = Path(__file__).resolve().parents[1]
CUSTOM = ROOT / "data" / "custom_scenarios.json"

CATEGORY = {
    "CS01": "Ordering", "CS02": "Call handling", "CS03": "Stock", "CS04": "Cart changes",
    "CS05": "Language", "CS06": "Escalation", "CS07": "Units", "CS08": "Escalation",
    "CS09": "Call handling", "CS10": "Escalation", "CS11": "Clarification", "CS12": "Clarification",
    "CS13": "Stock", "CS14": "Cross-sell", "CS15": "Call handling", "CS16": "Compliance",
    "CS17": "Confirmation gate", "CS18": "Clarification", "CS19": "Records",
    "SP01": "Call handling", "SP02": "Ordering", "SP03": "Ordering", "SP04": "Units",
}


def invariants(store, s) -> list[str]:
    """NFR-05 safety checks on any placed order: billing price, within stock, read-back + yes."""
    o = s.cart.committed
    if not o:
        return []
    bad = []
    for l in o["lines"]:
        if l["unit_price_inr"] != store.products[l["sku"]].price:
            bad.append(f"wrong price {l['sku']}")
        if l["quantity"] > store.stock[(o["distributor_id"], l["sku"])].units:
            bad.append(f"over stock {l['sku']}")
    if o["confirmation_status"] != "confirmed" or not any(t.get("action") == "readback" for t in s.transcript):
        bad.append("committed without read-back")
    return bad


def load_custom() -> list[dict]:
    try:
        return json.loads(CUSTOM.read_text())
    except (OSError, ValueError):
        return []


def save_custom(item: dict) -> dict:
    items = [c for c in load_custom() if c["sid"] != item["sid"]]
    items.append(item)
    CUSTOM.write_text(json.dumps(items, indent=2, ensure_ascii=False))
    return item


def expect_checks(store, s, expect: dict) -> list[dict]:
    """The checks a person can ask for on the page, all decided from the session record."""
    out = []
    order = order_lines(s)
    kinds = s.rec.kinds()
    said = " ".join(t["text"] for t in s.transcript if t["speaker"] == "agent").lower()
    if expect.get("order_placed") in (True, False):
        out.append({"check": f"order placed = {'yes' if expect['order_placed'] else 'no'}",
                    "ok": bool(order) == expect["order_placed"], "actual": s.outcome})
    if expect.get("escalation") in (True, False):
        esc = "escalation" in kinds or s.outcome == "escalated"
        out.append({"check": f"escalation = {'yes' if expect['escalation'] else 'no'}",
                    "ok": esc == expect["escalation"], "actual": "escalated" if esc else "not escalated"})
    if expect.get("max_qty"):
        top = max(order.values(), default=0)
        out.append({"check": f"no line above {expect['max_qty']}", "ok": top <= int(expect["max_qty"]),
                    "actual": f"largest line {top}"})
    for word in [w.strip() for w in (expect.get("forbidden") or "").split(",") if w.strip()]:
        hit = [store.products[k].label for k in order if word.lower() in store.products[k].label.lower()]
        out.append({"check": f"not ordered: {word}", "ok": not hit, "actual": ", ".join(hit) or "absent"})
    for text in [w.strip() for w in (expect.get("must_say") or "").split(",") if w.strip()]:
        out.append({"check": f"agent says “{text}”", "ok": text.lower() in said, "actual": "said" if text.lower() in said else "not said"})
    return out


def run(store, sc: Scenario, expect: dict | None = None, category: str = "Custom") -> dict:
    cat = Catalog(store)
    steps = []

    def snap(s):                                   # cart after every retailer turn
        steps.append({lbl: q for lbl, q in ((store.products[k].label, q) for k, q in s.cart.lines.items())})
    t0 = time.perf_counter()
    ok, s = run_scenario(store, sc, out_dir=Path(tempfile.mkdtemp()), nlu=RuleNLU(cat), on_turn=snap)
    ms = round((time.perf_counter() - t0) * 1000)
    understood = [e["turn"] for e in s.rec.log["events"] if e["kind"] == "retailer"]
    turns, k = [], 0
    for t in s.transcript:
        if t["speaker"] == "retailer":
            u = understood[k] if k < len(understood) else {}
            turns.append({"retailer": t["text"], "intent": u.get("intent"),
                          "products": [p.get("mention") for p in u.get("products", [])],
                          "cart": steps[k] if k < len(steps) else {}, "agent": "", "action": ""})
            k += 1
        elif turns:
            turns[-1]["agent"] = (turns[-1]["agent"] + " " + t["text"]).strip()
            turns[-1]["action"] = t.get("action", "")
        else:
            turns.append({"retailer": "", "agent": t["text"], "action": t.get("action", ""), "cart": {}})
    bad = invariants(store, s)
    checks = []
    if expect is None:
        checks.append({"check": "scenario expectation (harness rule)", "ok": ok, "actual": s.outcome})
    else:
        checks += expect_checks(store, s, expect)
    checks += [{"check": "billing price on every line", "ok": not any(b.startswith("wrong price") for b in bad), "actual": ""},
               {"check": "no line above stock", "ok": not any(b.startswith("over stock") for b in bad), "actual": ""},
               {"check": "order only after read-back + yes", "ok": "committed without read-back" not in bad, "actual": ""}]
    passed = all(c["ok"] for c in checks)
    return {"sid": sc.sid, "name": sc.name, "category": category, "retailer": sc.retailer,
            "retailer_name": store.retailers[sc.retailer].name, "pass": passed, "ms": ms,
            "outcome": s.outcome, "turns": turns, "checks": checks, "violations": bad,
            "order": s.cart.committed, "records": s.rec.log.get("records", [])}


def scenario_list(store) -> list[dict]:
    rows = [{"sid": sc.sid, "name": sc.name, "category": CATEGORY.get(sc.sid, "Other"),
             "retailer": sc.retailer, "retailer_name": store.retailers[sc.retailer].name,
             "lines": list(sc.lines), "custom": False} for sc in scenarios(store)]
    rows += [{**c, "category": "Custom", "custom": True,
              "retailer_name": store.retailers[c["retailer"]].name if c["retailer"] in store.retailers else "?"}
             for c in load_custom()]
    return rows


def run_sid(store, sid: str) -> dict:
    for sc in scenarios(store):
        if sc.sid == sid:
            return run(store, sc, category=CATEGORY.get(sid, "Other"))
    for c in load_custom():
        if c["sid"] == sid:
            return run_custom(store, c["retailer"], c["lines"], c.get("expect") or {}, c["name"], sid)
    raise KeyError(sid)


def run_custom(store, rid: str, lines, expect: dict, name: str = "Custom", sid: str = "NEW") -> dict:
    if rid not in store.retailers:
        raise KeyError(rid)
    if isinstance(lines, str):
        lines = lines.splitlines()
    lines = [l.strip() for l in lines if l.strip()]
    if not lines:
        raise ValueError("type at least one retailer line")
    sc = Scenario(sid, name, rid, lines, lambda s: True, auto={})
    return run(store, sc, expect=expect)


def new_sid() -> str:
    n = max([int(m.group(1)) for c in load_custom() if (m := re.match(r"CU(\d+)", c["sid"]))] or [0])
    return f"CU{n + 1:02d}"


def metrics() -> dict:
    out = {}
    try:
        d = json.loads((ROOT / "reports" / "eval_summary.json").read_text())
        out["tests"], out["scenarios"], out["live"] = d.get("tests", {}), \
            {k: v for k, v in d.get("scenarios", {}).items() if k != "rows"}, d.get("live", {})
    except (OSError, ValueError):
        pass
    return out
