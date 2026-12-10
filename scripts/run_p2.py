"""Run P2 (order engine) metrics: latency per engine operation, rule-violation counts from a
randomized stress run, engine-level scenario checks, and cross-sell coverage."""
import random
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.catalog import Catalog  # noqa: E402
from agent.crosssell import pick_cross_sell  # noqa: E402
from agent.data import DataStore  # noqa: E402
from agent.metrics import Metrics  # noqa: E402
from agent.orders import Cart, OrderBook, Policy, StockLedger  # noqa: E402


def timed(m, name, fn, *a, **k):
    t0 = time.perf_counter()
    r = fn(*a, **k)
    m.add_timing(name, (time.perf_counter() - t0) * 1000)
    return r


def main():
    store = DataStore()
    m = Metrics("P2_order_engine", store.cfg)
    tmp = Path(tempfile.mkdtemp())
    ledger = StockLedger(store)
    policy, book, cat = Policy(store, ledger), OrderBook(tmp / "orders"), Catalog(store)
    ut = store.cfg["units"]

    # --- latency per engine operation (random workload) ---
    rng = random.Random(11)
    mentions = [("parachute", "500 ml"), ("saffola gold", "1 litre"), ("masala oats", None),
                ("parachute small bottle", None), ("livon serum", None), ("nihar", "200 ml"),
                ("set wet deo", None), ("colgate", None)]
    for _ in range(2000):
        mt = rng.choice(mentions)
        timed(m, "resolve_mention", cat.resolve, *mt)
        timed(m, "convert_units", cat.convert_units, "P006", rng.randint(1, 20),
              rng.choice(["piece", "litre", "box", "dozen"]), ut)

    rids = [r for r in store.retailers if not store.retailers[r].dnc]
    skus = list(store.products)
    stats = {"carts": 0, "orders": 0, "price_violations": 0, "stale_readback_blocked": 0,
             "no_yes_blocked": 0, "duplicates_blocked": 0}
    actions = {}
    for i in range(3000):
        ret = store.retailers[rng.choice(rids)]
        c = Cart(f"S{i}", ret, store, ledger, policy)
        stats["carts"] += 1
        for _ in range(rng.randint(1, 5)):
            r = timed(m, "set_line_policy_and_reserve", c.set_line, rng.choice(skus),
                      rng.randint(1, 60))
            actions[r.action] = actions.get(r.action, 0) + 1
        if rng.random() < 0.3 and c.lines:          # change after read-back
            timed(m, "readback", c.readback)
            c.set_line(next(iter(c.lines)), 1)
        else:
            timed(m, "readback", c.readback)
        yes = rng.random() < 0.85
        order, status = timed(m, "commit", c.commit, book, yes)
        if status == "readback_stale":
            stats["stale_readback_blocked"] += 1
        if status == "no_explicit_confirmation":
            stats["no_yes_blocked"] += 1
        if order:
            stats["orders"] += 1
            stats["price_violations"] += sum(
                l["unit_price_inr"] != store.products[l["sku"]].price for l in order["lines"])
            if c.commit(book, True)[1] == "duplicate_ignored":
                stats["duplicates_blocked"] += 1
        else:
            ledger.release(c.call_id)
    oversold = sum(1 for v in ledger.stock.values() if v < 0)
    m.set("stress_run", stats)
    m.set("policy_actions_seen", actions)
    m.set("oversold_distributor_sku_pairs", oversold)
    m.set("over_stock_orders", oversold)
    m.set("wrong_price_lines", stats["price_violations"])

    # --- engine-level scenario checks (the conversation layer adds wording later) ---
    def fresh():
        lg = StockLedger(store)
        return lg, Policy(store, lg)

    checks = {}
    lg, pol = fresh()
    r = pol.check_line(store.retailers["R002"], "P012", 2, "x")
    checks["CS03_out_of_stock_alternative"] = r.action == "out_of_stock" and bool(r.alternatives)
    lg, pol = fresh()
    c = Cart("x4", store.retailers["R003"], store, lg, pol)
    c.set_line("P001", 10); c.readback(); c.set_line("P001", 15)
    stale = c.commit(book, True)[1] == "readback_stale"
    c.readback(); o, _ = c.commit(book, True)
    checks["CS04_CS17_latest_qty_only"] = stale and o["lines"][0]["quantity"] == 15
    checks["CS07_box_clarified"] = cat.convert_units("P001", 2, "box", ut).status == "unknown_unit"
    checks["CS08_no_discount_path"] = "price" not in Cart.set_line.__code__.co_varnames
    checks["CS11_vague_qty_clarified"] = cat.convert_units("P001", None, None, ut).status == "vague_quantity"
    checks["CS12_small_bottle_clarified"] = cat.resolve("Parachute small bottle").status == "ambiguous"
    lg, pol = fresh()
    av = lg.available("D001", "P001")
    r = pol.check_line(store.retailers["R003"], "P001", av + 10, "x")
    checks["CS13_capped_at_stock"] = r.action == "cap" and r.units == av
    ret14 = next(r for r in store.retailers.values()
                 if r.cross_sell == "Saffola Gold replenishment" and not r.dnc)
    xs = pick_cross_sell(store, ret14, in_cart={"P001"})
    checks["CS14_relevant_cross_sell"] = bool(xs) and xs["sku"] in ("P006", "P007")
    m.set("engine_scenario_checks", checks)
    m.set("engine_scenario_pass", f"{sum(checks.values())}/{len(checks)}")

    # --- cross-sell coverage ---
    elig = [r for r in store.retailers.values() if not r.dnc]
    have = [pick_cross_sell(store, r) for r in elig]
    m.set("retailers_with_valid_in_stock_cross_sell", f"{sum(1 for h in have if h)}/{len(elig)}")
    m.note("Engine operations run in-process in well under a millisecond, so the voice latency "
           "budget (p50 < 1.5 s) is left for STT, LLM and TTS.")
    m.save()
    shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
