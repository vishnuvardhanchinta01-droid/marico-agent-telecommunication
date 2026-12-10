"""Run P0 (data) and P1 (planning + briefs); write reports and phase metrics."""
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.data import DataStore, load_config  # noqa: E402
from agent.metrics import Metrics  # noqa: E402
from agent.planner import make_brief, plan_calls  # noqa: E402

REPORTS = ROOT / "reports"
OUT = ROOT / "outputs"


def p0():
    cfg = load_config()
    m = Metrics("P0_data", cfg)
    for _ in range(5):
        with m.timer("load_workbook_and_join"):
            store = DataStore(cfg)
    with m.timer("validate"):
        rep = store.validate()
    (REPORTS / "data_quality_report.json").write_text(json.dumps(rep, indent=2, default=str))
    m.set("row_counts", rep["counts"])
    m.set("stock_status", rep["stock_status"])
    m.set("issues_found", len(rep["issues"]))
    m.set("issue_types", sorted({i["check"] for i in rep["issues"]}))
    m.set("dnc_retailers", [i["retailer"] for i in rep["issues"] if i["check"] == "do_not_call"])
    m.save()
    return store


def p1(store):
    m = Metrics("P1_planning", store.cfg)
    for _ in range(5):
        with m.timer("plan_all_retailers_batch"):
            plan = plan_calls(store, "priority")
    briefs = {}
    for rid in plan.eligible:
        t0 = time.perf_counter()
        briefs[rid] = make_brief(store, plan, rid)
        m.add_timing("brief_per_retailer", (time.perf_counter() - t0) * 1000)
    plan.briefs = briefs
    (OUT / "briefs").mkdir(parents=True, exist_ok=True)
    (OUT / "briefs" / "all_briefs.json").write_text(json.dumps(briefs, indent=2, default=str))

    # --- business: who we call ---
    m.set("retailers_total", len(store.retailers))
    m.set("retailers_eligible", len(plan.eligible))
    m.set("retailers_excluded", plan.excluded)
    windows = {}
    for rid in plan.eligible:
        w = store.retailers[rid].window
        windows[w] = windows.get(w, 0) + 1
    m.set("calls_per_window", dict(sorted(windows.items())))
    peak = max(windows.values()) / len(plan.eligible)
    m.set("peak_window_share", round(peak, 3))

    # --- business: realistic basket ---
    ratios, naive, lines = [], [], []
    for rid, b in briefs.items():
        ret = store.retailers[rid]
        tov = ret.typical_order_value
        ratios.append(b["basket_value"] / tov)
        naive.append(sum(h.last_qty * store.products[s].price for s, h in ret.history.items()) / tov)
        lines.append(len(b["lines"]))
    m.set("basket_vs_typical_order_median", round(statistics.median(ratios), 2))
    m.set("basket_vs_typical_order_p10_p90",
          [round(sorted(ratios)[int(.1 * len(ratios))], 2), round(sorted(ratios)[int(.9 * len(ratios)) - 1], 2)])
    m.set("naive_sum_of_last_orders_vs_typical_median", round(statistics.median(naive), 2))
    m.set("lines_per_brief_mean", round(statistics.fmean(lines), 2))
    m.set("briefs_with_zero_lines", sum(1 for x in lines if x == 0))
    m.set("total_planned_order_value_inr", round(sum(b["basket_value"] for b in briefs.values())))
    by_d = {}
    for rid, b in briefs.items():
        by_d[b["distributor_id"]] = by_d.get(b["distributor_id"], 0) + b["basket_value"]
    m.set("planned_value_by_distributor_inr", {k: round(v) for k, v in sorted(by_d.items())})
    xs = [b["cross_sell"]["mechanic"] for b in briefs.values() if b["cross_sell"]]
    m.set("briefs_with_cross_sell", len(xs))
    m.set("cross_sell_by_mechanic", {k: xs.count(k) for k in sorted(set(xs))})

    # --- business: scarce stock, priority vs first-come ---
    fcfs = plan_calls(store, "fcfs")
    m.set("constrained_distributor_sku_pairs_in_plan", len(plan.constrained_pairs))
    ranked = sorted(plan.priority, key=lambda r: -plan.priority[r])
    top = ranked[: max(1, len(ranked) // 4)]

    def fill(p, rids):
        req = sum(sum(p.requests[r].values()) for r in rids)
        got = sum(sum(p.allocation[r].values()) for r in rids)
        return round(got / req, 3) if req else None
    m.set("fill_rate_top25pct_priority_allocation", fill(plan, top))
    m.set("fill_rate_top25pct_first_come", fill(fcfs, top))
    m.set("fill_rate_all_priority_allocation", fill(plan, plan.eligible))

    # --- LLM input size (drives cost later) ---
    sizes = [len(json.dumps(b)) for b in briefs.values()]
    m.set("brief_size_chars_median", int(statistics.median(sizes)))
    m.set("brief_size_tokens_est_median", int(statistics.median(sizes) / 4))
    m.note("Token estimate = chars/4; replaced by real token counts once the LLM is connected (P3).")
    m.note("No call history in data: cool-off and unanswered-call penalty are configured but inactive.")
    m.save()
    return plan


if __name__ == "__main__":
    REPORTS.mkdir(exist_ok=True)
    s = p0()
    p1(s)
    print((REPORTS / "metrics_summary.md").read_text())
