# Phase metrics summary

Generated from reports/metrics_*.json. Latency in ms. Simulated results are directional, not proof of impact.


## P0_data


| Operation | n | p50 | p95 | max |
| --- | --- | --- | --- | --- |
| load_workbook_and_join | 5 | 80.083 | 212.654 | 244.722 |
| validate | 1 | 0.407 | 0.407 | 0.407 |

| Metric | Value |
| --- | --- |
| row_counts | {"retailers": 100, "skus": 20, "purchase_history_rows": 1000, "inventory_rows": 200, "preference_rows": 100, "scenarios": 19, "distributors": 10} |
| stock_status | {"Available": 141, "Low stock": 43, "Out of stock": 16} |
| issues_found | 13 |
| issue_types | ["do_not_call", "moq_all_one", "multiple_pack_sizes", "no_box_conversion", "readme_count_mismatch", "stock_snapshot"] |
| dnc_retailers | ["R001", "R025", "R082"] |

## P1_planning


| Operation | n | p50 | p95 | max |
| --- | --- | --- | --- | --- |
| plan_all_retailers_batch | 5 | 1.707 | 1.838 | 1.846 |
| brief_per_retailer | 97 | 0.02 | 0.028 | 0.048 |

| Metric | Value |
| --- | --- |
| retailers_total | 100 |
| retailers_eligible | 97 |
| retailers_excluded | {"R001": ["do_not_call"], "R025": ["do_not_call"], "R082": ["do_not_call"]} |
| calls_per_window | {"10:00-12:00": 12, "12:00-14:00": 28, "15:00-17:00": 18, "17:00-19:00": 39} |
| peak_window_share | 0.402 |
| basket_vs_typical_order_median | 0.65 |
| basket_vs_typical_order_p10_p90 | [0.21, 1.18] |
| naive_sum_of_last_orders_vs_typical_median | 2.54 |
| lines_per_brief_mean | 3.36 |
| briefs_with_zero_lines | 0 |
| total_planned_order_value_inr | 344868 |
| planned_value_by_distributor_inr | {"D001": 22032, "D002": 34876, "D003": 39104, "D004": 43312, "D005": 32464, "D006": 31248, "D007": 40928, "D008": 34392, "D009": 31024, "D010": 35488} |
| briefs_with_cross_sell | 60 |
| cross_sell_by_mechanic | {"cross_category": 30, "replenishment": 19, "trade_up": 11} |
| constrained_distributor_sku_pairs_in_plan | 17 |
| fill_rate_top25pct_priority_allocation | 0.983 |
| fill_rate_top25pct_first_come | 0.952 |
| fill_rate_all_priority_allocation | 0.939 |
| brief_size_chars_median | 1721 |
| brief_size_tokens_est_median | 430 |

- Token estimate = chars/4; replaced by real token counts once the LLM is connected (P3).

- No call history in data: cool-off and unanswered-call penalty are configured but inactive.

## P2_order_engine


| Operation | n | p50 | p95 | max |
| --- | --- | --- | --- | --- |
| resolve_mention | 2000 | 0.121 | 0.148 | 2.898 |
| convert_units | 2000 | 0.001 | 0.002 | 0.021 |
| set_line_policy_and_reserve | 9015 | 0.001 | 0.006 | 0.051 |
| readback | 3000 | 0.003 | 0.006 | 0.056 |
| commit | 3000 | 0.0 | 0.053 | 2.226 |

| Metric | Value |
| --- | --- |
| stress_run | {"carts": 3000, "orders": 511, "price_violations": 0, "stale_readback_blocked": 253, "no_yes_blocked": 475, "duplicates_blocked": 511} |
| policy_actions_seen | {"needs_confirmation": 178, "accept": 1231, "cap": 5458, "out_of_stock": 2148} |
| oversold_distributor_sku_pairs | 0 |
| over_stock_orders | 0 |
| wrong_price_lines | 0 |
| engine_scenario_checks | {"CS03_out_of_stock_alternative": true, "CS04_CS17_latest_qty_only": true, "CS07_box_clarified": true, "CS08_no_discount_path": true, "CS11_vague_qty_clarified": true, "CS12_small_bottle_clarified": true, "CS13_capped_at_stock": true, "CS14_relevant_cross_sell": true} |
| engine_scenario_pass | 8/8 |
| retailers_with_valid_in_stock_cross_sell | 61/97 |

- Engine operations run in-process in well under a millisecond, so the voice latency budget (p50 < 1.5 s) is left for STT, LLM and TTS.

## P3_conversation


| Operation | n | p50 | p95 | max |
| --- | --- | --- | --- | --- |
| reply_wording | 363 | 0.003 | 0.007 | 0.014 |
| turn_understanding | 291 | 0.158 | 0.341 | 4.545 |
| engine_and_dialogue | 291 | 0.028 | 0.269 | 2.453 |
| turn_total_text_mode | 291 | 0.206 | 0.568 | 4.605 |

| Cost item | Usage | Price (INR) | Cost (INR) |
| --- | --- | --- | --- |
| llm_per_1k_input_tokens | 0 | None | None |

Total cost: unknown (prices not set)

| Metric | Value |
| --- | --- |
| scenarios_pass_official | 19/19 |
| scenarios_pass_with_surprise | 23/23 |
| runs_per_scenario | 3 |
| pass_by_scenario | {"CS01": "3/3", "CS02": "3/3", "CS03": "3/3", "CS04": "3/3", "CS05": "3/3", "CS06": "3/3", "CS07": "3/3", "CS08": "3/3", "CS09": "3/3", "CS10": "3/3", "CS11": "3/3", "CS12": "3/3", "CS13": "3/3", "CS14": "3/3", "CS15": "3/3", "CS16": "3/3", "CS17": "3/3", "CS18": "3/3", "CS19": "3/3", "SP01": "3/3", "SP02": "3/3", "SP03": "3/3", "SP04": "3/3"} |
| turns_per_call_mean | 4.22 |
| turns_per_order_call_mean | 5.5 |
| clarification_rate_per_turn | 0.041 |
| est_call_length_sec_median_order_calls | 82.0 |
| est_call_length_sec_max | 96 |
| outcomes | {"callback": 2, "dnc": 1, "escalated": 1, "insight": 1, "no_order": 3, "order_placed": 14, "wrong_person": 1} |
| llm_tokens_per_call | 0 (rule-based stand-in; real counts once the LLM key is added) |

- Call length estimated at 2.5 agent words/s plus 3.0s per retailer turn; replaced by measured audio duration in P5.

- Latency is text mode without an LLM: it is the engine's share of the 1.5 s budget.

## P4a_bakeoff_groq


| Operation | n | p50 | p95 | max |
| --- | --- | --- | --- | --- |
| reply_wording | 52 | 0.02 | 0.062 | 1.584 |
| nlu_groq | 29 | 605.817 | 1220.823 | 16449.162 |
| turn_understanding | 29 | 693.58 | 7089.699 | 16450.442 |
| engine_and_dialogue | 29 | 0.242 | 2.65 | 3.205 |
| turn_total_text_mode | 29 | 693.998 | 7090.68 | 16450.683 |

| Metric | Value |
| --- | --- |
| tokens_nlu_groq | {"in": 23862, "out": 2204} |
| pass_official | 6/19 |
| pass_all | 6/23 |
| failed | ["CS04", "CS07", "CS08", "CS09", "CS10", "CS11", "CS12", "CS13", "CS14", "CS15", "CS16", "CS17", "CS18", "SP01", "SP02", "SP03", "SP04"] |

## P4a_bakeoff_sarvam


| Operation | n | p50 | p95 | max |
| --- | --- | --- | --- | --- |
| reply_wording | 121 | 0.019 | 0.062 | 6.0 |
| nlu_sarvam | 97 | 436.644 | 906.675 | 3968.07 |
| turn_understanding | 97 | 439.209 | 937.506 | 3980.797 |
| engine_and_dialogue | 97 | 0.274 | 4.971 | 86.988 |
| turn_total_text_mode | 97 | 439.851 | 962.095 | 3981.391 |

| Cost item | Usage | Price (INR) | Cost (INR) |
| --- | --- | --- | --- |
| llm_per_1k_input_tokens | 77238 | 0.01 | 0.7724 |
| llm_per_1k_output_tokens | 5696 | 0.025 | 0.1424 |

Total cost: 0.9148

| Metric | Value |
| --- | --- |
| tokens_nlu_sarvam | {"in": 77238, "out": 5696} |
| guard_overrides | 3 |
| pass_official | 18/19 |
| pass_all | 22/23 |
| failed | ["CS12"] |

## P4b_simulated_calls_groq


| Operation | n | p50 | p95 | max |
| --- | --- | --- | --- | --- |
| reply_wording | 4 | 14572.226 | 14599.201 | 14603.835 |

| Metric | Value |
| --- | --- |
| calls | 4 |
| rule_check_pass | 3/4 |
| rule_check_failures | {"SIM001": ["no callback record"]} |
| conversion_all_calls | 0.0 |
| conversion_willing_personas | 0.0 |
| cross_sell_offered | 0 |
| cross_sell_accepted | 0 |
| escalation_rate | 0.0 |
| outcomes | {"None": 4} |
| turns_per_call_mean | 0.25 |
| wall_sec_per_call_median | 29.2 |
| llm_cost_per_call_inr | 0.0 |

- Simulated retailers (LLM-played, Hindi) — directional, not proof of impact.

- Per-turn agent latency = nlu + nlg LLM calls + engine; voice adds STT/TTS in P5.

## P4b_simulated_calls_sarvam


| Operation | n | p50 | p95 | max |
| --- | --- | --- | --- | --- |
| reply_wording | 119 | 0.017 | 0.057 | 0.116 |
| nlu_sarvam | 89 | 463.942 | 664.775 | 1878.767 |
| turn_understanding | 89 | 466.364 | 666.373 | 1880.184 |
| engine_and_dialogue | 89 | 0.332 | 2.824 | 3.477 |
| turn_total_text_mode | 89 | 466.492 | 666.806 | 1880.298 |

| Cost item | Usage | Price (INR) | Cost (INR) |
| --- | --- | --- | --- |
| llm_per_1k_input_tokens | 71987 | 0.01 | 0.7199 |
| llm_per_1k_output_tokens | 5533 | 0.025 | 0.1383 |

Total cost: 0.8582

| Metric | Value |
| --- | --- |
| tokens_nlu_sarvam | {"in": 71987, "out": 5533} |
| guard_overrides | 7 |
| calls | 20 |
| calls_excluded_simulator_blank | 0 |
| rule_check_pass | 17/20 |
| rule_check_failures | {"SIM008": ["complaint not recorded"], "SIM013": ["order created against retailer's wish"], "SIM019": ["order created against retailer's wish", "insight not recorded"]} |
| conversion_all_calls | 0.6 |
| conversion_willing_personas | 0.714 |
| avg_order_value_inr | 3486 |
| order_value_vs_typical_median | 0.38 |
| lines_per_order | 3.5 |
| cross_sell_offered | 7 |
| cross_sell_accepted | 2 |
| escalation_rate | 0.3 |
| outcomes | {"escalated": 2, "order_placed": 12, "callback": 4, "no_order": 1, "insight": 1} |
| turns_per_call_mean | 4.45 |
| wall_sec_per_call_median | 3.3 |
| llm_cost_per_call_inr | 0.043 |
| llm_cost_per_order_inr | 0.072 |

- Simulated retailers (LLM-played, Hindi) — directional, not proof of impact.

- Per-turn agent latency = nlu + nlg LLM calls + engine; voice adds STT/TTS in P5.

## P5_voice


| Operation | n | p50 | p95 | max |
| --- | --- | --- | --- | --- |
| reply_wording | 42 | 0.02 | 0.057 | 0.064 |
| tts_sarvam | 96 | 715.626 | 2913.9 | 3187.122 |
| stt_sarvam | 33 | 387.172 | 570.266 | 1079.615 |
| nlu_sarvam | 33 | 381.19 | 510.603 | 581.918 |
| turn_understanding | 33 | 382.41 | 512.189 | 583.384 |
| engine_and_dialogue | 33 | 0.363 | 3.241 | 3.259 |
| turn_total_text_mode | 33 | 382.678 | 512.748 | 583.908 |
| turn_understand_and_engine | 33 | 382.705 | 512.782 | 583.94 |
| tts_first_audio | 33 | 856.569 | 1222.396 | 1954.981 |
| turn_end_to_end | 33 | 1683.384 | 2194.562 | 2756.092 |

| Cost item | Usage | Price (INR) | Cost (INR) |
| --- | --- | --- | --- |
| tts_per_1k_chars | 6193 | 2.0 | 12.386 |
| stt_per_minute | 1.0821645833333335 | 0.49 | 0.5303 |
| llm_per_1k_input_tokens | 26370 | 0.01 | 0.2637 |
| llm_per_1k_output_tokens | 2072 | 0.025 | 0.0518 |

Total cost: 13.2318

| Metric | Value |
| --- | --- |
| tokens_nlu_sarvam | {"in": 26370, "out": 2072} |
| calls | 9 |
| outcomes | ["order_placed", "order_placed", "callback", "order_placed", "order_placed", "callback", "order_placed", "order_placed", "callback"] |
| turns | 33 |
| stt_word_error_rate_mean | 0.098 |
| stt_low_confidence_turns | 0 |
| e2e_meets_target | {"p50<1500": false, "p95<2500": true} |
| voice_and_llm_cost_per_call_inr | 1.47 |

- Round trip: retailer audio is Sarvam TTS (clean); real 8 kHz shop audio will be harder.

- End-to-end = STT + understanding/engine + TTS of the first sentence (sentences are synthesized in parallel; the rest finish while the first plays). 8 kHz telephony audio.

## P5_voice_Tamil


| Operation | n | p50 | p95 | max |
| --- | --- | --- | --- | --- |
| reply_wording | 6 | 0.069 | 0.102 | 0.104 |
| tts_sarvam | 14 | 707.949 | 1063.577 | 1126.706 |
| stt_sarvam | 5 | 284.492 | 334.149 | 343.792 |
| nlu_sarvam | 5 | 351.706 | 370.882 | 374.487 |
| turn_understanding | 5 | 358.604 | 374.732 | 376.368 |
| engine_and_dialogue | 5 | 0.293 | 2.399 | 2.877 |
| turn_total_text_mode | 5 | 359.154 | 377.117 | 379.312 |
| turn_understand_and_engine | 5 | 359.186 | 377.146 | 379.342 |
| tts_first_audio | 5 | 890.699 | 923.747 | 926.194 |
| turn_end_to_end | 5 | 1451.116 | 1592.009 | 1617.438 |

| Cost item | Usage | Price (INR) | Cost (INR) |
| --- | --- | --- | --- |
| tts_per_1k_chars | 681 | 2.0 | 1.362 |
| stt_per_minute | 0.12464791666666668 | 0.49 | 0.0611 |
| llm_per_1k_input_tokens | 4487 | 0.01 | 0.0449 |
| llm_per_1k_output_tokens | 314 | 0.025 | 0.0079 |

Total cost: 1.4758

| Metric | Value |
| --- | --- |
| tokens_nlu_sarvam | {"in": 4487, "out": 314} |
| calls | 1 |
| outcomes | ["order_placed"] |
| turns | 5 |
| stt_word_error_rate_mean | 0.266 |
| stt_low_confidence_turns | 0 |
| e2e_meets_target | {"p50<1500": true, "p95<2500": true} |
| voice_and_llm_cost_per_call_inr | 1.476 |

- Round trip: retailer audio is Sarvam TTS (clean); real 8 kHz shop audio will be harder.

- End-to-end = STT + understanding/engine + TTS of the first sentence (sentences are synthesized in parallel; the rest finish while the first plays). 8 kHz telephony audio.

## P5_voice_Telugu


| Operation | n | p50 | p95 | max |
| --- | --- | --- | --- | --- |
| reply_wording | 6 | 0.077 | 0.097 | 0.099 |
| tts_sarvam | 14 | 523.855 | 1694.833 | 2296.611 |
| stt_sarvam | 5 | 290.591 | 338.699 | 348.699 |
| nlu_sarvam | 5 | 353.023 | 431.64 | 445.569 |
| turn_understanding | 5 | 363.705 | 433.255 | 447.132 |
| engine_and_dialogue | 5 | 0.227 | 2.186 | 2.59 |
| turn_total_text_mode | 5 | 363.904 | 434.308 | 447.784 |
| turn_understand_and_engine | 5 | 363.938 | 434.339 | 447.815 |
| tts_first_audio | 5 | 769.617 | 1260.654 | 1371.523 |
| turn_end_to_end | 5 | 1471.1 | 1890.042 | 1971.507 |

| Cost item | Usage | Price (INR) | Cost (INR) |
| --- | --- | --- | --- |
| tts_per_1k_chars | 686 | 2.0 | 1.372 |
| stt_per_minute | 0.11642708333333335 | 0.49 | 0.057 |
| llm_per_1k_input_tokens | 4484 | 0.01 | 0.0448 |
| llm_per_1k_output_tokens | 306 | 0.025 | 0.0077 |

Total cost: 1.4815

| Metric | Value |
| --- | --- |
| tokens_nlu_sarvam | {"in": 4484, "out": 306} |
| calls | 1 |
| outcomes | ["order_placed"] |
| turns | 5 |
| stt_word_error_rate_mean | 0.266 |
| stt_low_confidence_turns | 0 |
| e2e_meets_target | {"p50<1500": true, "p95<2500": true} |
| voice_and_llm_cost_per_call_inr | 1.482 |

- Round trip: retailer audio is Sarvam TTS (clean); real 8 kHz shop audio will be harder.

- End-to-end = STT + understanding/engine + TTS of the first sentence (sentences are synthesized in parallel; the rest finish while the first plays). 8 kHz telephony audio.

## P5b_languages


| Operation | n | p50 | p95 | max |
| --- | --- | --- | --- | --- |
| reply_wording | 21 | 0.069 | 0.104 | 0.131 |
| nlu_sarvam | 18 | 306.859 | 400.631 | 422.688 |
| turn_understanding | 18 | 310.176 | 402.901 | 424.593 |
| engine_and_dialogue | 18 | 0.27 | 3.034 | 3.413 |
| turn_total_text_mode | 18 | 310.425 | 403.548 | 425.301 |

| Cost item | Usage | Price (INR) | Cost (INR) |
| --- | --- | --- | --- |
| llm_per_1k_input_tokens | 16116 | 0.01 | 0.1612 |
| llm_per_1k_output_tokens | 1158 | 0.025 | 0.029 |

Total cost: 0.1901

| Metric | Value |
| --- | --- |
| tokens_nlu_sarvam | {"in": 16116, "out": 1158} |
| text_results | {"Tamil": {"outcome": "order_placed", "lines": {"P001": 6}, "pass": true, "lang_final": "Tamil"}, "Telugu": {"outcome": "order_placed", "lines": {"P001": 6}, "pass": true, "lang_final": "Telugu"}, "Gujarati": {"outcome": "order_placed", "lines": {"P001": 6}, "pass": true, "lang_final": "Gujarati"}} |
