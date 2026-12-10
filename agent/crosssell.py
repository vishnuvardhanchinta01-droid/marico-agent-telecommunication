"""Cross-sell rules (FR-31 to FR-34). Code picks the product; the LLM only words the offer."""
from __future__ import annotations

MECHANICS = {
    "Saffola Gold replenishment": "replenishment",
    "Parachute 200 ml to 500 ml trade-up": "trade_up",
    "Livon / Set Wet personal care cross-sell": "cross_category",
    "Saffola Oats cross-sell": "cross_category",
    "No clear opportunity": "none",
}
CANDIDATES = {
    "Saffola Gold replenishment": ["P006", "P007"],
    "Parachute 200 ml to 500 ml trade-up": ["P001"],
    "Livon / Set Wet personal care cross-sell": ["P012", "P013", "P014", "P015"],
    "Saffola Oats cross-sell": ["P009", "P010", "P011"],
}


def pick_cross_sell(store, ret, in_cart: set[str] | None = None, stock_fn=None) -> dict | None:
    """Return one in-stock, not-in-cart suggestion for this retailer, or None.

    stock_fn(distributor, sku) -> units available to this retailer (defaults to raw stock).
    Preference: an SKU the retailer has bought before (replenishment) for the replenishment
    mechanic; an SKU NOT in history for cross-category; P002 buyers for trade-up.
    """
    in_cart = in_cart or set()
    opp = ret.cross_sell
    mech = MECHANICS.get(opp, "none")
    if mech == "none":
        return None
    stock_fn = stock_fn or store.stock_units
    cands = [s for s in CANDIDATES.get(opp, []) if s not in in_cart and stock_fn(ret.distributor, s) > 0]
    if not cands:
        return None
    if mech == "trade_up":
        if "P002" not in ret.history and "P002" not in in_cart:
            return None
        reason = "Buys Parachute 200 ml; 500 ml is better value per ml"
        sku = cands[0]
    elif mech == "replenishment":
        bought = [s for s in cands if s in ret.history]
        sku = bought[0] if bought else cands[0]
        reason = "Saffola Gold is a regular line for this store" if bought else \
            "Saffola Gold flagged as an opportunity for this store"
    else:
        fresh = [s for s in cands if s not in ret.history]
        sku = (fresh or cands)[0]
        reason = f"{store.products[sku].brand} not in recent orders; fits this store's range"
    h = ret.history.get(sku)
    qty = max(1, round(h.avg_monthly / 2)) if h else 3   # small starter quantity
    qty = min(qty, stock_fn(ret.distributor, sku))
    return {"mechanic": mech, "opportunity": opp, "sku": sku, "label": store.products[sku].label,
            "suggested_qty": qty, "reason": reason}


class CrossSellGate:
    """Per-call state: at most one attempt, only after main order, never if busy/annoyed."""

    def __init__(self, max_attempts: int = 1, enabled: bool = True):
        self.max_attempts = max_attempts
        self.enabled = enabled           # FR-34: switch off per retailer/region
        self.attempts = 0
        self.refused = False

    def allowed(self, main_order_captured: bool, signals: set[str]) -> bool:
        if not self.enabled or self.refused or self.attempts >= self.max_attempts or getattr(self, "offered", False):
            return False
        if not main_order_captured:
            return False
        return not ({"busy", "annoyed"} & signals)

    def record_attempt(self, accepted: bool):
        self.attempts += 1
        if not accepted:
            self.refused = True          # FR-33
