"""P2 order engine: stock ledger, policy checks, cart, read-back and commit.

FR-20 to FR-25 (policy), FR-28 (change voids read-back), FR-38 to FR-42 (read-back,
cart-hash confirmation, idempotent commit, order JSON). The LLM can only REQUEST cart actions;
prices, caps and commits are decided here.
"""
from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class StockLedger:
    """Shared stock with soft reservations per call (FR-21, NFR-12)."""

    def __init__(self, store):
        self._lock = threading.Lock()
        self.stock = {k: v.units for k, v in store.stock.items()}
        self.reserved: dict[tuple[str, str], dict[str, int]] = {}

    def available(self, d: str, sku: str, call_id: str | None = None) -> int:
        others = sum(q for c, q in self.reserved.get((d, sku), {}).items() if c != call_id)
        return self.stock.get((d, sku), 0) - others

    def reserve(self, call_id: str, d: str, sku: str, qty: int) -> bool:
        with self._lock:
            if qty > self.available(d, sku, call_id):
                return False
            self.reserved.setdefault((d, sku), {})[call_id] = qty
            return True

    def release(self, call_id: str, d: str | None = None, sku: str | None = None):
        with self._lock:
            for key, res in self.reserved.items():
                if (d is None or key == (d, sku)) and call_id in res:
                    del res[call_id]

    def restock(self, d: str, lines: dict[str, int]):
        """A cancelled or superseded order gives its units back (ported from marico-1)."""
        with self._lock:
            for sku, q in lines.items():
                self.stock[(d, sku)] = self.stock.get((d, sku), 0) + q

    def commit(self, call_id: str, d: str, lines: dict[str, int]) -> bool:
        """Atomic: all lines decrement or none."""
        with self._lock:
            for sku, q in lines.items():
                if self.stock.get((d, sku), 0) - sum(
                        v for c, v in self.reserved.get((d, sku), {}).items() if c != call_id) < q:
                    return False
            for sku, q in lines.items():
                self.stock[(d, sku)] -= q
                self.reserved.get((d, sku), {}).pop(call_id, None)
            return True


@dataclass
class PolicyResult:
    ok: bool
    action: str          # accept | cap | out_of_stock | needs_confirmation | reject
    units: int = 0       # units the engine will accept
    reasons: list[str] = field(default_factory=list)
    alternatives: list[str] = field(default_factory=list)


class Policy:
    def __init__(self, store, ledger: StockLedger):
        self.store, self.ledger = store, ledger
        self.cfg = store.cfg["policy"]

    def alternatives(self, ret, sku: str, call_id: str) -> list[str]:
        p = self.store.products[sku]
        pool = [s for s, q in self.store.products.items() if s != sku and q.category == p.category]
        pool.sort(key=lambda s: (self.store.products[s].brand != p.brand,
                                 self.store.products[s].name != p.name))
        return [s for s in pool if self.ledger.available(ret.distributor, s, call_id) > 0][:2]

    def check_line(self, ret, sku: str, units: int, call_id: str,
                   confirmed_outlier: bool = False) -> PolicyResult:
        if sku not in self.store.products:
            return PolicyResult(False, "reject", reasons=["unknown SKU"])
        p = self.store.products[sku]
        if units < p.moq:
            return PolicyResult(False, "reject", reasons=[f"below MOQ {p.moq}"])
        avail = self.ledger.available(ret.distributor, sku, call_id)
        if avail <= 0:                                                     # CS03
            return PolicyResult(False, "out_of_stock", 0, [f"{p.label} out of stock at "
                                f"{ret.distributor}"], self.alternatives(ret, sku, call_id))
        if units > avail:                                                  # FR-20, CS13
            return PolicyResult(False, "cap", avail,
                                [f"only {avail} available at {ret.distributor}"])
        h = ret.history.get(sku)
        if h and not confirmed_outlier and units > self.cfg["outlier_qty_vs_avg_monthly"] * h.avg_monthly:
            return PolicyResult(False, "needs_confirmation", units,           # FR-24
                                [f"{units} is far above usual (avg {h.avg_monthly:.0f}/month, "
                                 f"last {h.last_qty})"])
        return PolicyResult(True, "accept", units)

    def check_order_total(self, ret, total: float) -> list[str]:          # FR-25
        lim = self.cfg["outlier_total_vs_typical"] * ret.typical_order_value
        return [f"order total Rs {total:.0f} is above {self.cfg['outlier_total_vs_typical']}x "
                f"typical (Rs {ret.typical_order_value:.0f})"] if total > lim else []


class OrderBook:
    """Durable, idempotent order store (FR-40, NFR-08)."""

    def __init__(self, out_dir: Path | None = None):
        self.dir = out_dir or ROOT / "outputs" / "orders"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.keys: dict[str, dict] = {}

    def write(self, order: dict) -> tuple[dict, bool]:
        k = order["idempotency_key"]
        if k in self.keys:
            return self.keys[k], False
        path = self.dir / f"{order['order_id']}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(order, indent=2))
        tmp.replace(path)                     # atomic rename = durable write
        self.keys[k] = order
        return order, True

    def set_status(self, order: dict, status: str, **extra) -> dict:
        """Cancel / supersede a saved order. The file is rewritten with the new status; the
        original lines stay in it for audit."""
        order.update(confirmation_status=status, **extra,
                     updated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        path = self.dir / f"{order['order_id']}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(order, indent=2))
        tmp.replace(path)
        return order


class Cart:
    def __init__(self, call_id: str, ret, store, ledger: StockLedger, policy: Policy,
                 language: str | None = None):
        self.call_id, self.ret, self.store = call_id, ret, store
        self.ledger, self.policy = ledger, policy
        self.lines: dict[str, int] = {}
        self.readback_hash: str | None = None
        self.language = language or ret.language
        self.confirmed_outliers: set[str] = set()
        self.committed: dict | None = None

    # ---- state ----
    def hash(self) -> str:
        return hashlib.sha256(json.dumps(sorted(self.lines.items())).encode()).hexdigest()[:16]

    def total(self) -> float:
        return sum(q * self.store.products[s].price for s, q in self.lines.items())

    # ---- edits (each voids the read-back, FR-28) ----
    def set_line(self, sku: str, units: int) -> PolicyResult:
        if self.committed:
            return PolicyResult(False, "reject", reasons=["order already committed"])
        r = self.policy.check_line(self.ret, sku, units, self.call_id,
                                   confirmed_outlier=sku in self.confirmed_outliers)
        if r.ok:
            if not self.ledger.reserve(self.call_id, self.ret.distributor, sku, units):
                return PolicyResult(False, "cap", self.ledger.available(
                    self.ret.distributor, sku, self.call_id), ["stock changed during call"])
            self.lines[sku] = units
            self.readback_hash = None
        return r

    def confirm_outlier(self, sku: str, units: int) -> PolicyResult:
        self.confirmed_outliers.add(sku)
        return self.set_line(sku, units)

    def remove(self, sku: str):
        if sku in self.lines:
            del self.lines[sku]
            self.ledger.release(self.call_id, self.ret.distributor, sku)
            self.readback_hash = None

    def clear(self):
        for sku in list(self.lines):
            self.remove(sku)

    # ---- read-back and commit ----
    def readback(self) -> dict:
        self.readback_hash = self.hash()
        items = [{"sku": s, "label": self.store.products[s].label, "qty": q,
                  "unit_price": self.store.products[s].price,
                  "line_value": q * self.store.products[s].price} for s, q in self.lines.items()]
        return {"items": items, "item_count": len(items), "total": self.total(),
                "flags": self.policy.check_order_total(self.ret, self.total()),
                "hash": self.readback_hash}

    def commit(self, book: OrderBook, explicit_yes: bool) -> tuple[dict | None, str]:
        if self.committed:
            return book.write(self.committed)[0], "duplicate_ignored"
        if not explicit_yes:
            return None, "no_explicit_confirmation"
        if not self.lines:
            return None, "empty_cart"
        if self.readback_hash is None or self.readback_hash != self.hash():   # FR-39
            return None, "readback_stale"
        if not self.ledger.commit(self.call_id, self.ret.distributor, self.lines):
            return None, "stock_conflict"
        key = hashlib.sha256(f"{self.call_id}:{self.readback_hash}".encode()).hexdigest()[:24]
        now = datetime.now(timezone.utc)
        prov = any(self.store.stock[(self.ret.distributor, s)].provisional for s in self.lines)
        order = {                                                                 # FR-42
            "order_id": f"ORD-{self.call_id}" + (f"-A{self.version}" if getattr(self, "version", 0) else ""),
            "call_id": self.call_id,
            "retailer_id": self.ret.rid,
            "distributor_id": self.ret.distributor,
            "timestamp": now.isoformat(timespec="seconds"),
            "language": self.language,
            "lines": [{"sku": s, "product": self.store.products[s].label, "quantity": q,
                       "unit": self.store.products[s].selling_unit,
                       "unit_price_inr": self.store.products[s].price,
                       "line_value_inr": q * self.store.products[s].price}
                      for s, q in self.lines.items()],
            "order_value_inr": self.total(),
            "confirmation_status": "confirmed",
            "stock_freshness": "provisional" if prov else "fresh",
            "idempotency_key": key,
            **({"amends": self.amends} if getattr(self, "amends", None) else {}),
        }
        order, _ = book.write(order)
        self.committed = order
        return order, "committed"
