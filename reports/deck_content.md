# Deck content: AI-Powered GT Telecalling Agent

One section per slide: title, on-slide content, and speaker notes. Numbers come from `reports/`.

---

## Slide 1. Title

**An AI sales rep for every General Trade outlet**
Voice agent that calls retailers, recommends from their history, and captures stock-checked orders in their language.

Notes: Built and tested end to end on the synthetic workbook. Live demo follows.

---

## Slide 2. The problem and our answer

- Telecallers reach a limited number of outlets a day; calls are transactional; languages vary; cross-sell is missed.
- **Our answer:** an agent that knows each outlet before dialling (what is due, how much, what is in stock), talks in the retailer's language, and only commits an order that is stock-checked, read back and confirmed.
- **Design rule:** code decides, the LLM understands and speaks. The model cannot set a price, oversell stock or place an unconfirmed order.

Notes: This rule is what makes it safe to run at scale. It also makes every decision explainable.

---

## Slide 3. Architecture (Deliverable B)

Diagram (from README):
Workbook → validation → call planner → pre-call brief → **[per turn]** speech-to-text (Sarvam saaras:v4) → understanding (Sarvam LLM to a fixed schema + rule guard) → deterministic engine (state machine, SKU resolver, stock/price/outlier rules, cart, cross-sell gate, escalation) → reply templates (10 languages, facts filled by code) → text-to-speech (Sarvam bulbul:v4) → retailer. Outputs: order JSON, call records.

| Component | Choice | Why |
| --- | --- | --- |
| Speech-to-text | Sarvam saaras:v4 | Indian languages and code-mixed speech; 0.10 word error on Hindi |
| Language model | Sarvam-105B (won a bake-off vs a Groq-hosted model) | 22/23 scenarios, 437 ms p50, ₹0.04 per call |
| Text-to-speech | Sarvam bulbul:v4 at 8 kHz (phone quality) | 11 Indian languages, sentence-by-sentence streaming |
| Conversation logic | Python state machine | Deterministic, testable, auditable |
| Recommendation | Due-ness model + capped basket | Transparent; weights learnable later |
| Data integration | Excel loader → order JSON with idempotency key | Drop-in for a DMS adapter |

Notes: Every provider sits behind an interface. If the LLM fails, the call continues on rule-based understanding.

---

## Slide 4. One turn, and where the time goes

- Retailer stops speaking → STT ~390 ms → understanding ~380 ms → engine <1 ms → first audio ~860 ms.
- End to end per turn: Tamil 1.45 s, Telugu 1.47 s, Hindi 1.68 s (p50); all under 2.5 s at p95.
- Target is 1.5 s p50: met in Tamil and Telugu; Hindi misses by 0.18 s (longer replies). Fix: shorter replies, streaming TTS.

Notes: Business rules take under a millisecond; the whole budget goes to speech and understanding.

---

## Slide 5. Scaling to 5 lakh outlets a day (Deliverable B)

- 5 lakh calls × ~3 min = 25,000 call-hours a day.
- 40% of retailers prefer 17:00–19:00 → **~5,000 concurrent calls at peak** (2,500 if evenly spread).
- Equivalent human team: **~5,000 telecallers**.
- AI running cost: **~₹11 lakh a day** in the base case (₹3 per connected call including telephony).
- What limits scale isn't compute. It is distributor stock feeds, distributor delivery capacity, native-speaker QA per language, and telecom compliance.

Notes: Contracted capacity from telephony, STT, TTS and LLM vendors is a procurement item, not a technical risk.

---

## Slide 6. Production architecture

- Campaign scheduler builds the day's call list per distributor (batch planning: 1.7 ms per 100 retailers today).
- Queues partitioned by **language × distributor**; a new language or region doesn't touch the others.
- Stateless call workers; session state and stock reservations in a shared store (e.g. Redis) with atomic decrement.
- SIP trunk / telephony provider with A2P declaration; streaming STT/TTS; voice-activity detection for barge-in.
- DMS adapter layer: near-real-time stock in, order events out (queue + idempotency key).
- Monitoring: per language and territory pass rate, latency, conversion, escalation, opt-out; human QA samples calls.

---

## Slide 7. Business logic: when to call, what, how much (Deliverable C)

**When to call**
- Never: do-not-call retailers (3 of 100), outside the preferred window, inside the cool-off period.
- Priority = value of due SKUs × segment weight, minus a penalty for recent unanswered calls.

**What to recommend**
- Rank each SKU by days of cover: last qty, average monthly qty, days since last order.
- Top 3–4 due SKUs. **Stop at about the typical order value.** Summing all last orders would give 2.5× typical; our median basket is 0.65×.

**How much**
- One purchase cycle minus estimated units left, capped at 1.2× last order and at the stock allocated to this retailer.
- Scarce stock is split by priority across the call list: 98% fill for top-quartile retailers vs 95% first-come.

Notes: The brief line shows the reason for each number, e.g. "0 days cover; cycle 12 days needs ~5; capped at 1.2× last".

---

## Slide 8. Business logic: cross-sell and escalation (Deliverable C)

**When to cross-sell**
- At most once per call, only after the main order is captured, never if the retailer sounds busy or annoyed.
- Three mechanics from the data: replenishment reminder, cross-category (e.g. Parachute buyer → Livon), pack trade-up.
- Only in-stock items; a "no" ends it for the call. Simulated acceptance: 2 of 7 offers.

**When to hand to a human**
- Retailer asks for a person; complaint; discount or scheme demand (the agent never negotiates price).
- Two failed clarifications on the same item; repeated unclear audio.
- Every escalation creates a ticket with reason and the last six turns.

---

## Slide 9. Guardrails that make it safe

| Risk | Guardrail | Evidence |
| --- | --- | --- |
| Order more than stock | Hard cap at allocated stock, offer the rest or an alternative | 0 over-stock orders |
| Wrong price | Billing price from data only; LLM never sees a price field it can change | 0 wrong-price lines |
| Misheard "fifteen" vs "fifty" | Quantities above 3× usual need item-level confirmation | `confirm_outlier` |
| "10 boxes" | Unknown unit → ask how many pieces | CS07 |
| Silent order changes | Any change forces a fresh read-back; commit needs yes + unchanged cart | 728 bad commits blocked in stress test |
| Duplicate orders on retry | Idempotency key | 511 duplicates blocked |
| LLM slips | Keyword guard + deterministic checks on what the LLM extracted | every fixed slip has a test |

---

## Slide 10. Evaluation results

| Test | Result |
| --- | --- |
| Automated tests | 210 pass |
| Workbook's 19 scenarios + 4 extra, deterministic checks | 23/23 offline; 22/23 with live LLM |
| Brief's 6 surprise scenarios | 6/6 |
| 20 simulated calls, LLM-played retailers with adversarial personas | 17/20 checks; 60% conversion; AOV ₹3,486 |
| Hindi voice round trip | 9/9 outcomes correct; word error 0.10 |
| Tamil, Telugu voice | orders placed correctly in the retailer's script |
| Languages | 10 (Hindi, English, Tamil, Telugu, Gujarati, Marathi, Kannada, Malayalam, Bengali, Odia) |

Notes: Pass/fail is decided by code checking the final order and records, never by an LLM judge. Simulated retailers are more willing than real ones, so conversion is directional.

---

## Slide 11. Business impact (Deliverable D)

| At 5 lakh calls a day | Low | Base | High |
| --- | --- | --- | --- |
| Orders per day | 55,000 | 1,22,500 | 1,80,000 |
| AI cost per order | ₹27 | ₹9 | ₹4.6 |
| Human telecaller cost per order | ₹61 | ₹41 | ₹42 |
| AI cost as % of order value | 1.1% | 0.3% | 0.1% |
| Incremental contribution per month | ₹0.8 cr | ₹6.1 cr | ₹27.8 cr |
| Net per month, counting incremental sales only | –₹2.9 cr | ₹3.4 cr | ₹25.8 cr |

How it moves each lever:
- **Retailer engagement:** every outlet called in its window, in its language, with its own history.
- **Calling productivity:** 5,000 parallel calls; no telecaller ceiling.
- **Order conversion:** suggestion-led opening; repeat-last-order in one turn.
- **Average order value:** basket built to the typical order value; one targeted cross-sell.
- **Assortment penetration:** cross-category and trade-up offers from the retailer's gaps.
- **Cost per order:** ₹9 vs ₹41 human in the base case.

Notes: The robust claim is cost per order. The business case rests on **incrementality**: an AI order may replace a DSR order. We count only 1–4% of captured sell-in as new, and in the low case the agent does not pay back on new sales alone. So a territory-level A/B pilot comes before scale.

---

## Slide 12. From prototype to production (Deliverable E)

| Phase | Scope | Exit criteria |
| --- | --- | --- |
| 0–2 months: Pilot | 2 distributors, Hindi + 1 regional language, real telephony, DMS stock feed, human QA on every call | Order accuracy ≥98%, opt-out <2%, latency p50 <1.5 s |
| 2–4 months: A/B | Territory-level test vs DSR-only control | Proven incremental sell-in, cost per incremental order |
| 4–9 months: Scale | 50+ distributors, 5 languages, SMS/WhatsApp order copy, learned call priority and cross-sell weights | 50,000 calls/day, stable unit economics |
| 9–18 months: National | All languages, 5 lakh calls/day, DMS adapters for major systems, credit-limit checks | Peak 5,000 concurrent calls, per-territory dashboards |

---

## Slide 13. What production needs that a prototype can't prove

- **Data:** near-real-time stock from many DMS systems; credit limits; delivery slots.
- **Compliance:** A2P declaration and commercial number series; cross-sell consent gating (promotional content can make the whole call promotional); DPDP Act handling of contact data; calling hours and opt-outs at platform level; legal review before the pilot.
- **Quality:** a native-speaker test set per language; human-played calls; QA sampling.
- **Learning loop:** use call logs to learn who answers, who orders, and which cross-sells land.
- **Positioning:** a channel between DSR visits that reaches outlets no one calls today, not a replacement for RETINA or the DSR.

---

## Slide 14. Honest limits

- No telephone line in the prototype (the brief allows simulation); barge-in is "start talking stops the agent".
- Hindi latency 1.68 s p50 vs 1.5 s target.
- Five of the ten languages have only been tested offline; the regional wording needs native review.
- Recommendation weights are hand-set on synthetic data.
- Simulated conversion (60%) overstates reality; the model uses 20–50%.

---

## Slide 15. Live demo

1. Pick a retailer → pre-call brief shows what is due and why.
2. Run a call by voice or text: order, change a quantity, ask for "10 boxes", refuse the cross-sell, confirm.
3. Watch the right panel: rules that fire, stock left, the order JSON after the "yes".
4. Panel's surprise scenarios: type them live, or replay any of the 23 offline.
