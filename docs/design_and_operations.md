# Design choices, failure modes and pilot plan

This build combines two prototypes of the same case study:

- **marico-telecalling** (this repo, the base): code decides, the language model only understands and speaks.
- **marico-1** ("Priya"): the model holds the whole conversation and acts only through 10 tools. Each tool
  checks the rules in code.

We kept the first design and ported the useful parts of the second. Those parts are cancel and amend after
confirmation, the false-claim guard, restocking a cancelled order, and the production next steps below.

## Alternative design considered: model-led with tools (marico-1)

| | Code-led (chosen) | Model-led with 10 tools (marico-1) |
|---|---|---|
| Who decides the next step | State machine in `agent/dialogue.py` | The LLM, through tool calls |
| Rules (stock, price, MOQ, explicit yes, DNC) | In code, always applied | In each tool, applied when the model calls it |
| Wording | Fixed templates in 10 languages, reviewed once | Generated every turn; needs a false-claim guard |
| When the LLM is down or slow | Rule-based understanding keeps the call going | The call stops |
| Cost and latency | One small LLM call per turn (understanding only) | Larger prompt plus tool round trips each turn |
| Tested live | Hindi, Tamil and Telugu calls; mic calls with pauses | Offline tests; realtime voice not tested live yet |
| Strength | Predictable, auditable, cheap | More natural on unusual turns |

**Why code-led:** the risks are wrong orders and false promises, so every money or stock decision stays in code
the reviewer can test. The model is only used for understanding, which is where it is strongest. If the
understanding fails, the rules take over.

## Failure modes and what the agent does

| Failure | Detection | Behaviour | Test |
|---|---|---|---|
| LLM down, out of credit or slow | HTTP error or timeout after 8 s | Rule-based understanding for the turn; console shows a banner | `test_demo.py` outage, `test_11_*` |
| LLM returns invalid JSON | Schema check, one retry | Rule result used, no "please repeat" | `test_model_unusable_reply_*` |
| LLM invents a product or quantity | Reconcile against the words said | The words win (pack sizes, bare counts) | `test_model_cannot_swap_*`, `test_live_*` |
| Speech-to-text fails | Exception in `/api/voice` | Error shown; the text box continues the same call | `test_11_voice_failure_*` |
| Mishearing ("Beas" for "bas") | One-word normaliser | Read as the intended word | `test_misheard_bas_is_bas` |
| Noise or unclear speech | Empty or garbled transcript | Asks to repeat; hands over after 3 unclear turns | `test_11_noisy_line_*` |
| Retailer pauses mid-sentence | Click-to-talk (default); hands-free waits 1.8 s | Nothing is cut off | browser test, mic-style calls |
| Line drops | Hang-up or `hangup()` | Nothing unconfirmed placed; cart saved and offered on the next call | `test_dropped_call_resumes_*` |
| Silence | 15 s timer after the agent stops talking | "Are you still there?", then a polite close | `test_10_silence_*` |
| Call too long | Clock in `CallSession` | Read-back at 6 min, stops at 8 min, nothing unconfirmed placed | `test_10_wrap_up_*` |
| Double confirmation | Idempotency key | One order file | `test_11_same_order_*` |
| Two calls on the same stock | Shared ledger with reservations | The second call is offered what is left | `test_4_two_calls_*` |
| Cancel or change right after confirming | One turn after the order | Order marked cancelled or superseded, stock returned, honest reply | `test_6_cancel_*`, `test_6_amend_*` |
| Reply claims something untrue | Claim guard in `_say` and `check_reply` | Blocked and replaced; logged | `test_false_claim_guard_*` |

## Pilot plan (4 weeks, 1 distributor)

1. **Week 0, set-up:**
   - One distributor and about 200 retailers in two languages (Hindi plus one regional).
   - Consent and recording notice.
   - Stock read from the distributor system at call time.
2. **Week 1, shadow:**
   - The agent calls and humans listen in.
   - Orders go to a review queue, not to billing.
   - Measure order accuracy per language and hand-over reasons.
3. **Weeks 2–3, live on half of the list:**
   - Orders post to the distributor system, retry-safe.
   - A/B against human telecallers on conversion, average order value, cost per order and complaints.
4. **Week 4, decide:**
   - Go if order accuracy is at least 98%, conversion is within 10% of humans, cost per order is below the
     human cost, and there are no false promises.
   - Then add languages one at a time, each with a native-speaker review of the templates.

## Production next steps (from marico-1's NEXT_STEPS, adapted)

- **Telephony:** a SIP/PSTN gateway (Exotel, Twilio) in front of the voice loop; consent-based calling.
- **Order system:** POST `outputs/orders/*.json` with the idempotency key; feed acknowledgements back.
- **Live inventory:** read and reserve stock in the distributor system, not from a snapshot.
- **Pack master:** case and box sizes, so "2 boxes" converts safely.
- **Monitoring:**
  - per-language dashboards: conversion, order value, hand-overs, guard hits
  - weekly transcript review
- **Scale:** one session per call, shared ledger in Postgres or Redis, queue scheduled by calling window.
