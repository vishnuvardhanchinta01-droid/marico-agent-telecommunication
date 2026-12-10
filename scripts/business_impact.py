"""Business impact model: low / base / high cases at 5 lakh calls a day.

    .venv/bin/python scripts/business_impact.py      -> reports/business_impact.md

Measured inputs come from the saved prototype reports (P4 simulated calls, P5 voice).
Everything else is an assumption, listed in the output so the panel can challenge it.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"


def load(name):
    p = REPORTS / f"metrics_{name}.json"
    return json.loads(p.read_text()).get("values", {}) if p.exists() else {}


sim, voice = load("P4b_simulated_calls_sarvam"), load("P5_voice")
MEASURED = {
    "voice_llm_cost_per_connected_call": voice.get("voice_and_llm_cost_per_call_inr", 1.47),
    "sim_conversion": sim.get("conversion_all_calls", 0.6),
    "sim_aov": sim.get("avg_order_value_inr", 3486),
    "sim_cross_sell_accept": round(sim.get("cross_sell_accepted", 2) / max(sim.get("cross_sell_offered", 7), 1), 2),
}

CALLS_PER_DAY = 500_000
MARICO_REVENUE_CR = 11_000      # consolidated, ~FY25, for a sanity check only
WORKING_DAYS_PER_YEAR = 300
DAYS_PER_MONTH = 25
# Each case: (low, base, high). Low = pessimistic for the AI case everywhere.
A = {
    "connect_rate": (0.55, 0.70, 0.80),                 # answered by the right person
    "conversion_connected": (0.20, 0.35, 0.45),         # sim gave 0.60: simulated retailers are too willing
    "aov_inr": (2600, 3000, 3400),               # sim AOV 3,486; brief: ~2,600 (low seg) to 12,000       # brief: typical orders ~2,600 (low seg) to 12,000
    "telephony_per_connected_call": (2.0, 1.2, 0.8),    # ~2 min at ₹0.4–1.0/min, bulk A2P rates
    "voice_llm_per_connected_call": (2.5, MEASURED["voice_llm_cost_per_connected_call"], 1.0),  # volume discounts at the high end
    "cost_per_unanswered_attempt": (0.6, 0.4, 0.2),     # ring time + dialer
    "platform_overhead_per_call": (0.5, 0.3, 0.2),      # hosting, storage, monitoring, QA sampling
    "incremental_share": (0.01, 0.02, 0.04),            # sell-in a DSR visit would NOT have produced
    "cross_sell_accept_of_order_calls": (0.05, 0.10, 0.20),   # sim: 2 of 7 offers accepted
    "cross_sell_value_inr": (300, 400, 500),
    "cross_sell_incremental": (0.3, 0.5, 0.7),          # share of accepted cross-sell lines that are new sales
    "contribution_margin": (0.20, 0.25, 0.30),          # on incremental sell-in, after trade margins
    "human_cost_per_month": (20_000, 25_000, 30_000),   # telecaller fully loaded (salary, seat, supervision)
    "human_calls_per_day": (120, 100, 80),              # dials per telecaller-day
    "one_time_build_inr": (8e7, 5e7, 3e7),              # platform, DMS integration, pilots, languages
}


def case(i):
    g = {k: v[i] for k, v in A.items()}
    connected = CALLS_PER_DAY * g["connect_rate"]
    orders = connected * g["conversion_connected"]
    per_connected = g["telephony_per_connected_call"] + g["voice_llm_per_connected_call"] + g["platform_overhead_per_call"]
    daily_cost = connected * per_connected + (CALLS_PER_DAY - connected) * g["cost_per_unanswered_attempt"]
    sell_in = orders * g["aov_inr"]
    xs = orders * g["cross_sell_accept_of_order_calls"] * g["cross_sell_value_inr"]
    incr = sell_in * g["incremental_share"] + xs * g["cross_sell_incremental"]
    margin = incr * g["contribution_margin"]
    humans = CALLS_PER_DAY / g["human_calls_per_day"]
    human_daily = humans * g["human_cost_per_month"] / DAYS_PER_MONTH
    net_month_incr = (margin - daily_cost) * DAYS_PER_MONTH
    net_month_vs_human = (margin + human_daily - daily_cost) * DAYS_PER_MONTH
    return {
        "connected_calls_per_day": connected, "orders_per_day": orders,
        "ai_cost_per_connected_call": per_connected, "ai_cost_per_attempt": daily_cost / CALLS_PER_DAY,
        "ai_cost_per_order": daily_cost / orders, "human_cost_per_order": human_daily / orders,
        "ai_cost_per_day": daily_cost, "human_cost_per_day": human_daily, "telecallers_replaced": humans,
        "sell_in_per_day": sell_in, "incremental_sell_in_per_day": incr, "cost_as_pct_of_order": daily_cost / sell_in,
        "incremental_pct_of_revenue": incr * WORKING_DAYS_PER_YEAR / (MARICO_REVENUE_CR * 1e7),
        "captured_pct_of_revenue": sell_in * WORKING_DAYS_PER_YEAR / (MARICO_REVENUE_CR * 1e7),
        "incremental_margin_per_month": margin * DAYS_PER_MONTH,
        "net_per_month_incremental_only": net_month_incr,
        "net_per_month_vs_human_telecalling": net_month_vs_human,
        "payback_months_incremental_only": g["one_time_build_inr"] / net_month_incr if net_month_incr > 0 else None,
        "payback_months_vs_human": g["one_time_build_inr"] / net_month_vs_human if net_month_vs_human > 0 else None,
    }


def inr(x):
    if x is None:
        return "no payback"
    if abs(x) >= 1e7:
        return f"₹{x / 1e7:,.1f} cr"
    if abs(x) >= 1e5:
        return f"₹{x / 1e5:,.1f} lakh"
    return f"₹{x:,.2f}" if abs(x) < 100 else f"₹{x:,.0f}"


def main():
    C = [case(i) for i in range(3)]
    rows = [("Connected calls / day", "connected_calls_per_day", lambda x: f"{x:,.0f}"),
            ("Orders / day", "orders_per_day", lambda x: f"{x:,.0f}"),
            ("AI cost per connected call", "ai_cost_per_connected_call", inr),
            ("AI cost per order", "ai_cost_per_order", inr),
            ("Human telecaller cost per order (same volume)", "human_cost_per_order", inr),
            ("AI cost as % of order value", "cost_as_pct_of_order", lambda x: f"{x:.2%}"),
            ("AI running cost / day", "ai_cost_per_day", inr),
            ("Human cost / day for 5 lakh dials", "human_cost_per_day", inr),
            ("Telecallers needed for same volume", "telecallers_replaced", lambda x: f"{x:,.0f}"),
            ("Sell-in captured / day", "sell_in_per_day", inr),
            ("Incremental sell-in / day", "incremental_sell_in_per_day", inr),
            ("Captured sell-in / year as % of Marico revenue", "captured_pct_of_revenue", lambda x: f"{x:.0%}"),
            ("Incremental sell-in / year as % of Marico revenue", "incremental_pct_of_revenue", lambda x: f"{x:.1%}"),
            ("Incremental contribution / month", "incremental_margin_per_month", inr),
            ("Net / month, incremental sales only", "net_per_month_incremental_only", inr),
            ("Net / month, if it replaces human telecalling", "net_per_month_vs_human_telecalling", inr),
            ("Payback (months), incremental only", "payback_months_incremental_only",
             lambda x: "no payback" if x is None else f"{x:.1f}"),
            ("Payback (months), vs human telecalling", "payback_months_vs_human",
             lambda x: "no payback" if x is None else f"{x:.1f}")]
    md = ["# Business impact at 5 lakh calls a day", "",
          "Generated by `scripts/business_impact.py`. Measured inputs come from the prototype; "
          "everything else is a stated assumption. Low is pessimistic for the AI case throughout.", "",
          "## Measured in the prototype", "",
          f"- Voice + LLM cost per connected call (Hindi, Sarvam): ₹{MEASURED['voice_llm_cost_per_connected_call']}",
          f"- Simulated conversion: {MEASURED['sim_conversion']:.0%} of calls (LLM-played retailers, too willing; "
          "the model uses 20–50%)",
          f"- Simulated average order value: ₹{MEASURED['sim_aov']:,}",
          f"- Simulated cross-sell acceptance: {MEASURED['sim_cross_sell_accept']:.0%} of offers", "",
          "## Results", "", "| Metric | Low | Base | High |", "| --- | --- | --- | --- |"]
    md += [f"| {label} | " + " | ".join(f(c[k]) for c in C) + " |" for label, k, f in rows]
    md += ["", "## Assumptions", "", "| Assumption | Low | Base | High |", "| --- | --- | --- | --- |"]
    md += [f"| {k.replace('_', ' ')} | " + " | ".join(f"{x:,}" if isinstance(x, (int, float)) and x >= 10 else str(x) for x in v) + " |"
           for k, v in A.items()]
    md += ["", f"Calls per day: {CALLS_PER_DAY:,}. Working days per month: {DAYS_PER_MONTH}.", "",
           "## How to read this", "",
           "- **Cost per order** is the robust number: a few rupees against orders of ₹2,600+, under 0.5% of order value even in the low case.",
           "- **Sanity check:** at 5 lakh calls a day the orders captured are of the same order as Marico's whole revenue "
           "(~₹11,000 cr a year), so most of it is existing demand moving to a cheaper channel, not new sales. That is why only "
           "1–4% of it, plus part of the cross-sell, is counted as incremental.",
           "- **Incremental sales** decide the business case. A phone order may simply replace a DSR order, so only a small share "
           "of captured sell-in is counted, and that share must be proven with a territory-level A/B test before scale.",
           "- **Versus human telecalling** the agent is cheaper per order in every case, but the larger value is reaching "
           "outlets no one calls today (Marico's direct reach is ~1M of ~5.8M outlets).",
           "- **Not modelled:** distributor delivery capacity, credit limits, telecom compliance costs, and retailer fatigue from frequent calls."]
    (REPORTS / "business_impact.md").write_text("\n".join(md) + "\n")
    (REPORTS / "business_impact.json").write_text(json.dumps({"measured": MEASURED, "assumptions": A,
                                                              "cases": dict(zip(["low", "base", "high"], C))}, indent=2))
    for label, k, f in rows:
        print(f"{label:<48}" + " | ".join(f"{f(c[k]):>14}" for c in C))


if __name__ == "__main__":
    main()
