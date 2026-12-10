# Compliance matrix

Every requirement from the original brief (`docs/Marico_Candidate_Challenge.docx`) and from our requirements
document (`docs/Requirements_v2.md`, FR/NFR IDs), with its status and evidence. Status as of 9 Dec 2026.

**Met** = built and tested · **Partial** = built with a stated limit · **Missing** = not built ·
**Design** = production-only item (tagged [Prod] in the requirements), covered in the deck, not in code.

## Summary

| Source | Met | Partial | Missing | Design (production only) |
| --- | --- | --- | --- | --- |
| Brief: 12 agent abilities (Part B) | 12 | 0 | 0 | 0 |
| Brief: 12 functional capabilities (section 4) | 11 | 1 | 0 | 0 |
| Brief: deliverables A–E (section 5) | 1 | 0 | 4 | 0 |
| Brief: data-use principles (Part C) | 4 | 0 | 0 | 0 |
| Brief: 6 surprise scenarios (Part E) | 6 | 0 | 0 | 0 |
| Brief: execution rules (Part F) | 2 | 0 | 0 | 0 |
| FR-01 to FR-50 | 44 | 3 | 1 | 2 |
| NFR-01 to NFR-25 | 11 | 6 | 0 | 8 |
| **Total** | **91** | **10** | **5** | **10** |

The four Missing deliverables (B–E) are the slides. Their content is written in `reports/deck_content.md`
and needs to be turned into the deck. The only Missing code-side item is FR-50 (human-played calls), which needs people.

## Brief, Part B: what the agent should be able to do

| # | Ability | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Initiate an outbound conversation | Met | `agent/dialogue.py` `start()`; planner picks who and when (`agent/planner.py`); demo "Start call" |
| 2 | Identify the retailer and establish context | Met | Greets by name, confirms identity before history (FR-13, CS15 wrong person) |
| 3 | Preferred language | Met | 10 languages: Hindi, English + 8 in `agent/templates_i18n.json`; Assamese understood, answered in Hindi (no Sarvam voice). `tests/test_i18n.py` |
| 4 | Understand stock and replenishment need | Met | Days-of-cover due model, "stock kam hai" handled (CS01), insight logged when stock is full (CS19) |
| 5 | Recommend from purchase history | Met | Pre-call brief: top 3–4 due SKUs, suggested qty with reason (FR-08–10) |
| 6 | Questions on products, pricing, pack sizes | Met | `price` and `ask_pack` actions; prices from billing price only (FR-22) |
| 7 | Colloquial quantities | Met | "pandara", "das", "thoda zyada", "pichhli baar jaisa", spoken numbers in 10 languages; `tests/test_p4_hybrid.py` |
| 8 | Cross-sell and upsell | Met | 3 mechanics (replenishment, cross-category, trade-up), 1 per call, after the main order (CS14) |
| 9 | Capture and summarise the order | Met | Cart + read-back with total (FR-38) |
| 10 | Explicit confirmation before finalising | Met | Commit only on explicit yes with unchanged cart hash (FR-39); 0 violations in 3,000-cart stress test |
| 11 | Structured order record for a distributor OMS | Met | JSON with retailer, distributor, SKU, qty, unit price, value, status, idempotency key (FR-42) |
| 12 | Recognise limits and escalate | Met | Escalation on human request, complaint, discount, 2 failed clarifications, low STT confidence (CS06, CS08, CS10, CS18) |

## Brief, section 4: functional capabilities

| Capability | Status | Evidence / gap |
| --- | --- | --- |
| Voice interaction (two-way) | Partial | Sarvam STT + TTS, browser mic in the demo, `scripts/voice_call.py --mic`. Hindi 9/9 correct outcomes, Tamil and Telugu calls placed. **Gap:** no telephony line (brief allows simulation), barge-in is click-to-talk, the mic path is not yet tested by a person, and live mode needs Sarvam credits (account is at zero) |
| Retailer identification | Met | All 100 retailers loadable; identity check; DNC never dialled |
| Language adaptation | Met | Script-based language detection; switch mid-call keeps the cart (CS05) |
| Personalisation | Met | Last qty, typical order value, preferred brands in brief and phrasing |
| Product discovery | Met | Alias table over 20 SKUs (`agent/catalog.py`) |
| Recommendations | Met | Due ranking + capped basket (`agent/planner.py`) |
| Inventory awareness | Met | Allocation across the call list, soft reservation, cap, alternatives (CS03, CS13) |
| Order capture | Met | Products, packs, quantities, units; box → asks pieces (CS07) |
| Order validation | Met | Stock cap, history outlier check (3× average), unknown unit → ask |
| Order confirmation | Met | Read-back, any change forces a new read-back (FR-28) |
| Structured output | Met | `OrderBook` writes JSON, idempotent |
| Exception handling | Met | Objections, callbacks, complaints, human escalation; records for each |

## Brief, section 5: deliverables

| Deliverable | Status | Where |
| --- | --- | --- |
| A. Working prototype | Met | `scripts/demo.py` (web demo), `scripts/voice_call.py` (voice), `scripts/run_all_evals.py` |
| B. Product and technology architecture + roadmap to 5 lakh outlets/day | Met | Content ready: `reports/deck_content.md` slides 3–6; source `docs/Requirements_v2.md` §15, §19 |
| C. Business logic (when to call, what, how much, cross-sell, escalate) | Met | Content ready: deck slides 7–9; code in `agent/planner.py`, `agent/crosssell.py`, `agent/outcomes.py`; values in `config.yaml` |
| D. Business impact assessment | Met | Model built: `scripts/business_impact.py` → `reports/business_impact.md`; deck slide 11 |
| E. Future roadmap | Met | Content ready: deck slides 12–13 |

The brief names no video or file format. A demo video is still recommended as a backup (FR-46).

## Brief, Part C: data-use principles

| Principle | Status | Evidence |
| --- | --- | --- |
| Use retailer→distributor mapping for stock | Met | `StockLedger` keyed by the retailer's distributor |
| Never accept more than available stock | Met | 0 over-stock orders in 3,000-cart stress and in all harness runs (`reports/eval_summary.md`) |
| Use billing price, MRP for reference only | Met | 0 wrong-price lines; the LLM cannot set a price |
| Synthetic data | Met | Synthetic contact IDs only, no real calls |

Data note: the brief says 20 Call_Scenarios; the workbook holds 19. All 19 pass, plus 4 extra.

## Brief, Part E: surprise scenarios

| Scenario | Our case | Status |
| --- | --- | --- |
| Hindi → English switch | CS05 | Met (offline and live LLM) |
| Out-of-stock product | CS03 | Met |
| Complaint about an incorrect previous order | CS06 | Met |
| Quantity changed midway | CS04, CS17 | Met |
| 10 boxes instead of 10 pieces | CS07 | Met |
| Refuses order, agrees to callback | SP01 | Met |

Plus `scripts/run_all_evals.py --say <retailer> "<line>" ...` and the demo's free-text box for any new scenario the panel invents.

## Brief, Part F: execution rules

| Rule | Status | Evidence |
| --- | --- | --- |
| Any outbound calling simulated or consent-based | Met | No telephony; browser/terminal only |
| Synthetic contact details | Met | `contact_id` TEST-xxxx only |

## Functional requirements (Requirements_v2.md)

| ID | Requirement (short) | Status | Evidence / gap |
| --- | --- | --- | --- |
| FR-01 | Load and join all sheets | Met | `agent/data.py`, P0 metrics |
| FR-02 | Data-quality report | Met | `reports/data_quality_report.json` (13 issues) |
| FR-03 | Stock freshness, provisional flag | Met | `stock_freshness` in order JSON |
| FR-04 | Exclude DNC, cool-off, outside window | Partial | DNC and windows enforced; cool-off configured but inactive (no call history in data) |
| FR-05 | Rank SKUs by due-ness | Met | `agent/planner.py` |
| FR-06 | Score retailers, ranked call list | Met | P1 metrics |
| FR-07 | Allocate scarce stock by priority | Met | Fill rate 98.3% top-quartile vs 95.2% first-come |
| FR-08 | Compact pre-call brief | Met | `outputs/briefs/`, demo left panel |
| FR-09 | Basket capped near typical order | Met | Median basket 0.65× typical (naive sum was 2.54×) |
| FR-10 | Suggested qty rule | Met | Reason string per line |
| FR-11 | LLM sees only the brief | Met | `LLMNLU` prompt context |
| FR-12 | Greet by name, AI disclosure | Met | `greet` template in every language |
| FR-13 | Confirm right person first | Met | CS15 |
| FR-14 | Busy → callback | Met | CS02 |
| FR-15 | Fixed turn schema | Met | `agent/nlu.py` `Turn` |
| FR-16 | Spoken numbers in all languages | Met | Prompt + rule tables + voice normaliser; tests |
| FR-17 | Schema retry, then re-ask | Met | `LLMNLU.parse` |
| FR-18 | Alias-based SKU resolution, ask on ambiguity | Met | CS12 |
| FR-19 | Unit table, box → ask | Met | CS07 |
| FR-20 | Never above allocated stock | Met | CS13; 0 violations |
| FR-21 | Soft reserve, release, atomic commit | Met | `StockLedger`; P2 stress |
| FR-22 | Billing price only | Met | 0 wrong-price lines |
| FR-23 | No discounts; log + offer escalation | Met | CS08 |
| FR-24 | Outlier quantity confirmation | Met | `confirm_outlier` |
| FR-25 | Order total far above typical flagged | Met | `check_order_total` |
| FR-26 | State machine | Met | `CallSession` |
| FR-27 | Repeat last order | Met | SP02 |
| FR-28 | Change invalidates read-back | Met | CS04, CS17 |
| FR-29 | Language switch keeps cart | Met | CS05; live Tamil/Telugu/Gujarati |
| FR-30 | Two failed clarifications → human/callback | Met | `EscalationTracker` |
| FR-31 | ≤1 cross-sell, after main order, not if busy | Met | `CrossSellGate` |
| FR-32 | Cross-sell mechanics | Met | 3 mechanics in `agent/crosssell.py` |
| FR-33 | Refusal ends cross-sell | Met | Gate `refused` |
| FR-34 | Cross-sell switchable by config [Prod] | Partial | Gate has `enabled`; no per-region config yet |
| FR-35 | Escalation triggers | Met | CS06, CS08, CS10, CS18 |
| FR-36 | Ticket with summary | Met | `escalation` record with last 6 turns |
| FR-37 | Non-order records | Met | callback, complaint, dnc, insight records |
| FR-38 | Short read-back | Met | `readback` |
| FR-39 | Commit only on yes + hash match | Met | P2 stress: 253 stale and 475 no-yes commits blocked |
| FR-40 | Idempotency key | Met | 511 duplicates blocked |
| FR-41 | SMS/WhatsApp order copy [Prod] | Design | Deck roadmap |
| FR-42 | Order JSON fields | Met | `Cart.commit` |
| FR-43 | Every call logged | Met | `CallRecords` JSON per call |
| FR-44 | Learned weights [Prod] | Design | Deck roadmap |
| FR-45 | Demo shows transcript, state, cart, stock, JSON | Met | `static/demo.html` |
| FR-46 | Text fallback + pre-recorded voice backup | Partial | Text fallback and offline replay built; **no recorded audio/video yet** (needs credits or a screen recording) |
| FR-47 | Load any retailer/scenario quickly | Met | Demo pickers, `--say` runner |
| FR-48 | 19 scenarios + surprise + adversarial, simulated retailer | Met | 23 scripted; 20 LLM-simulated calls with adversarial personas (P4b) |
| FR-49 | Deterministic pass/fail | Met | `agent/harness.py` checks; no LLM judge. Test harness page (`/harness`): 23 scenarios, add-your-own scenario, per-check ✓/✗, transcript with what was understood and the cart after each turn |
| FR-50 | Human-played calls (Hindi, Telugu) | Missing | Needs 2 people × ~5 calls each; demo is ready for it |

FR-41 and FR-44 are production-only (Design). FR-34 is [Prod] but counted as Partial because part of it exists.

## Non-functional requirements

| ID | Requirement (short) | Status | Evidence / gap |
| --- | --- | --- | --- |
| NFR-01 | Latency p50 < 1.5 s, p95 < 2.5 s | Partial | Tamil 1.45/1.59 s and Telugu 1.47/1.89 s meet both; Hindi 1.68/2.19 s misses p50 (longer Hindi TTS replies) |
| NFR-02 | Barge-in, ignore backchannels | Met | Clicking the mic or talking stops playback; hands-free voice-activity detection (calibrated, 1.8 s end of speech) |
| NFR-03 | Planning is batch, no LLM | Met | 1.7 ms for 100 retailers |
| NFR-04 | All 19 scenarios pass | Met | 19/19 offline; 18/19 with live LLM (CS12 flaky) |
| NFR-05 | Zero over-stock / wrong price / unconfirmed orders | Met | 0 across stress test and harness, checked by `run_all_evals.py` |
| NFR-06 | Order accuracy per language | Partial | Hindi (23 scenarios + 9 voice), Tamil, Telugu, Gujarati live; 5 languages offline only |
| NFR-07 | Provider fallback, no broken calls | Partial | LLM: FallbackChat + rule-based fallback on outage (new, tested). STT/TTS: single provider; the demo falls back to text |
| NFR-08 | No lost/duplicated orders | Met | Idempotent commit, durable JSON write |
| NFR-09 | Stateless workers [Prod] | Design | Deck slide 6 |
| NFR-10 | 5,000 concurrent calls at peak [Prod] | Design | Deck slide 5 |
| NFR-11 | Queues by language/distributor [Prod] | Design | Deck slide 6 |
| NFR-12 | Consistent stock under concurrency | Partial | Single-process ledger with reservation; shared store is production work |
| NFR-13 | Only the brief reaches the LLM | Met | Same as FR-11 |
| NFR-14 | DPDP Act handling [Prod] | Design | Deck slide 13 |
| NFR-15 | Synthetic IDs, no real calls | Met | — |
| NFR-16 | A2P declaration [Prod] | Design | Deck slide 13 |
| NFR-17 | Consent-gated cross-sell [Prod] | Design | Deck slide 13 |
| NFR-18 | Calling hours/DNC at platform level [Prod] | Design | Planner enforces; platform level is production |
| NFR-19 | Legal review [Prod] | Design | Deck slide 13 |
| NFR-20 | Every decision traceable | Met | Reason per brief line, call records, rules-fired panel |
| NFR-21 | Dashboards per language/territory [Prod] | Partial | `reports/metrics_summary.md`, `eval_summary.md`; no live dashboard |
| NFR-22 | Thresholds in config | Met | `config.yaml` |
| NFR-23 | Adding a language = config + tests | Met | `scripts/gen_templates.py`, `templates_i18n.json`, language code table; 8 added without engine changes |
| NFR-24 | Cost per call tracked | Met | `agent/metrics.py`; ₹1.47 voice + LLM per Hindi call |
| NFR-25 | Short turns, brand names untranslated | Met | Templates fill brands and numbers by code |

## Remaining gaps, in priority order

1. **Slides B–E** (content ready in `reports/deck_content.md`).
2. **Sarvam credits** are at zero: top up (about ₹100) before any live demo, mic test or voice backup.
3. **Mic test by a person** and a **2–3 minute demo video** as the backup (FR-46).
4. **Human-played calls** (FR-50): about 5 Hindi and 5 Telugu calls through the demo.
5. **Native-speaker review** of `agent/templates_i18n.json` (all 8 regional languages were translated by the model).
6. Optional: live checks for Marathi, Kannada, Malayalam, Bengali and Odia (about ₹1.5 each); Hindi p50 latency (shorter Hindi replies or streaming TTS).

**Update 10 Dec (combined build):**
- Cancel and amend after confirmation, the false-claim guard and restocking were ported from marico-1.
- A dropped call's cart is resumed on the next call.
- Failure modes and the pilot plan are in `docs/design_and_operations.md`.
- Tests: 210 pass; scenarios 23/23.
- Slides B–E are delivered in `submission/*.pdf`.
