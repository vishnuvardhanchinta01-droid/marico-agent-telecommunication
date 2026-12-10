"""P0 and P1 gates."""
from agent.planner import make_brief, plan_calls


# ---- P0 gate ----
def test_row_counts(store):
    c = store.validate()["counts"]
    assert c == {"retailers": 100, "skus": 20, "purchase_history_rows": 1000,
                 "inventory_rows": 200, "preference_rows": 100, "scenarios": 19,
                 "distributors": 10}


def test_every_history_row_joins(store):
    assert sum(len(r.history) for r in store.retailers.values()) == 1000
    for r in store.retailers.values():
        for sku in r.history:
            assert (r.distributor, sku) in store.stock


def test_known_issues_flagged(store):
    checks = {i["check"] for i in store.validate()["issues"]}
    assert {"readme_count_mismatch", "do_not_call", "no_box_conversion",
            "multiple_pack_sizes", "stock_snapshot"} <= checks
    assert store.retailers["R001"].dnc


# ---- P1 gate ----
def test_no_dnc_in_plan(store):
    plan = plan_calls(store)
    assert all(not store.retailers[r].dnc for r in plan.eligible)
    assert {"R001", "R025", "R082"} <= set(plan.excluded)


def test_brief_quantities_within_caps(store):
    plan = plan_calls(store)
    for rid in plan.eligible:
        b = make_brief(store, plan, rid)
        ret = store.retailers[rid]
        assert 1 <= len(b["lines"]) <= store.cfg["brief"]["max_skus"]
        for l in b["lines"]:
            h = ret.history[l["sku"]]
            assert l["suggested_qty"] <= l["allocated_stock"]
            assert l["suggested_qty"] <= store.stock_units(ret.distributor, l["sku"])
            assert l["suggested_qty"] <= -(-12 * h.last_qty // 10)        # ceil(1.2 x last)
            assert l["unit_price"] == store.products[l["sku"]].price


def test_basket_never_overshoots_like_naive(store):
    plan = plan_calls(store)
    for rid in plan.eligible:
        b = make_brief(store, plan, rid)
        tov = store.retailers[rid].typical_order_value
        # overshoot cap: never past 1.3x typical (vs ~2.5x when summing last orders)
        assert b["basket_value"] <= 1.3 * tov + 1e-6


def test_allocation_never_exceeds_stock(store):
    for rule in ("priority", "fcfs"):
        plan = plan_calls(store, rule)
        used = {}
        for rid, a in plan.allocation.items():
            d = store.retailers[rid].distributor
            for sku, q in a.items():
                used[(d, sku)] = used.get((d, sku), 0) + q
        for k, q in used.items():
            assert q <= store.stock_units(*k)


def test_cross_sell_in_stock_and_not_in_basket(store):
    plan = plan_calls(store)
    for rid in plan.eligible:
        b = make_brief(store, plan, rid)
        xs = b["cross_sell"]
        if xs:
            assert xs["sku"] not in {l["sku"] for l in b["lines"]}
            assert store.stock_units(b["distributor_id"], xs["sku"]) > 0
            assert 1 <= xs["suggested_qty"]


def test_golden_brief_r003(store):
    plan = plan_calls(store)
    b = make_brief(store, plan, "R003")
    assert b["language"] == "Hindi" and b["distributor_id"] == "D001"
    assert b["lines"], "R003 should have due SKUs"
    assert "plan_reason" in b and b["delivery_slot"]
