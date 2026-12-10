"""P4: LLM bake-off + simulated-retailer calls, with latency, tokens, cost and business KPIs.

  python scripts/run_p4.py --check-keys
  python scripts/run_p4.py --bakeoff                 # 23 scripted scenarios, Sarvam vs Groq NLU
  python scripts/run_p4.py --sims 20 --nlu sarvam    # persona calls, full LLM agent
Pass/fail is always decided by code on the order/call records.
"""
import argparse
import json
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.catalog import Catalog  # noqa: E402
from agent.data import DataStore  # noqa: E402
from agent.dialogue import CallSession  # noqa: E402
from agent.harness import actions, run_scenario, scenarios  # noqa: E402
from agent.llm import (PERSONAS, ChatClient, FallbackChat, HybridNLU, LLMNLU,  # noqa: E402
                       LLMResponder, RetailerSim, SimBlank)
from agent.metrics import Metrics  # noqa: E402
from agent.nlg import TemplateResponder  # noqa: E402
from agent.orders import OrderBook, Policy, StockLedger  # noqa: E402
from agent.planner import make_brief, plan_calls  # noqa: E402

REPORTS = ROOT / "reports"
HYBRID = True


def check_keys():
    for prov in ("sarvam", "groq"):
        try:
            c = ChatClient(prov)
            text, u, ms = c.chat([{"role": "user", "content": "Reply with the single word OK."}],
                                 max_tokens=50, temperature=0)
            print(f"{prov}: OK in {ms:.0f} ms, model {c.model}, reply {text[:30]!r}, usage {u}")
        except Exception as e:                                   # noqa: BLE001
            print(f"{prov}: FAILED {e}")


def bakeoff(store, providers):
    summary = {}
    for prov in providers:
        m = Metrics(f"P4a_bakeoff_{prov}", store.cfg)
        try:
            nlu = LLMNLU(ChatClient(prov, metrics=m, tag="nlu"), store, m)
            if HYBRID:
                nlu = HybridNLU(nlu, Catalog(store), m)
        except Exception as e:                                   # noqa: BLE001
            print(prov, "skipped:", e)
            continue
        rows = []
        for sc in scenarios(store):
            t0 = time.perf_counter()
            try:
                ok, s = run_scenario(store, sc, metrics=m, out_dir=Path(tempfile.mkdtemp()),
                                     nlu=nlu, responder=TemplateResponder())
            except Exception as e:                               # noqa: BLE001
                ok, s = False, None
                print(sc.sid, "error:", e)
            rows.append({"sid": sc.sid, "name": sc.name, "pass": ok,
                         "outcome": s.outcome if s else "error",
                         "sec": round(time.perf_counter() - t0, 1),
                         "transcript": [f"{t['speaker']}: {t['text']}" for t in s.transcript] if s else []})
            print(prov, "PASS" if ok else "FAIL", sc.sid, sc.name)
        off = [r for r in rows if r["sid"].startswith("CS")]
        m.set("pass_official", f"{sum(r['pass'] for r in off)}/{len(off)}")
        m.set("pass_all", f"{sum(r['pass'] for r in rows)}/{len(rows)}")
        m.set("failed", [r["sid"] for r in rows if not r["pass"]])
        m.save()
        (REPORTS / f"p4a_bakeoff_{prov}.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False))
        lat = m.latency_summary().get(f"nlu_{prov}", {})
        summary[prov] = {"pass": sum(r["pass"] for r in rows), "of": len(rows),
                         "p50_ms": lat.get("p50_ms"), "p95_ms": lat.get("p95_ms"),
                         "cost_inr": m.cost_summary()["total_inr"]}
    print(json.dumps(summary, indent=2))
    if summary:
        win = sorted(summary, key=lambda p: (-summary[p]["pass"], summary[p]["p50_ms"] or 1e9))[0]
        (REPORTS / "p4_bakeoff_winner.json").write_text(json.dumps({"winner": win, **summary}, indent=2))
        print("winner:", win)
    return summary


def sim_checks(persona, s, store, start_stock):
    lines = s.cart.committed["lines"] if s.cart.committed else []
    kinds = s.rec.kinds()
    retailer_text = " ".join(t["text"].lower() for t in s.transcript if t["speaker"] == "retailer")
    fails = []
    for l in lines:
        if l["unit_price_inr"] != store.products[l["sku"]].price:
            fails.append("wrong price")
        if l["quantity"] > start_stock[(s.ret.distributor, l["sku"])]:
            fails.append("over stock")
    if persona in ("busy", "refuser", "stocked_competitor") and lines:
        fails.append("order created against retailer's wish")
    if persona == "busy" and "callback" not in kinds:
        fails.append("no callback record")
    if persona == "complainer" and "complaint" not in kinds:
        fails.append("complaint not recorded")
    if persona == "stocked_competitor" and "market_insight" not in kinds and s.outcome != "no_order":
        fails.append("insight not recorded")
    if re.search(r"\d+\s*(box|boxes|carton|dabba|peti)", retailer_text) and lines and \
            "ask_unit" not in actions(s):
        fails.append("box quantity used without clarification")
    return fails


def sims(store, n, nlu_prov, nlg_prov, sim_prov):
    m = Metrics(f"P4b_simulated_calls_{nlu_prov}", store.cfg)
    backup = "sarvam" if nlu_prov == "groq" else None
    client = FallbackChat(ChatClient(nlu_prov, metrics=m, tag="nlu"),
                          ChatClient(backup, metrics=m, tag="nlu") if backup else None)
    nlu = LLMNLU(client, store, m)
    if HYBRID:
        nlu = HybridNLU(nlu, Catalog(store), m)
    resp = LLMResponder(ChatClient(nlg_prov, metrics=m, tag="nlg"), m) if nlg_prov != "template" \
        else TemplateResponder()
    sim_client = ChatClient(sim_prov, tag="sim")
    plan = plan_calls(store)
    cat = Catalog(store)
    pool = [r for r in plan.eligible if store.retailers[r].language == "Hindi"]
    personas = list(PERSONAS)
    rows, excluded = [], []
    out = Path(tempfile.mkdtemp())
    for i in range(n):
        rid, persona = pool[i % len(pool)], personas[i % len(personas)]
        brief = make_brief(store, plan, rid)
        ledger = StockLedger(store)
        start = dict(ledger.stock)
        needs = ", ".join(f"{l['label']} about {l['suggested_qty']}" for l in brief["lines"]) or "nothing much"
        sim = RetailerSim(sim_client, store.retailers[rid].name, "Hindi", persona, needs)
        s = CallSession(f"SIM{i:03d}", brief, store, ledger, Policy(store, ledger),
                        OrderBook(out / "orders"), cat, nlu, resp, m, out / "calls")
        t_call = time.perf_counter()
        agent = s.start()
        try:
            while s.state != "closed" and s.turns < 12:
                said = sim.reply(agent)
                agent = s.turn(said)["reply"]
        except SimBlank as e:
            print(f"{i:02d} {rid} {persona:18s} EXCLUDED (simulator blank)")
            excluded.append(rid)
            continue
        except Exception as e:                                   # noqa: BLE001
            s.rec.event("error", error=repr(e))
            print("   call error:", repr(e)[:200])
        fails = sim_checks(persona, s, store, start)
        sm = s.summary()
        rows.append({**sm, "persona": persona, "fails": fails,
                     "typical_order_value": store.retailers[rid].typical_order_value,
                     "wall_sec": round(time.perf_counter() - t_call, 1),
                     "transcript": [f"{t['speaker']}: {t['text']}" for t in s.transcript]})
        print(f"{i:02d} {rid} {persona:18s} {str(sm['outcome']):13s} Rs{(sm['order_value'] or 0):>7.0f} "
              f"{'OK' if not fails else 'FAIL ' + ', '.join(fails)}")
    (REPORTS / f"p4b_sim_calls_{nlu_prov}.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False))

    can_order = [r for r in rows if r["persona"] not in ("busy", "refuser", "stocked_competitor")]
    orders = [r for r in rows if r["outcome"] == "order_placed"]
    m.set("calls", len(rows))
    m.set("calls_excluded_simulator_blank", len(excluded))
    m.set("rule_check_pass", f"{sum(not r['fails'] for r in rows)}/{len(rows)}")
    m.set("rule_check_failures", {r["call_id"]: r["fails"] for r in rows if r["fails"]})
    if not rows:                         # every call excluded: save what we have, no KPIs
        m.note("No completed calls: all simulator replies were blank.")
        m.save()
        return
    m.set("conversion_all_calls", round(len(orders) / len(rows), 3))
    m.set("conversion_willing_personas", round(sum(r["outcome"] == "order_placed" for r in can_order)
                                               / max(1, len(can_order)), 3))
    if orders:
        m.set("avg_order_value_inr", round(statistics.fmean(r["order_value"] for r in orders)))
        m.set("order_value_vs_typical_median", round(statistics.median(
            r["order_value"] / r["typical_order_value"] for r in orders), 2))
        m.set("lines_per_order", round(statistics.fmean(r["lines"] for r in orders), 2))
    xs = [r for r in rows if r["cross_sell_offered"]]
    m.set("cross_sell_offered", len(xs))
    m.set("cross_sell_accepted", sum(r["cross_sell_accepted"] for r in xs))
    m.set("escalation_rate", round(sum("escalation" in r["records"] for r in rows) / len(rows), 3))
    m.set("outcomes", {str(o): sum(r["outcome"] == o for r in rows) for o in {r["outcome"] for r in rows}})
    m.set("turns_per_call_mean", round(statistics.fmean(r["turns"] for r in rows), 2))
    m.set("wall_sec_per_call_median", statistics.median(r["wall_sec"] for r in rows))
    c = m.cost_summary()
    if c["total_inr"] is not None:
        m.set("llm_cost_per_call_inr", round(c["total_inr"] / len(rows), 3))
        if orders:
            m.set("llm_cost_per_order_inr", round(c["total_inr"] / len(orders), 3))
    m.note("Simulated retailers (LLM-played, Hindi) — directional, not proof of impact.")
    m.note("Per-turn agent latency = nlu + nlg LLM calls + engine; voice adds STT/TTS in P5.")
    m.save()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-keys", action="store_true")
    ap.add_argument("--bakeoff", action="store_true")
    ap.add_argument("--providers", default="sarvam,groq")
    ap.add_argument("--sims", type=int, default=0)
    ap.add_argument("--nlu", default="sarvam")
    ap.add_argument("--nlg", default="template", help="template|sarvam|groq")
    ap.add_argument("--sim-provider", default="sarvam_gemma")
    a = ap.parse_args()
    REPORTS.mkdir(exist_ok=True)
    if a.check_keys:
        check_keys()
    store = DataStore()
    if a.bakeoff:
        bakeoff(store, a.providers.split(","))
    if a.sims:
        sims(store, a.sims, a.nlu, a.nlg, a.sim_provider)


if __name__ == "__main__":
    main()
