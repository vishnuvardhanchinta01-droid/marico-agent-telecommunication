# AI-Powered GT Telecalling Agent: Requirements

Draft v1 for the Marico candidate challenge, December 2026. Business requirements come first, then functional and non-functional requirements derived from them, then everything else the build depends on.

## 1. Purpose and scope

This document defines what the telecalling agent must achieve for the business, what it must do on and around a call, and the quality bars it has to meet. It covers two horizons. The **prototype** is what gets built and demoed by 10 Dec 2026. **Production** is the path to large-scale deployment, covered as design and roadmap, not code.

Every requirement has an ID so the architecture, the test harness and the slides can point back to it. Where a requirement only applies to production, it's tagged **\[Prod\]**. Everything else is in scope for the prototype.

## 2. Business context

Marico reaches about 5.8 million outlets in total, with about 1 million served directly. Project SETU aims to raise direct reach to 1.5 million outlets by FY27. Field sales already book orders on local-language PDAs, and Marico has an in-house recommendation engine (RETINA) and algorithmic journey planning.

So the agent is **not** a replacement for DSRs or for RETINA. It's a new ordering channel that:

- takes reorders between DSR visits, so stock-outs don't wait for the next beat
- serves outlets that don't justify a frequent physical visit, which matters most for newly direct SETU outlets
- uses recommendations as an input and feeds call outcomes back as data

## 3. Business requirements

**BR-01 Incremental volume.** The agent must drive orders that wouldn't otherwise happen, not just move orders from a DSR visit to a phone call. Success measure: incremental sell-in per outlet against a control territory.

**BR-02 Calling productivity.** The cost per confirmed order must be clearly lower than a human telecaller's, at equal or better order accuracy. Success measure: cost per order, orders per calling hour.

**BR-03 Order value and assortment, without pushiness.** The agent should raise average order value and SKUs per outlet through relevant suggestions, but never at the cost of retailer trust. Success measure: AOV and lines per order, always read alongside the counter-metrics in section 3.1.

**BR-04 Retailer relationship.** The agent must respect do-not-call, preferred calling windows, "busy" and "not interested", and must make at most one cross-sell attempt per call. It must never promise discounts, schemes or delivery dates it can't back up.

**BR-05 Distributor reliability.** Every confirmed order must be fulfillable: within available stock at the retailer's own distributor, at the correct billing price, with no duplicates. Scarce stock must be shared sensibly across that distributor's retailers, not given to whoever was called first.

**BR-06 Retailer's language.** The agent must speak the retailer's preferred language and follow them if they switch mid-call.

**BR-07 Every call produces value.** Calls without an order must still produce a usable record: callback, complaint, escalation, DNC request or market insight (for example a competitor scheme).

**BR-08 Explainable and tunable.** A sales manager must be able to see why a retailer was called and why a quantity was suggested. Business rules (thresholds, caps, weights) must be changeable through configuration, not prompt edits.

**BR-09 Compliance.** Calling must follow telecom commercial-communication rules and data protection law, including disclosure that the caller is an automated assistant. \[Prod for the regulatory parts; disclosure applies to the prototype.\]

**BR-10 Path to scale.** The design must show a credible, phased route from a pilot territory to about 5 lakh calls per day across geographies, languages and distributor networks.

### 3.1 Business KPIs and counter-metrics

| KPI | Definition | Counter-metric that must be watched with it |
| --- | --- | --- |
| Incremental sell-in | Sell-in per outlet, treated minus control territory | Retailer returns of pushed stock |
| Conversion rate | Connected calls ending in a confirmed order | Opt-out / DNC request rate |
| Average order value | Confirmed order value per order | Complaint rate |
| Assortment | Distinct SKUs per outlet per month | Cross-sell refusals per call |
| Cost per order | All-in calling cost / confirmed orders | Order accuracy (wrong SKU or quantity) |
| Order accuracy | Confirmed orders matching what the retailer meant | Escalation rate |

### 3.2 How the pilot proves value \[Prod\]

The pilot randomizes at the **distributor-territory** level, not the retailer level. Retailers under one distributor share stock, so AI-called retailers could drain stock that control retailers would have bought. Territory-level randomization avoids that spillover.

## 4. Stakeholders

- **Retailer** (kirana, mini-mart, provision store): wants quick ordering in their language, honest stock answers and a clear delivery expectation.
- **Distributor**: wants fulfillable, correctly priced orders and no duplicates.
- **DSR and area sales manager**: want the agent to complement their beat, not undercut it, and want escalations with context.
- **Sales operations**: owns call planning rules and configuration.
- **Marico IT and digital**: owns integration with DMS, order systems and RETINA.
- **Legal and compliance**: owns telecom and data protection obligations.

## 5. Functional requirements

Grouped in pipeline order. Each group notes whether code or the LLM is responsible. The governing principle: **business decisions are made by deterministic code; the LLM understands speech and phrases replies.**

### 5.1 Data ingestion and validation (code)

- **FR-01** Load all sheets, join retailer to distributor, and map every purchase-history row to a product and price.
- **FR-02** Run validation checks and produce a short data-quality report. At minimum: DNC retailers flagged (including R001, the brief's example retailer), README counts vs actual counts (200 inventory rows, 19 scenarios), units with no conversion (boxes), SKUs sold in multiple pack sizes (Saffola Gold 1L and 5L), and stock snapshot date.
- **FR-03** Attach a freshness timestamp to every stock value. Stock older than a configured age is treated as provisional.

### 5.2 Call planning (code, batch)

- **FR-04** Exclude retailers with Do\_Not\_Call = Yes, retailers called within a configured cool-off period, and calls outside the preferred calling window. Pending callbacks are scheduled first.
- **FR-05** Rank each retailer's SKUs by due-ness: estimated days of cover from last order quantity, average monthly quantity and days since last order. Due-ness is used to **rank**, not to filter, because on this data most rows look due.
- **FR-06** Score each retailer by the value of its top-ranked SKUs, adjusted by segment, with a penalty for recent unanswered calls. Output a ranked call list per distributor and calling window.
- **FR-07** Where a distributor's stock of a SKU is less than the combined suggested quantity across its call list, allocate that stock across retailers by priority before any call starts. (In the data, 125 of 200 distributor-SKU pairs have more monthly demand than stock.)

### 5.3 Pre-call brief (code)

- **FR-08** For each scheduled call, build a compact brief: retailer name, language, distributor, top 3 to 4 SKUs, suggested quantity per SKU, the last order quantity for each, allocated stock, one cross-sell candidate with its mechanic, and expected delivery slot (placeholder in prototype).
- **FR-09** Stop adding SKUs once the suggested basket reaches about the retailer's Typical\_Order\_Value. Summing last orders across all ten SKUs would give about 2.5 times the typical order, which is unrealistic.
- **FR-10** Suggested quantity covers one purchase cycle minus estimated units left, is capped at 1.2 times the last order and at allocated stock, and is never below MOQ.
- **FR-11** The LLM receives only this brief, never the full dataset.

### 5.4 Call opening (LLM phrasing, code rules)

- **FR-12** Greet the retailer by name in their preferred language and state that this is an automated assistant calling on behalf of their distributor or Marico.
- **FR-13** Confirm the right person before mentioning any purchase history. If it's the wrong person, apologize, share nothing and log a callback.
- **FR-14** If the retailer is busy, offer a callback time and end politely.

### 5.5 Understanding each turn (LLM)

- **FR-15** Convert each utterance into a fixed schema: intent, raw product mentions, quantity, unit, detected language, confidence, and soft signals (busy, annoyed, competitor mention, complaint, discount request, wants a human).
- **FR-16** Normalize spoken and colloquial numbers in all supported languages to a number plus unit. Unknown units are returned as unknown, never guessed.
- **FR-17** If the output doesn't match the schema, retry once, then ask the retailer to repeat.

### 5.6 Entity resolution (code)

- **FR-18** Map product mentions to SKU IDs through an alias table (brand, colloquial names, pack descriptions). One match: accept. Several matches: ask which one. No match: ask or offer the nearest in-stock product.
- **FR-19** Convert units using a known conversion table. "Box", "carton" and other undefined units always trigger a clarifying question.

### 5.7 Order rules (code)

- **FR-20** Quantity can never exceed allocated stock at the retailer's mapped distributor. If short, state what's available and offer that amount or an alternative.
- **FR-21** Reserve stock softly when an item enters the cart. Release it on hang-up, removal or timeout. Decrement stock atomically on commit.
- **FR-22** Price every line at Distributor\_Billing\_Price\_INR. The LLM can't set or change prices.
- **FR-23** Never offer or agree to a discount or scheme. Log discount requests and offer escalation.
- **FR-24** Quantities above 3 times the retailer's average monthly quantity for that SKU, or far from what they usually buy, require explicit item-level confirmation ("fifty? you usually take fifteen").
- **FR-25** Order total far above the retailer's typical order value is flagged for confirmation and logged.

### 5.8 Dialogue management (code state machine)

- **FR-26** The call follows states: pre-call checks, opening, identity, discovery, order capture, cross-sell, read-back, confirmation, close. Side states: callback, complaint, escalation, DNC, wrong person.
- **FR-27** Support a **repeat last order** path: load the previous order, apply stock caps, then go to read-back.
- **FR-28** Any change after a read-back (add, remove, change quantity) invalidates that read-back and requires a fresh one.
- **FR-29** A language switch by the retailer switches the agent's language from the next reply without losing cart state.
- **FR-30** After two failed clarifications on the same item, offer a human or a callback instead of looping.

### 5.9 Cross-sell (code)

- **FR-31** Attempt at most one cross-sell per call, only after the main order is captured, and only if no busy or annoyed signal was detected.
- **FR-32** Treat the Cross\_Sell\_Opportunity values as distinct mechanics: replenishment reminder, cross-category suggestion, pack trade-up, or none. The suggested product must be in stock and not already in the cart.
- **FR-33** A refusal ends the cross-sell for the rest of the call.
- **FR-34** Cross-sell can be switched off per retailer or region by configuration (needed for consent rules) \[Prod\].

### 5.10 Escalation and non-order outcomes (code, using LLM signals)

- **FR-35** Escalate on: explicit request for a human, complaint, discount demand, two failed clarifications, repeated low STT confidence, annoyance on two turns, or an outlier order.
- **FR-36** Every escalation creates a ticket with a short conversation summary, retailer ID and reason.
- **FR-37** Non-order calls produce the matching record: callback task with time, complaint record, DNC request, or market insight note.

### 5.11 Read-back and confirmation (LLM phrasing, code rules)

- **FR-38** Read back the current cart in short form: item count, each SKU and quantity, and total. Ask for explicit confirmation.
- **FR-39** Commit only on explicit confirmation and only if the cart hasn't changed since the read-back (cart hash match).
- **FR-40** Every order has an idempotency key so retries can't create duplicates.
- **FR-41** Send the itemized order by SMS or WhatsApp after the call \[Prod\].

### 5.12 Output records (code)

- **FR-42** Confirmed orders are written as JSON with: retailer ID, distributor ID, call ID, timestamp, language, lines (SKU, quantity, unit price, line value), total, confirmation status, stock freshness flag, and idempotency key.
- **FR-43** Every call, with or without an order, logs: plan reason, recommendations offered, what was accepted or refused, signals, escalations and outcome.

### 5.13 Learning loop (code) \[Prod\]

- **FR-44** Use call logs to learn the call-priority weights (for example, a model predicting answer and order) and cross-sell acceptance per pair, replacing hand-set weights once enough real data exists.

### 5.14 Demo interface

- **FR-45** Show the live transcript, current call state, cart, stock checks and the final JSON side by side.
- **FR-46** Offer a text-mode fallback using the same engine, plus a pre-recorded voice backup.
- **FR-47** Let the presenter load any retailer and any scenario quickly, including surprise ones.

### 5.15 Test harness

- **FR-48** Run all 19 Call\_Scenarios plus extra surprise and adversarial cases in text mode, with a simulated retailer.
- **FR-49** Pass/fail is decided by deterministic checks on outcomes and records. An LLM judge may score naturalness, but never decides pass/fail.
- **FR-50** Include a small set of human-played calls in Hindi and Telugu, reported separately from simulated results.

### 5.16 Scenario traceability

| Scenario | Covered by |
| --- | --- |
| Happy-path reorder | FR-08 to FR-10, FR-38 to FR-42 |
| Busy / not interested | FR-14, FR-37 |
| Out of stock, stock cap | FR-07, FR-20, FR-21 |
| Quantity change mid-call | FR-28 |
| Language switch | FR-29 |
| Complaint | FR-35 to FR-37 |
| Box vs piece, ambiguous quantity | FR-16, FR-19 |
| Discount request | FR-23 |
| Wants a human | FR-35, FR-36 |
| SKU ambiguity | FR-18 |
| Wrong person | FR-13 |
| Do not call | FR-04, FR-37 |
| Unclear speech | FR-17, FR-24, FR-30 |
| Competitor scheme mentioned | FR-15, FR-37 |

## 6. Non-functional requirements

### 6.1 Performance

- **NFR-01** Response latency from end of retailer speech to start of agent speech: target p50 under 1.5 s and p95 under 2.5 s. Measured and reported in the prototype.
- **NFR-02** The agent stops speaking when the retailer interrupts (barge-in), and ignores short backchannels like "haan" or "ji" as interruptions.
- **NFR-03** Call planning for the full retailer base runs as a batch job with no LLM calls.

### 6.2 Accuracy and quality

- **NFR-04** All 19 provided scenarios pass in the harness before the demo.
- **NFR-05** Zero confirmed orders over stock, at a wrong price, or with an unconfirmed quantity change, across all harness runs.
- **NFR-06** Order accuracy (SKU and quantity match the intended order) is reported per language.

### 6.3 Reliability

- **NFR-07** STT, TTS and LLM sit behind interfaces with a fallback provider. A provider failure reschedules the call instead of producing a broken one.
- **NFR-08** No order is lost or duplicated if a call drops after confirmation (idempotent commit, durable write).

### 6.4 Scalability \[Prod\]

- **NFR-09** Call workers are stateless, with session state in a shared store, so capacity grows by adding workers.
- **NFR-10** Plan for about 5,000 concurrent calls at peak. 40% of retailers prefer 17:00 to 19:00, so 5 lakh calls a day concentrates heavily in the evening. Retries and no-answers push dial capacity higher.
- **NFR-11** Queues are partitioned by language and distributor so a new language or region can be added without touching others.
- **NFR-12** Stock reservation and decrement stay consistent under concurrent calls for the same distributor and SKU.

### 6.5 Security and privacy

- **NFR-13** Only the pre-call brief reaches the LLM. No bulk retailer data in prompts.
- **NFR-14** Personal data (contact person, phone number) is handled under India's DPDP Act: minimal retention, access control, encrypted at rest \[Prod\].
- **NFR-15** The prototype uses synthetic contact IDs only and makes no real phone calls, as the brief requires.

### 6.6 Compliance \[Prod\]

- **NFR-16** Automated calling is declared to the telecom provider as A2P calling, and calls use the designated commercial number series.
- **NFR-17** Mixing promotional content into a commercial call can make the whole call promotional. Cross-sell is therefore controlled by consent configuration (FR-34). Explicit consent is collected at onboarding through the distributor or DSR.
- **NFR-18** Calling hours, DNC preferences and opt-out requests are honored at the platform level, not just in the dialogue.
- **NFR-19** All compliance points go through legal review before any live pilot.

### 6.7 Observability and auditability

- **NFR-20** Every recommendation and every decision is traceable to the rule and inputs that produced it.
- **NFR-21** Dashboards per language and territory: pass rate, latency, conversion, escalation, opt-out and complaint rates. A human QA team samples a share of calls each week \[Prod\].

### 6.8 Configurability and maintainability

- **NFR-22** Thresholds, caps, weights, calling windows, cool-off periods and escalation triggers live in configuration.
- **NFR-23** Adding a language means adding: STT/TTS language code, alias table entries, number-normalization tests and a native-speaker test set. No changes to business logic.

### 6.9 Cost

- **NFR-24** Cost per call (telephony, STT, TTS, LLM) is tracked per call. Expected to be a few rupees, small against typical orders of roughly Rs 2,600 to Rs 12,000, so conversion and incrementality drive the economics, not AI cost.

### 6.10 Voice experience

- **NFR-25** Agent turns stay short (one or two sentences). Brand names are never translated. Numbers and prices are spoken naturally in the current language.

## 7. Data findings that shape the requirements

- R001 Sharma Traders, the example retailer in the brief, is Do\_Not\_Call = Yes.
- README says 100 inventory rows and 20 scenarios; the file has 200 and 19.
- MOQ is 1 for every SKU, so the MOQ check exists but has no practical effect on this data.
- About 51% of retailer-SKU rows give zero or negative estimated stock left, and about 68% look due. Days since last order has almost no correlation with purchase frequency. Due-ness can rank but not filter.
- Co-purchase lift across SKUs ranges from about 0.6 to 1.3 with a mean near 0.95, which is noise. Lift-based cross-sell is a production feature, not a prototype one.
- Cross\_Sell\_Opportunity has five values covering different mechanics (replenishment, cross-category, trade-up, none).
- In 125 of 200 distributor-SKU pairs, the retailers' combined monthly demand exceeds stock.
- All stock is stamped 20 Nov 2026.

## 8. Assumptions

- Each retailer orders only through its mapped distributor (real retailers also buy from wholesalers, so real depletion estimates will be noisier).
- "10 litres of Saffola Gold" means ten 1L packs unless the retailer says otherwise, and the agent confirms.
- Expected delivery slot is a placeholder until distributor beat data is available.
- Average call length is about 3 minutes for planning numbers.

## 9. Constraints

- Submission due 10 Dec 2026, end of day.
- No real calls or real customer data.
- Free or low-cost compute and API tiers for the prototype.
- Live demo must survive three surprise scenarios chosen by the panel.

## 10. Out of scope for the prototype

- Credit limits and outstanding dues (needed in production: distributors won't deliver over limit).
- Real DMS or order-system integration.
- All ten languages in voice (prototype: Hindi and English, Telugu if time allows; others covered in the roadmap).
- Learned weights and lift-based cross-sell.
- SMS or WhatsApp order confirmations.
- Telephony and telecom registration.

## 11. Risks

| Risk | Effect | Mitigation |
| --- | --- | --- |
| STT mishears numbers on noisy, low-quality audio | Wrong orders | History sanity check (FR-24), per-item confirmation, read-back |
| Latency above target | Unnatural calls, hang-ups | Measure on day 1, stream TTS, fillers, in-process rules |
| LLM schema failures | Stuck calls | Retry then re-ask (FR-17), deterministic fallbacks |
| Simulated retailers too cooperative | Harness passes, demo fails | Adversarial personas, human-played calls (FR-50) |
| Stock contention across calls | Oversell or unfair allocation | Allocation, reservation, atomic commit (FR-07, FR-21, NFR-12) |
| Orders not incremental | No business case | Territory-level A/B (section 3.2) |
| Cross-sell triggers promotional-call rules | Compliance exposure | Consent-gated cross-sell (FR-34, NFR-17) |
| Single vendor outage | All calls fail | Provider fallback (NFR-07) |

## 12. Open questions

- Is the 5 lakh calls per day target meant to include indirect outlets? If so, order routing through wholesalers needs its own design.
- Who owns the call legally: Marico or the distributor? This decides consent, numbering and caller identity.
- Which DMS systems do distributors run, and how fresh can stock data realistically be?
- What delivery commitment can the agent state on a call?
- Should the agent's recommendations come from RETINA in production, with this engine as a fallback?

## 13. Mapping to the brief's deliverables

| Brief deliverable | Sections that feed it |
| --- | --- |
| A. Working prototype | 5, 6.1 to 6.3, 6.10 |
| B. Architecture and scale roadmap | 5, 6.4, 6.7, 6.8 |
| C. Business logic | 5.2, 5.3, 5.7, 5.9, 5.10, 7 |
| D. Business impact | 3, 3.1, 3.2, 6.9 |
| E. Prototype to production | 6.4 to 6.6, 10, 11, 12 |
