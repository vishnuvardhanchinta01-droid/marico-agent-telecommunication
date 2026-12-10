"""P2 gate: order engine rules, plus randomized property tests."""
import random

import pytest

from agent.catalog import Catalog
from agent.crosssell import CrossSellGate
from agent.orders import Cart, OrderBook, Policy, StockLedger
from agent.outcomes import CallRecords, EscalationTracker


@pytest.fixture
def engine(store, tmp_path):
    ledger = StockLedger(store)
    return {"ledger": ledger, "policy": Policy(store, ledger), "book": OrderBook(tmp_path / "o"),
            "cat": Catalog(store)}


def cart_for(store, engine, rid="R003", call="C1"):
    return Cart(call, store.retailers[rid], store, engine["ledger"], engine["policy"])


# ---- entity resolution ----
@pytest.mark.parametrize("mention,pack,sku", [
    ("parachute", "500 ml", "P001"), ("Parachute coconut oil 1 litre", None, "P003"),
    ("saffola gold", "5 litre", "P007"), ("masala oats", None, "P011"),
    ("livon serum 50 ml", None, "P013"), ("set wet deo", None, "P015"),
    ("peanut butter", None, "P020"), ("parachute jasmine", None, "P004"),
])
def test_resolve(engine, mention, pack, sku):
    r = engine["cat"].resolve(mention, pack)
    assert r.status == "resolved" and r.sku == sku


def test_small_bottle_is_ambiguous(engine):                         # CS12
    r = engine["cat"].resolve("Parachute small bottle")
    assert r.status == "ambiguous" and {"P001", "P002", "P003"} <= set(r.options)


def test_unknown_product(engine):
    assert engine["cat"].resolve("colgate").status == "not_found"


def test_units(store, engine):
    cat, ut = engine["cat"], store.cfg["units"]
    assert cat.convert_units("P006", 10, "litre", ut).units == 10      # README rule
    assert cat.convert_units("P007", 10, "litres", ut).units == 2
    assert cat.convert_units("P007", 3, "litres", ut).status == "bad_conversion"
    assert cat.convert_units("P001", 2, "dozen", ut).units == 24
    assert cat.convert_units("P001", 2, "box", ut).status == "unknown_unit"    # CS07
    assert cat.convert_units("P001", 1, "litre", ut).status == "unknown_unit"
    assert cat.convert_units("P001", None, None, ut).status == "vague_quantity"  # CS11


# ---- policy ----
def test_out_of_stock_offers_in_stock_alternative(store, engine):  # CS03
    ret = store.retailers["R001"]          # D001, P012 is out of stock there
    r = engine["policy"].check_line(ret, "P012", 2, "C1")
    assert r.action == "out_of_stock" and r.alternatives
    assert all(engine["ledger"].available("D001", s) > 0 for s in r.alternatives)


def test_cap_at_stock(store, engine):                               # CS13
    ret = store.retailers["R003"]
    avail = engine["ledger"].available(ret.distributor, "P001")
    r = engine["policy"].check_line(ret, "P001", avail + 5, "C1")
    assert r.action == "cap" and r.units == avail


def test_outlier_needs_confirmation(store, engine):                 # FR-24
    c = cart_for(store, engine)
    sku, h = next((s, h) for s, h in c.ret.history.items()
                  if engine["ledger"].available(c.ret.distributor, s) > 3 * h.avg_monthly + 1)
    q = int(3 * h.avg_monthly) + 1
    assert c.set_line(sku, q).action == "needs_confirmation"
    assert c.confirm_outlier(sku, q).ok


# ---- cart, read-back, commit ----
def test_change_after_readback_voids_it(store, engine):             # CS04, CS17
    c = cart_for(store, engine)
    assert c.set_line("P001", 10).ok
    c.readback()
    assert c.set_line("P001", 15).ok
    order, status = c.commit(engine["book"], explicit_yes=True)
    assert order is None and status == "readback_stale"
    c.readback()
    order, status = c.commit(engine["book"], explicit_yes=True)
    assert status == "committed" and order["lines"][0]["quantity"] == 15


def test_no_commit_without_yes(store, engine):
    c = cart_for(store, engine)
    c.set_line("P001", 2)
    c.readback()
    assert c.commit(engine["book"], explicit_yes=False)[1] == "no_explicit_confirmation"


def test_duplicate_commit_is_noop(store, engine):
    c = cart_for(store, engine)
    c.set_line("P001", 2)
    c.readback()
    o1, _ = c.commit(engine["book"], True)
    stock_after = engine["ledger"].stock[("D001", "P001")]
    o2, status = c.commit(engine["book"], True)
    assert status == "duplicate_ignored" and o1 == o2
    assert engine["ledger"].stock[("D001", "P001")] == stock_after


def test_order_record_fields(store, engine):
    c = cart_for(store, engine)
    c.set_line("P001", 3)
    c.readback()
    o, _ = c.commit(engine["book"], True)
    for k in ("retailer_id", "distributor_id", "call_id", "timestamp", "language", "lines",
              "order_value_inr", "confirmation_status", "stock_freshness", "idempotency_key"):
        assert k in o
    assert o["order_value_inr"] == 3 * store.products["P001"].price


def test_no_price_or_discount_input():                              # CS08
    import inspect
    sig = inspect.signature(Cart.set_line)
    assert set(sig.parameters) == {"self", "sku", "units"}


def test_two_calls_cannot_oversell(store, engine):
    a = cart_for(store, engine, "R003", "CA")
    b = cart_for(store, engine, "R002", "CB")          # same distributor D001
    avail = engine["ledger"].available("D001", "P001")
    assert a.confirm_outlier("P001", avail).ok
    assert b.set_line("P001", 1).action in ("out_of_stock", "cap")


# ---- property test: thousands of random carts never break the rules ----
def test_random_carts_never_violate(store, engine):
    rng = random.Random(7)
    rids = [r for r in store.retailers if not store.retailers[r].dnc]
    skus = list(store.products)
    violations = 0
    for i in range(3000):
        ret = store.retailers[rng.choice(rids)]
        c = Cart(f"R{i}", ret, store, engine["ledger"], engine["policy"])
        for _ in range(rng.randint(1, 5)):
            op = rng.random()
            sku = rng.choice(skus)
            if op < 0.7:
                c.set_line(sku, rng.randint(1, 120))
            elif op < 0.85:
                c.remove(sku)
            else:
                c.readback()
        if rng.random() < 0.6:
            c.readback()
        order, status = c.commit(engine["book"], explicit_yes=rng.random() < 0.8)
        if order:
            for l in order["lines"]:
                if l["unit_price_inr"] != store.products[l["sku"]].price:
                    violations += 1
        else:
            engine["ledger"].release(c.call_id)
    assert violations == 0
    assert all(v >= 0 for v in engine["ledger"].stock.values())    # never oversold


# ---- cross-sell and escalation ----
def test_cross_sell_gate():
    g = CrossSellGate()
    assert not g.allowed(False, set())
    assert not g.allowed(True, {"busy"})
    assert g.allowed(True, set())
    g.record_attempt(accepted=False)
    assert not g.allowed(True, set())


def test_escalation_triggers(store):
    e = EscalationTracker(store.cfg)
    assert e.check("wants_human", set())                             # CS10
    assert e.check(None, {"complaint"})                              # CS06
    assert e.check(None, {"discount_request"})                       # CS08
    e2 = EscalationTracker(store.cfg)
    assert e2.check(None, {"annoyed"}) is None
    assert e2.check(None, {"annoyed"})
    e3 = EscalationTracker(store.cfg)
    e3.clarification_failed("P001")
    assert e3.clarification_failed("P001")


def test_records(tmp_path):
    r = CallRecords("CX", "R005", tmp_path)
    r.record("callback", when="after 17:00")
    r.record("market_insight", note="competitor scheme on coconut oil")
    log = r.close("no_order")
    assert {"callback", "market_insight"} == {x["type"] for x in log["records"]}
