# Marico AI GT Telecalling Agent (prototype)

An AI sales agent that calls a General Trade retailer, suggests what to reorder from their own
purchase history, takes the order by voice in the retailer's language, checks it against the
distributor's stock, reads it back, and writes a structured order only after an explicit "yes".

**Core principle: code decides, the language model understands and speaks.** Who to call, what
and how much to suggest, stock, price, cross-sell, escalation and commit are deterministic Python
rules. The LLM turns speech into a fixed schema and nothing else, so it cannot invent a price,
oversell stock or place an unconfirmed order.

## Submission files

| Deliverable | File |
| --- | --- |
| Solution presentation (5 slides: architecture, stack, integrations) | `submission/solution_presentation.pdf` |
| Scalability approach (3 slides: pilot to 5 lakh retailers) | `submission/scalability_approach.pdf` |
| Working prototype and source | this repository |

Slide sources are the `.html` files next to the PDFs. Supporting reports: `reports/compliance_matrix.md`,
`reports/eval_summary.md`, `reports/business_impact.md`, `reports/metrics_summary.md`.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Live mode needs a Sarvam AI key. Copy `.env.example` to `.env` and fill it in (never commit it):

```
SARVAM_API_KEY=...
GROQ_API_KEY=...        # optional, for the LLM bake-off only
```

Everything except live mode runs without any key or cost.

## Run

| What | Command | Cost |
| --- | --- | --- |
| Tests (210) | `.venv/bin/python -m pytest -q` | free |
| Full evaluation: tests + 23 scenarios + safety checks → `reports/eval_summary.md` | `.venv/bin/python scripts/run_all_evals.py` | free |
| A new scenario in free text (any retailer, any lines) | `.venv/bin/python scripts/run_all_evals.py --say R003 "haan" "parachute 500 ml 10 box bhej do"` | free |
| **Demo screen** at http://localhost:8765 | `.venv/bin/python scripts/demo.py` | free offline; live ~₹1.5/call |
| Voice in the terminal, own microphone | `.venv/bin/python scripts/voice_call.py --mic` | ~₹1.5/call |
| Voice round trip with generated audio | `.venv/bin/python scripts/voice_call.py --roundtrip` or `--lang Tamil` | ~₹1.5/call |
| Business impact model → `reports/business_impact.md` | `.venv/bin/python scripts/business_impact.py` | free |
| Regenerate regional reply wording | `.venv/bin/python scripts/gen_templates.py --only Tamil` | ~₹0.1/language |
| Phase reports (data, planning, engine, conversation, LLM bake-off) | `scripts/run_p0_p1.py`, `run_p2.py`, `run_p3.py`, `run_p4.py` | P4 uses the API |

The demo screen has an **Offline / Live** switch. Offline uses rule-based understanding (no API).
"Replay" runs any of the 23 scripted scenarios offline, so it is safe in front of a panel. If the
live LLM fails (outage, no credits) the call carries on with rule-based understanding.

## Architecture

```mermaid
flowchart LR
    subgraph Batch["Before the call (batch, no LLM)"]
      D[Excel workbook<br/>retailers, SKUs, history,<br/>stock, preferences] --> V[Load + validate<br/>data-quality report]
      V --> P[Call planner<br/>eligibility, due-ness,<br/>priority, stock allocation]
      P --> B[Pre-call brief<br/>top 3-4 SKUs, qty, reason,<br/>cross-sell candidate]
    end
    subgraph Call["During the call (per turn)"]
      M[Retailer speech] --> S[Sarvam STT<br/>saaras:v4]
      S --> N[Understanding<br/>Sarvam LLM to fixed schema<br/>+ rule guard]
      N --> E[Deterministic engine<br/>state machine, SKU resolver,<br/>stock / price / outlier rules,<br/>cart, cross-sell gate,<br/>escalation]
      E --> R[Reply templates<br/>10 languages, facts filled by code]
      R --> T[Sarvam TTS<br/>bulbul:v4]
      T --> M
    end
    B --> E
    E --> O[Order JSON<br/>after read-back + yes,<br/>idempotent]
    E --> L[Call records<br/>callback, complaint,<br/>escalation, insight]
```

| Layer | File | Requirements |
| --- | --- | --- |
| Data load, validation | `agent/data.py` | FR-01–03 |
| Call planning, allocation, brief | `agent/planner.py` | FR-04–11 |
| Product aliases, units | `agent/catalog.py` | FR-18, 19 |
| Stock ledger, policy, cart, commit | `agent/orders.py` | FR-20–25, 38–42 |
| Cross-sell | `agent/crosssell.py` | FR-31–34 |
| Escalation, records | `agent/outcomes.py` | FR-35–37, 43 |
| Turn schema, rule understanding, language detection | `agent/nlu.py` | FR-15–17 |
| LLM understanding (Sarvam), hybrid guard | `agent/llm.py` | FR-15–17, NFR-07 |
| Reply wording, 10 languages | `agent/nlg.py`, `agent/templates_i18n.json` | FR-12, NFR-25 |
| Call state machine | `agent/dialogue.py` | FR-12–14, 26–39 |
| Speech-to-text, text-to-speech | `agent/voice.py` | NFR-01 |
| Demo backend and page | `agent/demo_app.py`, `scripts/demo.py`, `static/demo.html` | FR-45–47 |
| Scenarios and checks | `agent/harness.py`, `agent/harness_api.py` (one runner for the page and the CLI), `scripts/run_all_evals.py` | FR-48, 49 |
| Test harness page | `static/harness.html`, open http://127.0.0.1:8765/harness | FR-48, 49 |
| Latency and cost recording | `agent/metrics.py` | NFR-24 |
| Business rules and thresholds | `config.yaml` | NFR-22 |

## Results

| Measure | Result |
| --- | --- |
| Tests | 210 pass |
| Scripted scenarios, offline engine (19 from the workbook + 4 extra) | 23/23 |
| Same with the live Sarvam LLM | 22/23 (CS12 SKU ambiguity is flaky) |
| The brief's 6 surprise scenarios | 6/6 |
| Orders over stock, at a wrong price, or without read-back + yes | 0 (3,000-cart stress test and all runs) |
| Simulated calls with LLM-played retailers (adversarial personas) | 17/20 rule checks; 60% conversion; AOV ₹3,486; cross-sell 2 of 7 accepted |
| Hindi voice round trip | 9/9 correct outcomes; word error 0.10; p50 1.68 s, p95 2.19 s per turn |
| Tamil / Telugu voice round trip | order placed; p50 1.45 s / 1.47 s, p95 1.59 s / 1.89 s |
| Live text check, order + change at read-back | Tamil, Telugu, Gujarati pass |
| Cost per call, voice + LLM (Hindi) | ₹1.47 (TTS is ~94%) |
| Cost per order at scale, base case | ₹9 (human telecaller ~₹41) |

Full numbers: `reports/eval_summary.md`, `reports/metrics_summary.md`, `reports/business_impact.md`,
`reports/compliance_matrix.md`.

## Languages

Hindi and English, plus Tamil, Telugu, Gujarati, Marathi, Kannada, Malayalam, Bengali and Odia,
each in its own script, with Sarvam voice. The language is detected from the script of each
utterance, and a mid-call switch keeps the cart. Assamese is understood but answered in Hindi,
because Sarvam has no Assamese voice. The regional reply wording was translated by the model and
needs native-speaker review (`agent/templates_i18n.json`).

## Limits

- No telephone line: calls run in the browser or terminal (the brief allows simulation).
- Barge-in is "start talking stops the agent"; there is no automatic voice-activity detection.
- Hindi p50 latency is 1.68 s, above the 1.5 s target; Tamil and Telugu meet it.
- Stock reservation is in one process; production needs a shared store.
- Simulated retailers are LLM-played and more willing than real ones; conversion is directional.
- The recommendation weights are hand-set on synthetic data; the value is the structure and the learning loop.
- Only Hindi, Tamil, Telugu and Gujarati have been tested live; the other five languages only offline.

## Lineage

This repo combines two prototypes. **marico-telecalling** is the base: a code-led engine with a Sarvam
understanding model, tested on live calls in 10 languages. **marico-1** ("Priya") was a model-led agent with
10 tools. From marico-1 we ported:

- cancel and amend after confirmation, with the old order kept as superseded and the stock returned
- the false-claim guard
- the production next steps

`docs/design_and_operations.md` compares the two designs and has the failure-modes table and a 4-week pilot plan.

## Test harness

Run `.venv/bin/python scripts/demo.py` and open http://127.0.0.1:8765/harness, or click **Test harness** in the
demo header. It runs offline, with no API cost.

- **Scenario table:** all 23 scenarios with a category, retailer, pass/fail and timing. Each row has Run and View
  buttons, and there is a Run all button with filters.
- **Detail view:** the transcript turn by turn with what was understood and the cart after each turn, each check
  marked ✓ or ✗, the order JSON and the call records.
- **Add a scenario:** for the surprise cases. Pick a retailer, type the retailer's lines, and optionally set
  expectations (order placed, escalation, highest quantity, items that must not be ordered, words the agent must
  say). Run shows the result at once; Run and save keeps it in `data/custom_scenarios.json`.
- **Metrics:** latest test count, live latency and cost, and the failure modes.
- **Keyboard:** ↑/↓ to move, Enter to view, R to run, A to run all, N for a new scenario.
