"""P3 metrics: scenario pass rate, conversation-quality numbers and per-turn latency.

With the rule-based stand-in, latency here is engine + dialogue + templating only. Once the
LLM is connected the same script records LLM latency, tokens and cost per call.
"""
import json
import statistics
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.data import DataStore  # noqa: E402
from agent.harness import actions, run_scenario, scenarios  # noqa: E402
from agent.metrics import Metrics  # noqa: E402

RUNS = 3
WORDS_PER_SEC = 2.5        # speaking rate used to estimate call length (assumption)
RETAILER_TURN_SEC = 3.0    # average retailer utterance incl. pause (assumption)


def main():
    store = DataStore()
    m = Metrics("P3_conversation", store.cfg)
    results, rows = {}, []
    for sc in scenarios(store):
        passes = 0
        for _ in range(RUNS):
            ok, s = run_scenario(store, sc, metrics=m, out_dir=Path(tempfile.mkdtemp()))
            passes += ok
        acts = actions(s)
        words = sum(len(t["text"].split()) for t in s.transcript if t["speaker"] == "agent")
        est_sec = words / WORDS_PER_SEC + s.turns * RETAILER_TURN_SEC
        results[sc.sid] = f"{passes}/{RUNS}"
        rows.append({"sid": sc.sid, "name": sc.name, "pass": passes == RUNS,
                     "outcome": s.outcome, "turns": s.turns, "clarifications": s.clarifications,
                     "agent_words": words, "est_call_sec": round(est_sec),
                     "read_backs": acts.count("readback"),
                     "language_final": s.language,
                     "transcript": [f"{t['speaker']}: {t['text']}" for t in s.transcript]})
    (ROOT / "reports" / "p3_scenario_runs.json").write_text(json.dumps(rows, indent=2))

    n = len(rows)
    official = [r for r in rows if r["sid"].startswith("CS")]
    m.set("scenarios_pass_official", f"{sum(r['pass'] for r in official)}/{len(official)}")
    m.set("scenarios_pass_with_surprise", f"{sum(r['pass'] for r in rows)}/{n}")
    m.set("runs_per_scenario", RUNS)
    m.set("pass_by_scenario", results)
    orders = [r for r in rows if r["outcome"] == "order_placed"]
    m.set("turns_per_call_mean", round(statistics.fmean(r["turns"] for r in rows), 2))
    m.set("turns_per_order_call_mean", round(statistics.fmean(r["turns"] for r in orders), 2))
    m.set("clarification_rate_per_turn", round(sum(r["clarifications"] for r in rows) /
                                               sum(r["turns"] for r in rows), 3))
    m.set("est_call_length_sec_median_order_calls",
          statistics.median(r["est_call_sec"] for r in orders))
    m.set("est_call_length_sec_max", max(r["est_call_sec"] for r in rows))
    m.set("outcomes", {o: sum(r["outcome"] == o for r in rows) for o in
                       sorted({r["outcome"] for r in rows})})
    m.set("llm_tokens_per_call", "0 (rule-based stand-in; real counts once the LLM key is added)")
    m.add_usage("llm_per_1k_input_tokens", 0)
    m.note(f"Call length estimated at {WORDS_PER_SEC} agent words/s plus {RETAILER_TURN_SEC}s "
           "per retailer turn; replaced by measured audio duration in P5.")
    m.note("Latency is text mode without an LLM: it is the engine's share of the 1.5 s budget.")
    m.save()
    for r in rows:
        print("PASS" if r["pass"] else "FAIL", r["sid"], r["name"], r["outcome"],
              f"{r['turns']} turns, ~{r['est_call_sec']}s")


if __name__ == "__main__":
    main()
