# Pre-demo checklist: results

Run on 10 Dec 2026, offline (rule-based understanding, fake voice). Sarvam credits are at zero, so no live
LLM or voice calls were made. Every PASS / FIXED item has an automated test in `tests/test_checklist.py`
(60 tests) or the existing suite; the full suite is **210 passed**, `scripts/run_all_evals.py` gives
**23/23 scenarios, 0 safety violations**.

Some checklist items come from a different design (an agent called "Priya", Gemini, a `place_order` tool,
"10 tools", ₹5.6 vs ₹19). Our build uses Sarvam, a deterministic engine and no tool calling; those rows say
what our equivalent is.

**Legend:** PASS = already worked, test added · FIXED = was missing or wrong, changed today, test added ·
LIVE = needs a real mic/voice call · N/A = not part of our design (equivalent given) · GAP = not done.

## Totals

| Status | Count |
| --- | --- |
| PASS | 46 |
| FIXED today | 22 |
| LIVE (needs your mic check) | 5 |
| N/A (different design; our equivalent passes) | 4 |
| **Total checks** | **77** |
| GAP (listed at the end) | 2 |

## 1. Call start and shop check

| Check | Status | Evidence / what changed |
| --- | --- | --- |
| Greets by name, confirms shop before any order | PASS | First line names the shop and asks; no products until "haan". The data has no owner names, so it confirms the shop |
| Wrong person: no order, asks for a better time | PASS | `wrong_person` outcome + callback record |
| Shop doesn't match: ends politely | PASS | "Maaf kijiye, shayad galat number…" |
| Busy: callback inside preferred window | FIXED | Callback record now carries the retailer's window |

## 2. Who gets called and when

| Check | Status | Evidence / what changed |
| --- | --- | --- |
| DNC never dialled | PASS | Excluded from the plan; demo start returns closed with no agent line |
| Nobody called outside their window | PASS | `in_window` + call list per window |
| Call list ranked, top 10 sensible | FIXED | New `plan.call_list()` sorted by priority (due-SKU value × segment). Top 10: 7 High/Medium shops with above-median monthly sales (R055, R013, R074…) |
| Unknown retailer ID: no crash | FIXED | Demo returns HTTP 400; `run_all_evals.py --say R999` prints a clear message |

## 3. Taking the order

| Check | Status | Evidence / what changed |
| --- | --- | --- |
| Suggestions from purchase history | PASS | Every suggested SKU is in that retailer's history (checked for 20 retailers) |
| Quantities in words and numbers | PASS | "pandrah"→15, "ten"→10, "12 pieces"→12 |
| "do carton", "50 pieces" | PASS | Carton size unknown → asks pieces; 50 vs usual 6 → confirms first |
| Vague product → clarifying question | PASS | "parachute 6" → which pack |
| Product not in master refused gracefully | FIXED | Other brands (Colgate, Dabur, Patanjali…) now get "not a Marico product, which one do you need?" instead of a generic question |
| Quantity change, latest wins | FIXED | "nahi, 15 kar do" used to be read as "no"; now updates the quantity |
| Remove one item only | FIXED | New: "saffola gold hata do" removes only that line (before, it asked which pack) |
| Several products in one order | PASS | Two-line order placed |

## 4. Stock and MOQ

| Check | Status | Evidence / what changed |
| --- | --- | --- |
| Stock at mapped distributor only | PASS | Ledger keyed by the retailer's distributor |
| More than stock: offers available, never more | PASS | Asked 20 of 13 → offers 13 → order 13 |
| Zero stock: says so, offers alternative | PASS | Livon 100 ml (0) → offers Livon 50 ml |
| Below MOQ: asks minimum, never places below | FIXED | Engine already refused; the agent now says "minimum is N, shall I make it N?" (data has MOQ 1 everywhere; tested with MOQ 6) |
| Exactly at MOQ, exactly at stock | PASS | Both place |
| Two orders can't oversell the same stock | FIXED | Demo now shares one stock ledger across calls: call 1 takes all 13, call 2 is told it's out of stock |

## 5. Price and value

| Check | Status | Evidence |
| --- | --- | --- |
| Billing price, not MRP | PASS | Unit price = billing price ≠ MRP |
| Read-back total = saved JSON | PASS | Total in the spoken read-back equals `order_value_inr` |
| Line and grand totals with mixed quantities | PASS | 10×176 + 3×168 checked |

## 6. Confirmation gate

| Check | Status | Evidence / what changed |
| --- | --- | --- |
| Nothing placed without explicit yes after read-back | PASS | No yes → no order |
| "Haan theek hai, but…" is not a yes | FIXED | **Was placing the order.** Now a hedged yes ("but", "lekin", "ek minute", "wait") asks what to change |
| "No" at summary → edit → confirm again | PASS | Fresh read-back after the edit, then order with the new quantity |
| Cancel before confirming: nothing saved | FIXED | "cancel karo" used to loop back to the read-back; now ends with nothing placed |
| Cancel after confirming: honest | PASS | Call is closed after the order; no fake "cancelled" message (cancellation would go to the distributor) |
| Model can't bypass the gate (`place_order`) | N/A → PASS | No tool calling in our design: the LLM only fills a schema. Tested: an LLM returning "place_order" places nothing; commit without read-back, without yes, or after a change is refused |

## 7. Cross-sell

| Check | Status | Evidence |
| --- | --- | --- |
| From the retailer's preferences | PASS | Picked from `Cross_Sell_Opportunity` |
| Once, dropped after "no" | PASS | One offer per call; refusal recorded |
| Accepted cross-sell goes through stock and confirm | PASS | Stock-capped, then read-back, then yes |

## 8. Language and conversation quality

| Check | Status | Evidence |
| --- | --- | --- |
| English, Hindi, Hinglish, switch midway | PASS | CS05 offline; Tamil/Telugu/Gujarati live earlier |
| Assamese Tier 2 fallback | PASS | Understood, answered in Hindi (no Sarvam Assamese voice) |
| Short turns, no repeated lines | PASS | All 23 scenarios: ≤40 words per turn (except suggestion/read-back), no line repeated back to back |
| Barge-in | LIVE | Talking or clicking the mic stops the agent's audio; not verified on a real call |
| Numbers and prices spoken clearly | LIVE | Text is formatted ("2,184 rupaye"); listen on a real call |

## 9. Difficult conversations

| Check | Status | Evidence / what changed |
| --- | --- | --- |
| Complaint logged, no callback promised | FIXED | **Old reply promised "sales team will contact you".** New reply only says it's logged and passed on. Regional translations of that line removed (English until re-translated) |
| Angry/rude retailer: calm close | FIXED | New: abusive words → apologise, end, nothing placed |
| Discount: promises nothing | PASS | No number or percentage offered; logged |
| Off-topic brought back politely | FIXED | New "I can only help with your Marico order" line |
| "Are you a robot?" answered honestly | FIXED | New: "Yes, I'm an AI sales assistant…" (Hindi and English) |
| Credit/payment question: safe reply | FIXED | **Was treated as "busy" and hung up.** Now: terms are the distributor's, nothing promised, noted for the sales team |

## 10. Call ending

| Check | Status | Evidence / what changed |
| --- | --- | --- |
| Silence 8 s after closing line ends the call | PASS | The call is already closed when the closing line is said |
| Silence 15 s after a question ends the call | FIXED | New `silence()` rule (config `call.silence_end_sec`), demo timer in live mode: polite close, nothing placed, callback |
| Wrap-up at 6 min, stop at 8, nothing unconfirmed placed | FIXED | New: at 6 min it moves to read-back; at 8 min it stops without placing (config `call.wrap_up_sec`, `max_sec`) |
| "Bye" midway ends cleanly | FIXED | **"ok bye" used to count as "ok" = yes to the suggestion.** Now ends with nothing placed |
| Transcript and outcome saved for every ending | PASS | Checked for order, callback, wrong person, no order, bye, dropped |

## 11. Failures and recovery

| Check | Status | Evidence / what changed |
| --- | --- | --- |
| Gemini fails → retry → backup model | N/A → PASS | We use Sarvam. Equivalent: retry inside the client, `FallbackChat` switches provider, and if the LLM is down the call continues on rule-based understanding (tested) |
| Voice fails → text fallback | PASS | Demo shows the speech error; the text box keeps the same call going |
| Dropped call resumes, no duplicate | FIXED (part) / GAP (resume) | New "Hang up": nothing placed, callback keeps the cart. Resuming that cart on the next call is **not built** |
| Noisy line → asks to repeat | PASS | Unclear speech → "please repeat"; twice → escalate |
| Missing API key / bad data file → clear error | PASS | "SARVAM_API_KEY not set"; missing workbook raises a file error. Live mode without a key falls back to rules |
| Same order confirmed twice → saved once | PASS | Idempotency key |

## 12. Outputs and data

| Check | Status | Evidence / what changed |
| --- | --- | --- |
| Order JSON fields | PASS | Retailer, distributor, lines, qty, unit price, value, total, timestamp, status, idempotency key |
| Transcript JSON complete | PASS | Per-call JSON with transcript, records, outcome |
| Outcome recorded correctly | PASS | order_placed, no_order, callback, dnc, escalated, wrong_person, dropped, no_response, time_limit |
| Stock goes down after an order | FIXED | Demo stock is now shared across calls; it goes down after each order ("replay" still starts from the snapshot) |
| Samples in `samples/` | FIXED | `samples/order_sample.json`, `transcript_order_call.json`, `transcript_callback_call.json` |

## 13. Demo console

| Check | Status | Evidence |
| --- | --- | --- |
| Pick retailer, start, talk, live transcript + order panel | PASS | Endpoint tests + browser check yesterday |
| Second call without restart | PASS | 20 calls in a row in one app |
| Your laptop/browser with mic permission | LIVE | Needs you: Chrome, allow microphone, Live mode (needs Sarvam credits) |

## 14. Scenario harness

| Check | Status | Evidence |
| --- | --- | --- |
| All Call_Scenarios pass | PASS | 19/19 (the workbook has 19, not 20) + 4 extra = 23/23 |
| New scenario in a minute | PASS | `run_all_evals.py --say R003 "haan" "…"`, or type it in the demo |
| All unit tests pass | PASS | 210 passed |

## 15. Scale checks

| Check | Status | Evidence |
| --- | --- | --- |
| 20 calls back to back, no shared state | PASS | 20 retailers in one app: unique call IDs, no leaked lines, no errors |
| Cost and latency measured | PASS | `reports/metrics_*.json`, `eval_summary.md` (₹1.47/call, 1.45–1.68 s p50) |

## Rubric items from your list

| Item | Status | Note |
| --- | --- | --- |
| One clean live voice call end to end on the console | LIVE | Needs Sarvam top-up; last live voice runs (9 Hindi, 1 Tamil, 1 Telugu) were correct, but the console mic hasn't been used on a real call |
| Text fallback if voice or the LLM drops | PASS | Tested both |
| Sample order JSON and transcript in `samples/` | FIXED | Added |
| Cost per call "₹5.6 vs ₹19" in docs | N/A | Our numbers come from our model: ₹3 per connected call (AI + telephony), ₹9 per order vs ₹41 for a human (base case, labelled as estimates in `business_impact.md` and the deck) |
| Scalability deck matches the code ("10 tools") | N/A | We have no tools; the deck describes our real components, matching the code |
| Review decks, export PDF | PASS | `submission/*.pdf` (solution deck updated to 210 tests) |
| Backup demo video | LIVE | You record it (2–3 min, screen recording of `scripts/demo.py`) |
| Ready for 3 surprise scenarios | PASS | Rules in `config.yaml`, phrases in `agent/nlu.py` PATTERNS, wording in `agent/nlg.py`; `--say` runs a new case in seconds |

## Gaps left

1. **Resume a dropped call** with its cart on the callback (the cart is saved in the callback record; reloading it isn't built).
2. **Regional wording for the 11 new lines** (robot answer, credit, cancel, etc.): English in regional calls until translated (about ₹1 once credits are topped up).

## What you must check live (needs Sarvam credits, ~₹100)

1. One full mic call on the console in Chrome (allow the microphone): greeting, order, change, confirm.
2. Barge-in: talk over the agent and check it stops.
3. Numbers and prices sound right.
4. The 15-second silence close in Live mode.
5. Record the backup video.
6. If time: one Tamil or Telugu mic call.
