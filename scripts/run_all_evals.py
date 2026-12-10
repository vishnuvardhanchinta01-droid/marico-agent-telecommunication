"""One command for the whole evaluation, offline (no API calls, no cost):

    .venv/bin/python scripts/run_all_evals.py              # tests + 23 scenarios + safety invariants
    .venv/bin/python scripts/run_all_evals.py --say R010 "ஆமாம்" "பாராசூட் 500 ml 4 அனுப்புங்க" "போதும்"
        # surprise scenario: any retailer, any lines (the panel's own words), run through the engine

Writes reports/eval_summary.md and reports/eval_summary.json. The live LLM and voice numbers
(P4, P5) are read from their saved reports, not re-run, so this costs nothing.
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.catalog import Catalog  # noqa: E402
from agent.data import DataStore  # noqa: E402
from agent.harness import Scenario, order_lines, run_scenario, scenarios  # noqa: E402
from agent.nlu import RuleNLU  # noqa: E402
from agent.harness_api import invariants  # noqa: E402  (one runner for the page and the CLI)

REPORTS = ROOT / "reports"
SURPRISE = {"CS05": "Hindi to English switch", "CS03": "Out-of-stock product",
            "CS06": "Complaint about previous order", "CS04": "Quantity changed midway",
            "CS07": "10 boxes instead of 10 pieces", "SP01": "Refuses order, agrees to callback"}


def run_pytest() -> dict:
    t0 = time.time()
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                       cwd=ROOT, capture_output=True, text=True)
    last = (p.stdout.strip().splitlines() or [""])[-1]
    passed = int(m.group(1)) if (m := re.search(r"(\d+) passed", last)) else 0
    failed = int(m.group(1)) if (m := re.search(r"(\d+) failed", last)) else 0
    return {"passed": passed, "failed": failed, "summary": last, "sec": round(time.time() - t0, 1)}


def run_scenarios(store, runs: int = 1) -> dict:
    cat, rows = Catalog(store), []
    for sc in scenarios(store):
        for _ in range(runs):
            ok, s = run_scenario(store, sc, out_dir=Path(tempfile.mkdtemp()), nlu=RuleNLU(cat))
            bad = invariants(store, s)
            rows.append({"sid": sc.sid, "name": sc.name, "pass": ok and not bad, "outcome": s.outcome,
                         "order": order_lines(s), "violations": bad, "turns": s.turns,
                         "surprise": SURPRISE.get(sc.sid)})
    return {"rows": rows, "passed": sum(r["pass"] for r in rows), "total": len(rows),
            "violations": sum(len(r["violations"]) for r in rows)}


def surprise(store, rid: str, lines: list[str]) -> dict:
    if rid not in store.retailers:
        print(f"Unknown retailer ID {rid!r}. Use R001 to R{len(store.retailers):03d}.")
        return {}
    sc = Scenario("SURPRISE", "free text", rid, lines, lambda s: True)
    _, s = run_scenario(store, sc, out_dir=Path(tempfile.mkdtemp()), nlu=RuleNLU(Catalog(store)))
    for t in s.transcript:
        print(f"{t['speaker']:>8}: {t['text']}")
    print("outcome:", s.outcome, "| order:", order_lines(s), "| records:", sorted(s.rec.kinds()),
          "| violations:", invariants(store, s) or "none")
    return {"outcome": s.outcome, "order": order_lines(s)}


def saved(name: str) -> dict:
    p = REPORTS / f"metrics_{name}.json"
    return json.loads(p.read_text()) if p.exists() else {}


def live_results() -> dict:
    a, b, v = saved("P4a_bakeoff_sarvam"), saved("P4b_simulated_calls_sarvam"), saved("P5_voice")
    lang = saved("P5b_languages").get("values", {}).get("text_results", {})
    oc = v.get("values", {}).get("outcomes")
    if isinstance(oc, list):
        from collections import Counter
        v.setdefault("values", {})["outcomes"] = dict(Counter(oc))
    out = {"llm_scenarios": a.get("values", {}).get("pass_all"),
           "llm_nlu_p50_ms": a.get("latency", {}).get("nlu_sarvam", {}).get("p50_ms"),
           "sim_calls": {k: b.get("values", {}).get(k) for k in
                         ("calls", "rule_check_pass", "conversion_all_calls", "avg_order_value_inr",
                          "cross_sell_offered", "cross_sell_accepted", "llm_cost_per_order_inr")},
           "voice_hindi": {"outcomes": v.get("values", {}).get("outcomes"),
                           "wer": v.get("values", {}).get("stt_word_error_rate_mean"),
                           "e2e_p50_ms": v.get("latency", {}).get("turn_end_to_end", {}).get("p50_ms"),
                           "e2e_p95_ms": v.get("latency", {}).get("turn_end_to_end", {}).get("p95_ms")},
           "text_by_language": {k: x.get("pass") for k, x in lang.items()}}
    for L in ("Tamil", "Telugu"):
        d = saved(f"P5_voice_{L}")
        if d:
            out[f"voice_{L.lower()}"] = {
                "e2e_p50_ms": d["latency"]["turn_end_to_end"]["p50_ms"],
                "e2e_p95_ms": d["latency"]["turn_end_to_end"]["p95_ms"], "cost_inr": d["cost"]["total_inr"]}
    return out


def write(res: dict):
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / "eval_summary.json").write_text(json.dumps(res, indent=2, ensure_ascii=False, default=str))
    t, sc, lv = res["tests"], res["scenarios"], res["live"]
    md = ["# Evaluation summary", "",
          "Offline parts are re-run by `scripts/run_all_evals.py` (no API calls). Live parts are the "
          "last saved Sarvam runs (reports/metrics_P4*, P5*). Simulated retailers are directional.", "",
          "| Check | Result |", "| --- | --- |",
          f"| Unit and integration tests | {t['passed']} passed, {t['failed']} failed |",
          f"| Scripted scenarios, offline engine (19 official + 4 extra) | {sc['passed']}/{sc['total']} |",
          f"| Safety violations (over stock, wrong price, no read-back) | {sc['violations']} |",
          f"| Scenarios with live Sarvam LLM | {lv.get('llm_scenarios')} |",
          f"| Simulated calls, rule checks | {lv['sim_calls'].get('rule_check_pass')} |",
          f"| Simulated conversion / AOV | {lv['sim_calls'].get('conversion_all_calls')} / "
          f"₹{lv['sim_calls'].get('avg_order_value_inr')} |",
          f"| Hindi voice round trip: outcomes, WER | {lv['voice_hindi'].get('outcomes')}, "
          f"{lv['voice_hindi'].get('wer')} |",
          f"| Hindi voice latency p50 / p95 (target 1.5 s / 2.5 s) | {lv['voice_hindi'].get('e2e_p50_ms')} / "
          f"{lv['voice_hindi'].get('e2e_p95_ms')} ms |"]
    for L in ("tamil", "telugu"):
        if f"voice_{L}" in lv:
            x = lv[f"voice_{L}"]
            md.append(f"| {L.title()} voice latency p50 / p95 | {x['e2e_p50_ms']} / {x['e2e_p95_ms']} ms |")
    md.append(f"| Live text check by language (order + change) | {lv.get('text_by_language')} |")
    md += ["", "## Surprise scenarios from the brief", "", "| Brief scenario | Our case | Result |",
           "| --- | --- | --- |"]
    for r in sc["rows"]:
        if r["surprise"]:
            md.append(f"| {r['surprise']} | {r['sid']} | {'pass' if r['pass'] else 'FAIL'} ({r['outcome']}) |")
    md += ["", "## All scenarios (offline engine)", "", "| ID | Scenario | Pass | Outcome | Order |",
           "| --- | --- | --- | --- | --- |"]
    md += [f"| {r['sid']} | {r['name']} | {'yes' if r['pass'] else 'NO'} | {r['outcome']} | {r['order'] or ''} |"
           for r in sc["rows"]]
    (REPORTS / "eval_summary.md").write_text("\n".join(md) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--say", nargs="+", metavar=("RETAILER", "LINE"), help="free-text surprise scenario")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--no-tests", action="store_true")
    a = ap.parse_args()
    store = DataStore()
    if a.say:
        surprise(store, a.say[0], a.say[1:])
        return
    res = {"tests": {"passed": 0, "failed": 0, "summary": "skipped"} if a.no_tests else run_pytest(),
           "scenarios": run_scenarios(store, a.runs), "live": live_results()}
    write(res)
    print(f"tests: {res['tests']['summary']}")
    print(f"scenarios: {res['scenarios']['passed']}/{res['scenarios']['total']}, "
          f"safety violations: {res['scenarios']['violations']}")
    print("wrote reports/eval_summary.md")
    sys.exit(0 if res["tests"]["failed"] == 0 and res["scenarios"]["passed"] == res["scenarios"]["total"] else 1)


if __name__ == "__main__":
    main()
