"""P0: load the workbook, join it, validate it (FR-01 to FR-03)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]


def load_config(path: Path | None = None) -> dict:
    return yaml.safe_load((path or ROOT / "config.yaml").read_text())


@dataclass
class Product:
    sku: str
    brand: str
    name: str
    pack: str
    category: str
    mrp: float
    price: float          # Distributor_Billing_Price_INR (the only price used for orders)
    selling_unit: str
    moq: int

    @property
    def label(self) -> str:
        return f"{self.name} {self.pack}"


@dataclass
class History:
    sku: str
    order_date: date
    last_qty: int
    prev_qty: int
    avg_monthly: float
    days_since: int


@dataclass
class Retailer:
    rid: str
    name: str
    city: str
    state: str
    language: str
    outlet_type: str
    segment: str
    distributor: str
    contact_id: str
    monthly_sales: float
    window: str = ""
    brands: list[str] = field(default_factory=list)
    frequency_days: int = 30
    typical_order_value: float = 0.0
    cross_sell: str = ""
    dnc: bool = False
    history: dict[str, History] = field(default_factory=dict)


@dataclass
class StockRow:
    distributor: str
    sku: str
    units: int
    status: str
    updated: date
    provisional: bool = False


class DataStore:
    def __init__(self, cfg: dict | None = None, workbook: Path | None = None):
        self.cfg = cfg or load_config()
        wb = workbook or ROOT / self.cfg["data"]["workbook"]
        self.sheets = pd.read_excel(wb, sheet_name=None)
        self.products: dict[str, Product] = {}
        self.retailers: dict[str, Retailer] = {}
        self.stock: dict[tuple[str, str], StockRow] = {}
        self.scenarios: list[dict] = []
        self.issues: list[dict] = []
        self._load()

    # FR-01
    def _load(self):
        s = self.sheets
        for r in s["Product_Master"].itertuples(index=False):
            self.products[r.SKU_ID] = Product(r.SKU_ID, r.Brand, r.Product_Name, r.Pack_Size,
                                              r.Category, float(r.MRP_INR),
                                              float(r.Distributor_Billing_Price_INR),
                                              r.Selling_Unit, int(r.MOQ_Units))
        for r in s["Retailer_Master"].itertuples(index=False):
            self.retailers[r.Retailer_ID] = Retailer(
                r.Retailer_ID, r.Retailer_Name, r.City, r.State, r.Preferred_Language,
                r.Outlet_Type, r.Retailer_Segment, r.Distributor_ID, r.Synthetic_Contact_ID,
                float(r.Estimated_Monthly_Sales_INR))
        for r in s["Retailer_Preferences"].itertuples(index=False):
            ret = self.retailers.get(r.Retailer_ID)
            if ret is None:
                continue
            ret.window = r.Preferred_Calling_Window
            ret.brands = [b.strip() for b in str(r.Preferred_Brands).split(",")]
            ret.frequency_days = int(r.Purchase_Frequency_Days)
            ret.typical_order_value = float(r.Typical_Order_Value_INR)
            ret.cross_sell = r.Cross_Sell_Opportunity
            ret.dnc = str(r.Do_Not_Call_Flag).strip().lower() == "yes"
            if r.Preferred_Language != ret.language:
                self.issues.append({"check": "language_mismatch", "retailer": ret.rid})
        for r in s["Purchase_History"].itertuples(index=False):
            ret = self.retailers.get(r.Retailer_ID)
            if ret is None or r.SKU_ID not in self.products:
                continue
            ret.history[r.SKU_ID] = History(r.SKU_ID, pd.Timestamp(r.Order_Date).date(),
                                            int(r.Last_Order_Quantity_Units),
                                            int(r.Previous_Order_Quantity_Units),
                                            float(r.Average_Monthly_Quantity_Units),
                                            int(r.Days_Since_Last_Order))
        as_of = date.fromisoformat(self.cfg["data"]["as_of_date"])
        max_age = self.cfg["data"]["stock_max_age_days"]
        for r in s["Distributor_Inventory"].itertuples(index=False):
            upd = pd.Timestamp(r.Last_Updated).date()
            self.stock[(r.Distributor_ID, r.SKU_ID)] = StockRow(
                r.Distributor_ID, r.SKU_ID, int(r.Available_Stock_Units), r.Stock_Status, upd,
                provisional=(as_of - upd).days > max_age)  # FR-03
        self.scenarios = s["Call_Scenarios"].to_dict("records")

    def stock_units(self, distributor: str, sku: str) -> int:
        row = self.stock.get((distributor, sku))
        return row.units if row else 0

    # FR-02
    def validate(self) -> dict:
        s = self.sheets
        readme = dict(zip(s["README"].iloc[:, 0], s["README"].iloc[:, 1]))
        issues = list(self.issues)
        counts = {
            "retailers": len(s["Retailer_Master"]),
            "skus": len(s["Product_Master"]),
            "purchase_history_rows": len(s["Purchase_History"]),
            "inventory_rows": len(s["Distributor_Inventory"]),
            "preference_rows": len(s["Retailer_Preferences"]),
            "scenarios": len(s["Call_Scenarios"]),
            "distributors": s["Retailer_Master"]["Distributor_ID"].nunique(),
        }
        claimed = {"retailers": 100, "skus": 20, "purchase_history_rows": 1000,
                   "inventory_rows": 100, "preference_rows": 100, "scenarios": 20}
        for k, v in claimed.items():
            if counts[k] != v:
                issues.append({"check": "readme_count_mismatch", "item": k,
                               "readme": v, "actual": counts[k]})
        for ret in self.retailers.values():
            if ret.dnc:
                issues.append({"check": "do_not_call", "retailer": ret.rid, "name": ret.name})
        # orphans
        dists = {d for d, _ in self.stock}
        for ret in self.retailers.values():
            if ret.distributor not in dists:
                issues.append({"check": "retailer_distributor_missing_stock", "retailer": ret.rid})
        missing_pairs = [(d, k) for d in dists for k in self.products if (d, k) not in self.stock]
        if missing_pairs:
            issues.append({"check": "missing_stock_rows", "count": len(missing_pairs)})
        # multi-pack brands and unit gaps
        by_name: dict[str, list[str]] = {}
        for p in self.products.values():
            by_name.setdefault(p.name, []).append(p.label)
        for name, packs in by_name.items():
            if len(packs) > 1:
                issues.append({"check": "multiple_pack_sizes", "product": name, "packs": packs})
        issues.append({"check": "no_box_conversion",
                       "detail": "No box/carton/case conversion in data; agent must clarify (CS07)"})
        moqs = {p.moq for p in self.products.values()}
        if moqs == {1}:
            issues.append({"check": "moq_all_one", "detail": "MOQ is 1 for every SKU"})
        dates = sorted({r.updated.isoformat() for r in self.stock.values()})
        prov = sum(r.provisional for r in self.stock.values())
        issues.append({"check": "stock_snapshot", "dates": dates, "provisional_rows": prov})
        status = {}
        for r in self.stock.values():
            status[r.status] = status.get(r.status, 0) + 1
            if (r.units == 0) != (r.status == "Out of stock"):
                issues.append({"check": "status_units_mismatch", "pair": [r.distributor, r.sku]})
        return {"counts": counts, "readme": readme, "stock_status": status, "issues": issues}
