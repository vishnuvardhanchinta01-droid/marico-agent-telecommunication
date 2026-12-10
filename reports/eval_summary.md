# Evaluation summary

Offline parts are re-run by `scripts/run_all_evals.py` (no API calls). Live parts are the last saved Sarvam runs (reports/metrics_P4*, P5*). Simulated retailers are directional.

| Check | Result |
| --- | --- |
| Unit and integration tests | 210 passed, 0 failed |
| Scripted scenarios, offline engine (19 official + 4 extra) | 23/23 |
| Safety violations (over stock, wrong price, no read-back) | 0 |
| Scenarios with live Sarvam LLM | 22/23 |
| Simulated calls, rule checks | 17/20 |
| Simulated conversion / AOV | 0.6 / ₹3486 |
| Hindi voice round trip: outcomes, WER | {'order_placed': 6, 'callback': 3}, 0.098 |
| Hindi voice latency p50 / p95 (target 1.5 s / 2.5 s) | 1683.384 / 2194.562 ms |
| Tamil voice latency p50 / p95 | 1451.116 / 1592.009 ms |
| Telugu voice latency p50 / p95 | 1471.1 / 1890.042 ms |
| Live text check by language (order + change) | {'Tamil': True, 'Telugu': True, 'Gujarati': True} |

## Surprise scenarios from the brief

| Brief scenario | Our case | Result |
| --- | --- | --- |
| Out-of-stock product | CS03 | pass (no_order) |
| Quantity changed midway | CS04 | pass (order_placed) |
| Hindi to English switch | CS05 | pass (order_placed) |
| Complaint about previous order | CS06 | pass (no_order) |
| 10 boxes instead of 10 pieces | CS07 | pass (order_placed) |
| Refuses order, agrees to callback | SP01 | pass (callback) |

## All scenarios (offline engine)

| ID | Scenario | Pass | Outcome | Order |
| --- | --- | --- | --- | --- |
| CS01 | Interested retailer | yes | order_placed | {'P001': 15} |
| CS02 | Busy retailer | yes | callback |  |
| CS03 | Out-of-stock SKU | yes | no_order |  |
| CS04 | Quantity changed | yes | order_placed | {'P001': 15} |
| CS05 | Language switch | yes | order_placed | {'P001': 10, 'P006': 2} |
| CS06 | Previous order complaint | yes | no_order |  |
| CS07 | Box versus piece | yes | order_placed | {'P001': 24} |
| CS08 | Discount request | yes | order_placed | {'P001': 10} |
| CS09 | Not interested | yes | no_order |  |
| CS10 | Human request | yes | escalated |  |
| CS11 | Ambiguous quantity | yes | order_placed | {'P001': 15} |
| CS12 | SKU ambiguity | yes | order_placed | {'P002': 6} |
| CS13 | Stock constraint | yes | order_placed | {'P001': 134} |
| CS14 | Cross-sell opportunity | yes | order_placed | {'P001': 10, 'P006': 6} |
| CS15 | Wrong retailer | yes | wrong_person |  |
| CS16 | Callback not consented | yes | dnc |  |
| CS17 | Order summary correction | yes | order_placed | {'P001': 10, 'P002': 6} |
| CS18 | Unclear speech | yes | order_placed | {'P001': 10} |
| CS19 | No order but demand signal | yes | insight |  |
| SP01 | Refuses order, agrees to callback | yes | callback |  |
| SP02 | Repeat last order | yes | order_placed | {'P010': 7, 'P009': 13, 'P001': 6, 'P006': 9} |
| SP03 | Accepts suggestion | yes | order_placed | {'P010': 4, 'P009': 7} |
| SP04 | Saffola Gold in litres | yes | order_placed | {'P006': 10} |
