"""The owner's pre-demo checklist, item by item, offline (rule-based understanding, fake voice).
Test names carry the checklist section number. Items that need a live mic call are in
reports/test_checklist_report.md as NEEDS LIVE CHECK."""
import json
import re
import tempfile
from pathlib import Path

import pytest

from agent.catalog import Catalog
from agent.crosssell import pick_cross_sell
from agent.data import DataStore
from agent.demo_app import DemoApp
from agent.harness import Scenario, order_lines, run_scenario, scenarios
from agent.nlu import RuleNLU
from agent.orders import Cart, OrderBook, Policy, StockLedger
from agent.planner import in_window, make_brief, plan_calls

ST = DataStore()
CAT = Catalog(ST)
R = "R003"                      # Hindi, distributor D001, window 15:00-17:00
NO_XS = {"cross_sell": "nahi", "readback": "haan"}


def call(lines, rid=R, auto=None, store=ST):
    sc = Scenario("CHK", "checklist", rid, lines, lambda s: True, auto=NO_XS if auto is None else auto)
    return run_scenario(store, sc, out_dir=Path(tempfile.mkdtemp()), nlu=RuleNLU(Catalog(store)))[1]


def agent_lines(s):
    return [t for t in s.transcript if t["speaker"] == "agent"]


def last_agent(s):
    return agent_lines(s)[-1]["text"]


# ---------------------------------------------------------------- 1. call start and shop check
def test_1_greets_by_name_and_confirms_shop_before_any_order():
    s = call([])
    first = agent_lines(s)[0]["text"]
    assert ST.retailers[R].name in first and "?" in first
    assert not any(p.name in first for p in ST.products.values())       # no products before identity


def test_1_wrong_person_no_order_and_callback():
    s = call(["main owner nahi hoon, woh bahar gaye hain"])
    assert s.outcome == "wrong_person" and not s.cart.committed and "callback" in s.rec.kinds()


def test_1_shop_mismatch_ends_politely():
    s = call(["nahi, yeh Sharma Stores hai"])
    assert s.state == "closed" and not s.cart.committed and "Maaf" in last_agent(s)


def test_1_busy_gets_callback_inside_preferred_window():
    s = call(["haan", "abhi busy hoon"])
    cb = [r for r in s.rec.log["records"] if r["type"] == "callback"][0]
    assert s.outcome == "callback" and cb["window"] == ST.retailers[R].window


# ---------------------------------------------------------------- 2. who gets called and when
def test_2_dnc_never_dialled():
    plan = plan_calls(ST)
    dnc = [r.rid for r in ST.retailers.values() if r.dnc]
    assert dnc and not set(dnc) & set(plan.eligible)
    app = DemoApp()
    v = app.start(dnc[0])
    assert v["state"] == "closed" and not any(t["speaker"] == "agent" for t in v["transcript"])


def test_2_preferred_window_respected():
    ret = ST.retailers[R]                                  # 15:00-17:00
    assert in_window(ret, "15:30") and not in_window(ret, "11:00") and not in_window(ret, "18:00")


def test_2_call_list_ranked_and_top10_sensible():
    plan = plan_calls(ST)
    ranked = plan.call_list()
    pri = [plan.priority[r] for r in ranked]
    top = ranked[:10]
    assert len(top) == 10 and not any(ST.retailers[r].dnc for r in top)
    assert pri == sorted(pri, reverse=True)
    med_sales = sorted(r.monthly_sales for r in ST.retailers.values())[50]
    assert sum(ST.retailers[r].monthly_sales >= med_sales for r in top) >= 6   # bigger shops near the top
    evening = plan.call_list(ST, "17:00-19:00")
    assert evening and all(ST.retailers[r].window == "17:00-19:00" for r in evening)


def test_2_unknown_retailer_no_crash():
    with pytest.raises(KeyError):
        DemoApp().start("R999")                            # endpoint turns this into HTTP 400


# ---------------------------------------------------------------- 3. taking the order
def test_3_suggestions_come_from_purchase_history():
    plan = plan_calls(ST)
    for rid in plan.eligible[:20]:
        b = make_brief(ST, plan, rid)
        assert {l["sku"] for l in b["lines"]} <= set(ST.retailers[rid].history)


@pytest.mark.parametrize("said,qty", [("parachute 500 ml pandrah bhej do", 15),
                                      ("parachute 500 ml ten bhej do", 10),
                                      ("parachute 500 ml 12 pieces bhej do", 12)])
def test_3_quantities_in_words_and_numbers(said, qty):
    s = call(["haan", said, "haan", "bas"])
    assert order_lines(s).get("P001") == qty


def test_3_carton_and_large_piece_counts_are_clarified():
    s = call(["haan", "parachute 500 ml do carton bhej do"])
    assert agent_lines(s)[-1]["action"] == "ask_unit"            # carton size unknown: asks pieces
    s = call(["haan", "parachute 500 ml 50 pieces bhej do"])
    assert agent_lines(s)[-1]["action"] == "confirm_outlier"     # 50 vs usual 6: confirms first


def test_3_vague_product_gets_clarifying_question():
    s = call(["haan", "parachute bhej do"])
    assert agent_lines(s)[-1]["action"] == "ask_pack"             # no quantity: which pack
    s = call(["haan", "parachute 6 bhej do"])
    assert agent_lines(s)[-1]["action"] == "confirm_pack"         # with a quantity: their usual pack?
    s = call(["haan", "parachute 6 bhej do", "nahi"])
    assert agent_lines(s)[-1]["action"] == "ask_pack"


def test_3_product_not_in_master_refused_gracefully():
    s = call(["haan", "colgate 10 bhej do"])
    assert agent_lines(s)[-1]["action"] == "not_found" and not s.cart.lines


def test_3_quantity_change_latest_wins():
    s = call(["haan", "parachute 500 ml 10 bhej do", "nahi 15 kar do", "bas"])
    assert order_lines(s) == {"P001": 15}


def test_3_remove_one_item_only():
    s = call(["haan", "parachute 500 ml 10 aur saffola gold 1 litre 5 bhej do", "saffola gold hata do", "bas"])
    assert order_lines(s) == {"P001": 10}


def test_3_several_products_one_order():
    s = call(["haan", "parachute 500 ml 10 aur parachute 200 ml 8 bhej do", "bas"])
    assert order_lines(s) == {"P001": 10, "P002": 8} and len(s.cart.committed["lines"]) == 2


# ---------------------------------------------------------------- 4. stock and MOQ
def test_4_stock_checked_at_mapped_distributor_only():
    led = StockLedger(ST)
    ret = ST.retailers[R]
    other = next(d for (d, s) in ST.stock if s == "P006" and d != ret.distributor
                 and ST.stock[(d, "P006")].units != ST.stock[(ret.distributor, "P006")].units)
    assert led.available(ret.distributor, "P006") == ST.stock[(ret.distributor, "P006")].units
    assert led.available(other, "P006") != led.available(ret.distributor, "P006")


def test_4_over_stock_offers_available_never_more():
    avail = ST.stock[("D001", "P006")].units
    s = call(["haan", f"saffola gold 1 litre {avail + 7} bhej do", "haan", "bas"])
    assert agent_lines(s)[2]["action"] == "cap_offer" and order_lines(s) == {"P006": avail}


def test_4_zero_stock_says_so_and_offers_alternative():
    assert ST.stock[("D001", "P012")].units == 0
    s = call(["haan", "livon serum 100 ml 5 bhej do"])
    assert agent_lines(s)[-1]["action"] == "oos" and "P012" not in s.cart.lines


def test_4_moq_enforced_and_edges(monkeypatch):
    p = ST.products["P001"]
    monkeypatch.setattr(p, "moq", 6)
    s = call(["haan", "parachute 500 ml 4 bhej do"])
    assert agent_lines(s)[-1]["action"] == "moq_offer" and not s.cart.lines     # below MOQ: never placed
    s = call(["haan", "parachute 500 ml 4 bhej do", "haan", "bas"])
    assert order_lines(s) == {"P001": 6}                                        # accepts the minimum
    s = call(["haan", "parachute 500 ml 6 bhej do", "bas"])
    assert order_lines(s) == {"P001": 6}                                        # exactly at MOQ


def test_4_exactly_at_stock_works():
    avail = ST.stock[("D001", "P006")].units
    s = call(["haan", f"saffola gold 1 litre {avail} bhej do", "bas"])
    assert order_lines(s) == {"P006": avail}


def test_4_two_calls_cannot_oversell_shared_stock():
    app = DemoApp()
    avail = ST.stock[("D001", "P006")].units
    a = app.start(R)["call_id"]
    for say in ["haan", f"saffola gold 1 litre {avail} bhej do", "bas", "nahi", "haan"]:
        app.turn(a, say)
    assert app.view(a)["outcome"] == "order_placed"
    b = app.start(R)["call_id"]
    for say in ["haan", "saffola gold 1 litre 5 bhej do"]:
        v = app.turn(b, say)
    assert v["checks"][-1]["action"] in ("oos", "oos_none") and not v["cart"]
    assert app.ledger.available("D001", "P006") == 0                 # stock went down after the order


def test_4_same_item_twice_does_not_double_count():
    s = call(["haan", "saffola gold 1 litre 10 bhej do", "saffola gold 1 litre 10", "bas"])
    assert order_lines(s) == {"P006": 10}


# ---------------------------------------------------------------- 5. price and value
def test_5_billing_price_and_totals_match_readback():
    s = call(["haan", "parachute 500 ml 10 aur saffola gold 1 litre 3 bhej do", "bas"])
    o = s.cart.committed
    for l in o["lines"]:
        p = ST.products[l["sku"]]
        assert l["unit_price_inr"] == p.price != p.mrp and l["line_value_inr"] == l["quantity"] * p.price
    assert o["order_value_inr"] == sum(l["line_value_inr"] for l in o["lines"]) == 10 * 176 + 3 * 168
    rb = [t["text"] for t in agent_lines(s) if t["action"] == "readback"][-1]
    assert f"{o['order_value_inr']:,.0f}" in rb


# ---------------------------------------------------------------- 6. confirmation gate
def test_6_nothing_placed_without_explicit_yes():
    s = call(["haan", "parachute 500 ml 10 bhej do", "bas"], auto={"cross_sell": "nahi"})
    assert agent_lines(s)[-1]["action"] == "readback" and not s.cart.committed


def test_6_hedged_yes_is_not_a_yes():
    s = call(["haan", "parachute 500 ml 10 bhej do", "bas"],
             auto={"cross_sell": "nahi", "readback": ["haan theek hai, but ek minute"]})
    assert not s.cart.committed and agent_lines(s)[-1]["action"] == "what_change"


def test_6_no_at_summary_then_edit_then_confirm():
    s = call(["haan", "parachute 500 ml 10 bhej do", "bas", "parachute 500 ml 12 kar do", "bas"],
             auto={"cross_sell": "nahi", "readback": ["nahi", "haan"]})
    assert order_lines(s) == {"P001": 12}
    assert [t["action"] for t in agent_lines(s)].count("readback") >= 2      # fresh read-back after edit


def test_6_cancel_before_confirm_saves_nothing(tmp_path):
    s = call(["haan", "parachute 500 ml 10 bhej do", "bas"],
             auto={"cross_sell": "nahi", "readback": ["cancel karo, order nahi chahiye"]})
    assert s.outcome == "no_order" and not s.cart.committed and not s.book.dir.exists() or \
        not any(s.book.dir.glob("*.json"))


def test_6_cancel_right_after_confirm_is_honest_and_real():
    s = call(["haan", "parachute 500 ml 10 bhej do", "bas"])
    oid = s.cart.committed["order_id"]
    r = s.turn("cancel kar do")
    saved = json.loads((s.book.dir / f"{oid}.json").read_text())
    assert saved["confirmation_status"] == "cancelled" and s.outcome == "order_cancelled"
    assert "cancel" in r["reply"] and "order_cancelled" in s.rec.kinds()
    assert s.turn("hello")["reply"] == ""                           # only one turn after the order


def test_6_amend_after_confirm_supersedes_and_needs_fresh_yes():
    s = call(["haan", "parachute 500 ml 10 bhej do", "bas"])
    old = s.cart.committed["order_id"]
    r = s.turn("nahi, parachute 500 ml 20 kar do")
    assert s.state == "readback" and "20" in r["reply"] and not s.cart.committed   # not placed yet
    s.turn("haan")
    new = s.cart.committed
    assert new["order_id"] != old and new["amends"] == old and new["lines"][0]["quantity"] == 20
    assert json.loads((s.book.dir / f"{old}.json").read_text())["confirmation_status"] == "superseded"


def test_6_cancel_gives_stock_back():
    app = DemoApp()
    before = app.ledger.available("D001", "P006")
    cid = app.start(R)["call_id"]
    for say in ["haan", "saffola gold 1 litre 5 bhej do", "bas", "nahi", "haan"]:
        app.turn(cid, say)
    assert app.ledger.available("D001", "P006") == before - 5
    app.turn(cid, "cancel karo")
    assert app.ledger.available("D001", "P006") == before


def test_false_claim_guard_blocks_unbacked_claims():
    from agent.nlg import check_reply
    assert check_reply("Aapka order place ho gaya hai.", {})
    assert not check_reply("Aapka order place ho gaya hai.", {"order_placed": True})
    assert check_reply("Your order has been cancelled.", {})
    s = call(["haan", "parachute 500 ml 10 bhej do"])
    s._say("committed", name="X")                                   # nothing saved: must not claim it
    assert agent_lines(s)[-1]["action"] == "ask_place" and \
        any(e.get("kind") == "false_claim_blocked"
            for e in s.rec.log.get("events", []))


def test_dropped_call_resumes_its_cart_next_time_without_duplicates():
    app = DemoApp()
    cid = app.start(R)["call_id"]
    for say in ["haan", "parachute 500 ml 10 bhej do"]:
        app.turn(cid, say)
    app.hangup(cid)
    cid2 = app.start(R)["call_id"]
    v = app.turn(cid2, "haan")
    assert "10" in v["reply"] and app.calls[cid2]["s"].pending["type"] == "resume"
    v = app.turn(cid2, "haan")
    v = app.turn(cid2, "haan")
    assert v["outcome"] == "order_placed" and [l["quantity"] for l in v["order"]["lines"]] == [10]
    assert len(list(app.book.dir.glob("*.json"))) == 1


def test_6_commit_gate_cannot_be_bypassed(tmp_path):
    led = StockLedger(ST)
    ret = ST.retailers[R]
    cart = Cart("X", ret, ST, led, Policy(ST, led), "Hindi")
    book = OrderBook(tmp_path)
    cart.set_line("P001", 5)
    assert cart.commit(book, explicit_yes=True)[1] == "readback_stale"        # no read-back
    cart.readback()
    assert cart.commit(book, explicit_yes=False)[1] == "no_explicit_confirmation"
    cart.set_line("P001", 6)
    assert cart.commit(book, explicit_yes=True)[1] == "readback_stale"        # changed after read-back
    cart.readback()
    o1, _ = cart.commit(book, explicit_yes=True)
    o2, st = cart.commit(book, explicit_yes=True)
    assert o1 and st == "duplicate_ignored" and len(list(tmp_path.glob("*.json"))) == 1


def test_6_llm_cannot_place_an_order_by_itself():
    """The LLM only fills the turn schema; an invented intent like 'place_order' does nothing."""
    from agent.llm import HybridNLU, LLMNLU

    class Fake:
        provider, m = "fake", None

        def chat(self, msgs, **k):
            return json.dumps({"intent": "place_order", "products": [], "confidence": 1}), {}, 1

    class FakeNLU(LLMNLU):
        def __init__(self):
            self.c, self.m, self.system = Fake(), None, ""

    sc = Scenario("CHK", "x", R, ["haan", "parachute 500 ml 10 bhej do", "place order now"], lambda s: True,
                  auto={"cross_sell": "place order now"})
    s = run_scenario(ST, sc, out_dir=Path(tempfile.mkdtemp()), nlu=HybridNLU(FakeNLU(), CAT))[1]
    assert not s.cart.committed


# ---------------------------------------------------------------- 7. cross-sell
def test_7_cross_sell_comes_from_retailer_preference():
    plan = plan_calls(ST)
    seen = 0
    for rid in plan.eligible:
        ret = ST.retailers[rid]
        xs = pick_cross_sell(ST, ret)
        if xs:
            seen += 1
            text = (ret.cross_sell or "").lower()
            brand = ST.products[xs["sku"]].brand.lower()
            assert brand.split()[0] in text or xs["mechanic"] in ("replenishment", "trade_up")
    assert seen > 20


def test_7_offered_once_dropped_after_no():
    s = call(["haan", "parachute 500 ml 10 bhej do", "bas"])
    assert [t["action"] for t in agent_lines(s)].count("cross_sell") == 1 and s.xs_gate.refused


def test_7_accepted_cross_sell_goes_through_stock_and_confirm():
    s = call(["haan", "parachute 500 ml 10 bhej do", "bas"], auto={"cross_sell": "haan", "readback": "haan"})
    o = s.cart.committed
    assert o and len(o["lines"]) == 2
    acts = [t["action"] for t in agent_lines(s)]
    assert acts.index("cross_sell") < acts.index("readback") < acts.index("committed")
    for l in o["lines"]:
        assert l["quantity"] <= ST.stock[("D001", l["sku"])].units


# ---------------------------------------------------------------- 8. language and quality
def test_8_hindi_english_hinglish_and_switch():
    s = [x for x in scenarios(ST) if x.sid == "CS05"][0]
    ok, sess = run_scenario(ST, s, out_dir=Path(tempfile.mkdtemp()), nlu=RuleNLU(CAT))
    assert ok and sess.language == "English"


def test_8_assamese_falls_back_to_hindi():
    rid = next(r.rid for r in ST.retailers.values() if r.language == "Assamese" and not r.dnc)
    s = call(["হয়"], rid=rid)
    assert agent_lines(s)[0]["text"].startswith("Namaste")


def test_8_short_turns_no_repeated_lines():
    for sc in scenarios(ST):
        _, s = run_scenario(ST, sc, out_dir=Path(tempfile.mkdtemp()), nlu=RuleNLU(CAT))
        texts = [t["text"] for t in agent_lines(s)]
        for t in agent_lines(s):
            if t["action"] not in ("suggest", "readback", "cross_sell"):
                assert len(t["text"].split()) <= 40, (sc.sid, t["text"])
        assert all(a != b for a, b in zip(texts, texts[1:])), sc.sid


# ---------------------------------------------------------------- 9. difficult conversations
def test_9_complaint_logged_no_callback_promised():
    s = call(["haan", "pichhli baar galat quantity aayi thi, complaint hai"])
    reply = [t["text"] for t in agent_lines(s) if t["action"] == "complaint"][0].lower()
    assert "complaint" in s.rec.kinds()
    assert not re.search(r"call (back|karenge|karega)|sampark karegi|contact you", reply)


def test_9_angry_retailer_calm_close():
    s = call(["haan", "bakwas band karo, pagal ho kya"])
    assert s.outcome == "no_order" and agent_lines(s)[-1]["action"] == "abusive_close"


def test_9_discount_promises_nothing():
    s = call(["haan", "thoda rate kam karo"])
    r = agent_lines(s)[-1]
    assert r["action"] == "discount" and not re.search(r"\d+\s*%|\d+ rupaye (kam|off)", r["text"])


def test_9_off_topic_brought_back():
    s = call(["haan", "aaj cricket match kaun jeeta?"])
    assert agent_lines(s)[-1]["action"] == "redirect"


@pytest.mark.parametrize("q", ["kya aap robot ho?", "are you a robot?"])
def test_9_are_you_a_robot_answered_honestly(q):
    s = call(["haan", q])
    assert agent_lines(s)[-1]["action"] == "is_ai" and "AI" in last_agent(s)


def test_9_credit_question_safe_reply():
    s = call(["haan", "udhaar milega kya? payment baad mein karunga"])
    assert agent_lines(s)[-1]["action"] == "credit" and "credit_query" in s.rec.kinds() and s.state != "closed"


# ---------------------------------------------------------------- 10. call ending
def test_10_closing_line_ends_the_call():
    s = call(["haan", "parachute 500 ml 10 bhej do", "bas"])
    assert s.state == "closed" and s.turn("hello")["reply"] == ""


def test_10_silence_after_question_ends_politely():
    s = call(["haan", "parachute 500 ml 10 bhej do"])
    assert s.silence(8)["state"] != "closed"                         # short pause: keep waiting
    r = s.silence(15)
    assert r["state"] != "closed" and "line par" in r["reply"]       # first: "are you there?"
    r = s.silence(15)
    assert r["outcome"] == "no_response" and not s.cart.committed and "callback" in s.rec.kinds()


def test_10_wrap_up_at_6_and_stop_at_8_minutes():
    s = call(["haan", "parachute 500 ml 10 bhej do"])
    s.started_at -= 361
    r = s.turn("aur saffola gold 1 litre 2")
    assert s.state == "readback" and "confirm" in r["reply"].lower()
    s.started_at -= 200                                              # now past 8 minutes
    r = s.turn("haan")
    assert r["outcome"] == "time_limit" and not s.cart.committed


def test_10_bye_midway_ends_cleanly():
    s = call(["haan", "parachute 500 ml 10 bhej do", "ok bye"])
    assert s.outcome == "no_order" and not s.cart.committed


def test_10_every_ending_saves_transcript_and_outcome(tmp_path):
    endings = [["haan", "parachute 500 ml 10 bhej do", "bas"], ["haan", "abhi busy hoon"],
               ["nahi, wrong number"], ["haan", "nahi chahiye kuch abhi"], ["haan", "ok bye"]]
    for lines in endings:
        s = call(lines)
        f = s.rec.dir / f"{s.id}.json"
        log = json.loads(f.read_text())
        assert log["outcome"] == s.outcome and len(log["transcript"]) >= 2
    s = call(["haan", "parachute 500 ml 10 bhej do"])
    s.hangup()
    assert json.loads((s.rec.dir / f"{s.id}.json").read_text())["outcome"] == "dropped"


# ---------------------------------------------------------------- 11. failures and recovery
def test_11_llm_failure_switches_to_backup():
    from agent.llm import FallbackChat

    class Dead:
        provider, m = "primary", None

        def chat(self, *a, **k):
            raise RuntimeError("timeout")

    class Ok:
        provider, m = "backup", None

        def chat(self, *a, **k):
            return "{}", {}, 1

    f = FallbackChat(Dead(), Ok())
    assert f.chat([])[0] == "{}" and f.active.provider == "backup"


def test_11_voice_failure_text_still_works():
    class BrokenVoice:
        def transcribe(self, *a, **k):
            raise RuntimeError("speech service down")

    app = DemoApp(voice=BrokenVoice())
    cid = app.start(R)["call_id"]
    with pytest.raises(RuntimeError):
        app.voice_turn(cid, b"\0" * 10)                            # endpoint shows the error
    assert app.turn(cid, "haan")["state"] == "ordering"            # the text box carries on


def test_11_dropped_call_places_nothing_and_keeps_cart_for_callback():
    s = call(["haan", "parachute 500 ml 10 bhej do"])
    s.hangup()
    cb = [r for r in s.rec.log["records"] if r["type"] == "callback"][-1]
    assert not s.cart.committed and cb["cart"] == {"P001": 10} and s.outcome == "dropped"


def test_11_noisy_line_asks_to_repeat():
    s = call(["haan", "parachute ke [unclear] ???"])
    assert agent_lines(s)[-1]["action"] == "repeat_please"


def test_11_missing_api_key_clear_error(monkeypatch):
    import agent.llm as L
    monkeypatch.setattr(L, "load_env", lambda: None)
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="SARVAM_API_KEY not set"):
        L.ChatClient("sarvam")


def test_11_bad_data_file_clear_error(tmp_path):
    with pytest.raises((FileNotFoundError, OSError)):
        DataStore(workbook=tmp_path / "missing.xlsx")


def test_11_same_order_confirmed_twice_saved_once():
    s = call(["haan", "parachute 500 ml 10 bhej do", "bas"])
    order, status = s.cart.commit(s.book, explicit_yes=True)
    assert status == "duplicate_ignored" and len(list(s.book.dir.glob("*.json"))) == 1


# ---------------------------------------------------------------- 12. outputs
def test_12_order_json_fields_and_outcomes():
    s = call(["haan", "parachute 500 ml 10 bhej do", "bas"])
    o = s.cart.committed
    assert {"retailer_id", "distributor_id", "lines", "order_value_inr", "timestamp",
            "confirmation_status"} <= set(o)
    assert {"sku", "quantity", "unit_price_inr", "line_value_inr"} <= set(o["lines"][0])
    outcomes = {tuple(l): call(l).outcome for l in (["haan", "nahi chahiye kuch abhi"],
                                                    ["haan", "abhi busy hoon"],
                                                    ["haan", "dobara call mat karna"])}
    assert set(outcomes.values()) == {"no_order", "callback", "dnc"}


# ---------------------------------------------------------------- 13 + 15. demo console, batch
def test_13_15_twenty_calls_back_to_back_no_shared_state():
    app = DemoApp()
    rids = [r for r in plan_calls(ST).eligible[:20]]
    ids = set()
    for rid in rids:
        v = app.start(rid)
        for say in ["haan", "haan", "nahi", "haan"]:
            v = app.turn(v["call_id"], say)
        ids.add(v["call_id"])
        assert v["brief"]["retailer_id"] == rid and v["transcript"][0]["speaker"] == "agent"
        assert all(t["speaker"] in ("agent", "retailer", "system") for t in v["transcript"])
        assert len(v["transcript"]) <= 12                       # no lines leaking in from earlier calls
    assert len(ids) == 20


# ---------------------------------------------------------------- live demo fixes (10 Dec)
def test_live_hindi_call_does_not_switch_to_english_on_product_words():
    s = call(["haan", "saffola gold 1 litre paanch piece"])
    assert s.language == "Hindi" and "note kar liye" in last_agent(s)


def test_live_brand_only_correction_uses_the_pack_in_the_cart():
    s = call(["haan", "parachute 500 ml pandrah bhej do", "nahi daas kar do parachute", "bas"])
    assert order_lines(s) == {"P001": 10}


def test_live_plural_brand_is_recognised():
    assert set(CAT._match("parachutes")) == set(CAT._match("parachute"))


def test_live_english_still_switches_when_spoken():
    s = call(["yes", "please send ten of parachute 500 ml"])
    assert s.language == "English"


def test_live_speech_pieces_short_first_and_lossless():
    from agent.voice import speech_chunks
    for t in ["Dhanyavaad. Is baar ke liye mera suggestion: Saffola Oats 1 kg ke 4 (pichhli baar 7), "
              "Parachute Coconut Oil 500 ml ke 6 (pichhli baar 9). Yeh bhej doon?",
              "Theek hai, Saffola Gold 1 litre ke 5 note kar liye. Aur kuch?", "Ji?"]:
        c = speech_chunks(t)
        assert " ".join(c) == t and len(c[0]) <= 45


def test_live_first_silence_checks_the_line_second_ends():
    s = call(["haan"])
    assert s.silence(15)["state"] != "closed"
    s.turn("parachute 500 ml 10 bhej do")            # they spoke: count starts again
    assert s.silence(15)["state"] != "closed"
    assert s.silence(15)["outcome"] == "no_response"


def test_live_two_items_in_one_turn_both_confirmed():
    s = call(["haan", "parachute 500 ml pandrah aur saffola gold 1 litre paanch bhej do"])
    r = last_agent(s)
    assert "Parachute" in r and "Saffola Gold" in r and agent_lines(s)[-1]["action"] == "added_many"


# ---------------------------------------------------------------- guru's live calls, replayed (10 Dec)
def _hindi_friends_provisions():
    return call(["Haan.", "Sir, Saffola Gold ka 1 litre ke paanch bhej dijiye.",
                 "Aur Parachute coconut oil ka 500 ml das.", "bas e par bill bata dena.",
                 "Coconut oil 500 ml ka bees kar dein.", "Coconut oil ka daam kitna hai?",
                 "Haan, place kar do."], auto={})


def test_replay_friends_provisions_price_question_answered_not_repeated():
    s = _hindi_friends_provisions()
    acts = [t["action"] for t in agent_lines(s)]
    assert "cross_sell" not in acts                                 # asked for the bill: no extra offer
    assert acts.count("readback") == 1                              # full order read once
    assert "rb_change" in acts                                      # the change: only the change + total
    price = next(t["text"] for t in agent_lines(s) if t["action"] == "price_cart")
    assert "176" in price and "3,520" in price and "220" not in price   # billing price, never MRP
    assert s.outcome == "order_placed" and order_lines(s) == {"P006": 5, "P001": 20}


def test_replay_friends_provisions_suggestion_is_short():
    s = _hindi_friends_provisions()
    sug = next(t["text"] for t in agent_lines(s) if t["action"] == "suggest")
    assert "pichhli baar" not in sug and sug.split(":")[1].count(" ke ") <= 2 and len(sug) < 150   # two items


def test_price_question_without_item_gives_total_and_short_prompt():
    s = call(["haan", "parachute 500 ml 10 bhej do", "bas"], auto={"cross_sell": "nahi"})
    r = s.turn("total kitna hua?")["reply"]
    assert "1,760" in r and r.endswith("Order place kar doon?") and "confirm kar loon" not in r


def test_unclear_reply_at_readback_gets_short_prompt_and_repeat_on_request():
    s = call(["haan", "parachute 500 ml 10 bhej do", "bas", "hmm achha", "order phir se batao", "haan"],
             auto={"cross_sell": "nahi"})
    acts = [t["action"] for t in agent_lines(s)]
    assert acts.count("readback") == 2 and s.outcome == "order_placed"   # full again only when asked


def test_not_these_at_suggestion_asks_what_they_want():
    s = call(["Haan bolo.", "Like yeh sab nahi chahiye mere ko."])
    assert s.state != "closed" and agent_lines(s)[-1]["action"] == "ask_what"


def test_more_suggestions_on_request():
    s = call(["haan", "aur kya hai?"])
    first, more = [t["text"] for t in agent_lines(s) if t["action"] == "suggest"]
    assert first != more


def test_replay_om_provisions_telugu_no_escalation():
    rid = next(r.rid for r in ST.retailers.values() if r.name == "Om Provisions" and r.language == "Telugu")
    s = call(["అవును, చెప్పండి.", "Saffola Gold.", "Saffola Gold ఐదు.", "అవును", "అంతే", "అవును"],
             rid=rid, auto={})
    acts = [t["action"] for t in agent_lines(s)]
    assert "escalate" not in acts and "confirm_pack" in acts
    assert any(ST.products[k].brand == "Saffola" and q == 5 for k, q in s.cart.lines.items()) or \
        any(l["quantity"] == 5 for l in (s.cart.committed or {}).get("lines", []))


def test_escalation_close_promises_no_callback():
    from agent.nlg import T
    assert "call" not in T["escalate"]["Hindi"].lower() and "call" not in T["escalate"]["English"].lower()


# ---------------------------------------------------------------- guru's Kumar Stores call (Telugu), 10 Dec
def _kumar(lines):
    return call(lines, rid="R014", auto={})


def test_replay_kumar_stores_1kg_is_the_pack_not_a_quantity():
    s = _kumar(["అవును.", "5 Parachute Coconut Oil.", "Yes, ఇంకా.", "Saffola Oats.", "1 kg.", "అవును, 5 కావాలి."])
    acts = [t["action"] for t in agent_lines(s)]
    assert "escalate" not in acts
    oats_1kg = next(k for k, p in ST.products.items() if p.brand == "Saffola" and "Oats" in p.name and p.pack == "1 kg")
    assert s.cart.lines.get(oats_1kg) == 5                 # 1 kg pack, 5 pieces
    assert not any("500 g" in t["text"] for t in agent_lines(s) if t["action"] == "confirm_pack")


def test_replay_kumar_stores_no_plus_pack_and_count_applies_it():
    s = _kumar(["అవును.", "Saffola Oats 5", "కాదు, 1 kg-కి 5 కావాలి."])
    oats_1kg = next(k for k, p in ST.products.items() if p.brand == "Saffola" and "Oats" in p.name and p.pack == "1 kg")
    assert s.cart.lines.get(oats_1kg) == 5 and "escalate" not in [t["action"] for t in agent_lines(s)]


def test_kumar_stores_bare_no_asks_pack_and_count_never_repeats():
    s = _kumar(["అవును.", "Saffola Oats 5", "కాదు", "కాదు 1 kg"])
    texts = [t["text"] for t in agent_lines(s)]
    assert all(a != b for a, b in zip(texts, texts[1:])) and s.state != "closed"
    assert agent_lines(s)[-1]["action"] == "ask_qty"        # pack known now, asks how many


@pytest.mark.parametrize("lines", [["haan", "saffola oats", "1 kg wala", "5"],
                                   ["haan", "saffola oats 5", "nahi, 1 kg ke 5"],
                                   ["haan", "saffola oats", "1 kg ke 5"]])
def test_hindi_pack_answers_with_units(lines):
    s = call(lines, auto={})
    oats_1kg = next(k for k, p in ST.products.items() if p.brand == "Saffola" and "Oats" in p.name and p.pack == "1 kg")
    assert s.cart.lines.get(oats_1kg) == 5 and s.state != "closed"


def test_model_cannot_swap_product_on_a_bare_count():
    """Live slip seen today: 'haan 5 chahiye' at "how many?" came back as Saffola Gold 5 litre."""
    from agent.llm import HybridNLU, LLMNLU
    from agent.nlu import ProductMention, Turn

    class Slip(LLMNLU):
        def __init__(self):
            pass

        def parse(self, text, ctx=None):
            if "5 chahiye" in text:
                return Turn(intent="order", products=[ProductMention("Saffola Gold", "5 litre", 5, "litre")],
                            language="Hindi", confidence=0.9)
            return RuleNLU(CAT).parse(text, ctx)

    sc = Scenario("CHK", "x", R, ["haan", "saffola oats", "1 kg wala", "haan 5 chahiye", "bas"], lambda s: True,
                  auto=NO_XS)
    s = run_scenario(ST, sc, out_dir=Path(tempfile.mkdtemp()), nlu=HybridNLU(Slip(), CAT))[1]
    oats_1kg = next(k for k, p in ST.products.items() if p.brand == "Saffola" and "Oats" in p.name and p.pack == "1 kg")
    assert order_lines(s) == {oats_1kg: 5}


# ---------------------------------------------------------------- guru's call: early hand-over (10 Dec)
def test_replay_repeated_product_at_pack_question_reasks_never_hands_over():
    s = call(["Haan.", "Yeh nahi chahiye aur Saffola Oats.", "Saffola oats.", "pehla wala", "4"], auto={})
    acts = [t["action"] for t in agent_lines(s)]
    assert "escalate" not in acts and "ask_pack_again" in acts and s.state != "closed"
    oats_500 = next(k for k, p in ST.products.items() if p.brand == "Saffola" and "Oats" in p.name and p.pack == "500 g")
    assert s.cart.lines.get(oats_500) == 4


@pytest.mark.parametrize("lines", [["haan", "saffola oats 4 kg", "haan"], ["haan", "saffola oats", "4 kg", "haan"]])
def test_amount_in_kg_becomes_count_of_the_dividing_pack(lines):
    s = call(lines, auto={})
    oats_1kg = next(k for k, p in ST.products.items() if p.brand == "Saffola" and "Oats" in p.name and p.pack == "1 kg")
    assert "confirm_pack" in [t["action"] for t in agent_lines(s)] and s.cart.lines.get(oats_1kg) == 4


def test_two_litres_of_saffola_gold_is_two_1l_packs():
    s = call(["haan", "saffola gold 2 litre", "bas"])
    assert order_lines(s) == {"P006": 2}


def test_hand_over_only_after_three_unanswered_asks():
    s = call(["haan", "saffola oats", "saffola oats", "saffola oats"], auto={})
    assert "escalate" not in [t["action"] for t in agent_lines(s)]


def test_model_unusable_reply_falls_back_to_rules_not_repeat_please():
    from agent.llm import HybridNLU, LLMNLU
    from agent.nlu import Turn

    class Garbled(LLMNLU):
        def __init__(self):
            pass

        def parse(self, text, ctx=None):
            if text.startswith("Haan, place"):
                return Turn(intent="unclear", confidence=0.4, language="Hindi")   # bad JSON twice
            return RuleNLU(CAT).parse(text, ctx)

    sc = Scenario("CHK", "x", R, ["haan", "parachute 500 ml 10 bhej do", "bas", "nahi", "Haan, place kar do."],
                  lambda s: True, auto={})
    s = run_scenario(ST, sc, out_dir=Path(tempfile.mkdtemp()), nlu=HybridNLU(Garbled(), CAT))[1]
    assert s.outcome == "order_placed"


def test_misheard_bas_is_bas():
    from agent.voice import normalize_transcript
    assert normalize_transcript("Beas.") == "bas" and normalize_transcript("Bus") == "bas"


FRIENDS_REMOVE = ["Haan.", "Nihar aur Parachute coconut oil ka 500 ml ka paanch piece dijiye.",
                  "Haan, sirf Parachute coconut oil hi chahiye.", "Saffola Oats 1 kg ke paanch.", "bas",
                  "Nahi."]


def test_replay_half_named_product_is_asked_not_added():
    s = call(FRIENDS_REMOVE[:2])
    labels = [CAT.store.products[k].label if hasattr(CAT, "store") else k for k in s.cart.lines]
    assert len(s.cart.lines) == 1 and s.pending and s.pending["type"] == "qty"     # Nihar: how many?


def test_replay_remove_keep_only_and_readback_change():
    s = call(FRIENDS_REMOVE[:2], auto={})
    s.turn("Paanch aur Nihar Naturals nahi chahiye.")       # qty answer + removal in one turn
    assert len(s.cart.lines) == 1 and list(s.cart.lines.values()) == [5]
    for say in FRIENDS_REMOVE[3:]:
        if s.state != "readback":
            s.turn(say)
    assert s.state == "readback" and len(s.cart.lines) == 2
    s.turn("Nahi.")                                         # "kya badalna hai?"
    r = s.turn("Saffola Oats nahi chahiye.")
    assert len(s.cart.lines) == 1 and "rb_" in agent_lines(s)[-1]["action"]
    s.turn("haan")
    assert s.outcome == "order_placed"


def test_keep_only_named_item():
    s = call(["haan", "parachute 500 ml 5 aur nihar 500 ml 5 bhej do"])
    assert len(s.cart.lines) == 2
    s.turn("sirf Parachute coconut oil hi chahiye")
    assert len(s.cart.lines) == 1 and "Parachute" in s.transcript[-1]["text"]


def test_remove_at_readback_by_name():
    s = call(["haan", "parachute 500 ml 5 aur nihar 500 ml 5 bhej do", "bas"], auto={})
    if s.state != "readback":
        s.turn("nahi")
    assert s.state == "readback"
    s.turn("Nihar Naturals coconut oil nahi chahiye.")
    assert len(s.cart.lines) == 1 and agent_lines(s)[-1]["action"] in ("rb_removed", "rb_change", "readback")


def test_removing_item_not_in_cart_does_not_ask_its_pack():
    s = call(["haan", "parachute 500 ml 5 bhej do"], auto={})
    s.turn("Nihar Naturals nahi chahiye.")
    assert agent_lines(s)[-1]["action"] == "anything_else" and len(s.cart.lines) == 1


def test_empty_recording_is_reported_not_swallowed():
    from agent.voice import STTResult
    app = DemoApp()
    cid = app.start(R)["call_id"]
    s = app.calls[cid]["s"]
    n = len(s.transcript)

    class Vo:
        def transcribe(self, *a, **k):
            return STTResult("", 0.0, "hi-IN", 10, 1.0)
    app.voice = lambda *a, **k: Vo()
    v = app.voice_turn(cid, b"\0" * 500)
    assert v["notice"] and len(s.transcript) == n       # nothing fed to the engine, the user is told


def test_model_cannot_add_a_brand_that_was_not_said():
    from agent.llm import HybridNLU, LLMNLU
    from agent.nlu import ProductMention, Turn

    class Slip(LLMNLU):
        def __init__(self):
            pass

        def parse(self, text, ctx=None):
            return Turn(intent="order", confidence=0.9, language="Hindi",
                        products=[ProductMention("Saffola Oats", "500 g", 10)])
    t = HybridNLU(Slip(), CAT).parse("Aur Parachute 500 ml das.", {"pending": None})
    assert all("saffola" not in p.mention.lower() for p in t.products) and t.products


def test_more_bas_mishearings():
    from agent.voice import normalize_transcript
    assert normalize_transcript("Base.") == "bas" and normalize_transcript("Be.") == "bas"
    assert normalize_transcript("bas Bilbata two.").startswith("bas")


def test_cross_sell_offered_once_even_if_interrupted():
    s = call(["haan", "saffola gold 1 litre 5 bhej do", "bas"], auto={})
    assert agent_lines(s)[-1]["action"] == "cross_sell"
    s.turn("coconut oil ka daam kitna hai")
    s.turn("saffola gold das kar do")
    s.turn("bas")
    assert sum(a["action"] == "cross_sell" for a in agent_lines(s)) == 1


def test_garbled_word_mid_order_does_not_end_call_as_wrong_person():
    from agent.llm import HybridNLU, LLMNLU
    from agent.nlu import Turn

    class Odd(LLMNLU):
        def __init__(self):
            pass

        def parse(self, text, ctx=None):
            if text == "Xyz.":
                return Turn(intent="wrong_person", confidence=0.7, language="Hindi")
            return RuleNLU(CAT).parse(text, ctx)
    sc = Scenario("CHK", "x", R, ["haan", "parachute 500 ml 10 bhej do", "Xyz."], lambda s: True, auto={})
    s = run_scenario(ST, sc, out_dir=Path(tempfile.mkdtemp()), nlu=HybridNLU(Odd(), CAT))[1]
    assert s.state != "closed" and agent_lines(s)[-1]["action"] == "repeat_please"
