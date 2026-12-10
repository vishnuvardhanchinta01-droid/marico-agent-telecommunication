"""Entity resolution: product mentions -> SKU, spoken units -> sellable units (FR-18, FR-19).

The LLM extracts the raw mention ("parachute 500 wala", "saffola gold") plus a number and a
unit word. This module decides the SKU and the unit count. It never guesses: ambiguous
mentions, vague sizes ("small bottle") and unknown units (box, carton) come back as
clarification requests.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# Colloquial aliases on top of brand/name/pack. Hindi words in Roman script.
EXTRA_ALIASES = {
    "P001": ["parachute", "parachute oil", "parachute tel", "nariyal tel", "coconut oil"],
    "P002": ["parachute", "parachute oil", "parachute tel", "nariyal tel", "coconut oil"],
    "P003": ["parachute", "parachute oil", "parachute tel", "nariyal tel", "coconut oil"],
    "P004": ["jasmine", "advansed jasmine", "parachute jasmine"],
    "P005": ["aloe vera", "aloe", "parachute aloe vera", "advansed aloe vera"],
    "P006": ["saffola gold", "gold oil"],
    "P007": ["saffola gold", "gold oil"],
    "P008": ["saffola active"],
    "P009": ["saffola oats", "oats"],
    "P010": ["saffola oats", "oats"],
    "P011": ["masala oats", "saffola masala oats"],
    "P012": ["livon", "livon serum", "serum"],
    "P013": ["livon", "livon serum", "serum"],
    "P014": ["set wet gel", "hair gel", "setwet gel", "gel"],
    "P015": ["set wet deo", "deo", "deodorant", "setwet deo"],
    "P016": ["hair cream", "parachute hair cream"],
    "P017": ["nihar", "nihar oil", "nihar naturals"],
    "P018": ["nihar", "nihar oil", "nihar naturals"],
    "P019": ["honey", "saffola honey"],
    "P020": ["peanut butter", "saffola peanut butter"],
}
VAGUE_SIZE = {"small", "chhota", "chota", "chhoti", "big", "bada", "badi", "large", "medium",
              "normal", "regular", "usual"}
PACK_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(ml|l|ltr|litre|liter|litres|liters|g|gm|gms|gram|grams|kg)\b")
UNIT_ML = {"ml": 1, "l": 1000, "ltr": 1000, "litre": 1000, "liter": 1000, "litres": 1000,
           "liters": 1000, "g": 1, "gm": 1, "gms": 1, "gram": 1, "grams": 1, "kg": 1000}
LITRE_WORDS = {"l", "ltr", "litre", "liter", "litres", "liters"}


def parse_pack(text: str) -> float | None:
    """'500 ml' -> 500.0, '1 litre' -> 1000.0, '40 g' -> 40.0 (ml and g share one scale)."""
    m = PACK_RE.search(text.lower())
    if not m:
        return None
    return float(m.group(1)) * UNIT_ML[m.group(2)]


@dataclass
class Resolution:
    status: str                      # resolved | ambiguous | not_found
    sku: str | None = None
    options: list[str] = field(default_factory=list)
    reason: str = ""


@dataclass
class UnitResult:
    status: str                      # ok | unknown_unit | vague_quantity | bad_conversion
    units: int | None = None
    reason: str = ""


class Catalog:
    def __init__(self, store):
        self.store = store
        self.aliases: dict[str, set[str]] = {}
        for sku, p in store.products.items():
            a = {p.name.lower(), f"{p.name} {p.pack}".lower()}
            if "advansed" not in p.name.lower():      # "Parachute 200 ml" = the core oil;
                a.add(f"{p.brand} {p.pack}".lower())   # variants need "jasmine"/"aloe"
            a.update(EXTRA_ALIASES.get(sku, []))
            self.aliases[sku] = a
        self.brand_skus: dict[str, list[str]] = {}
        for sku, p in store.products.items():
            self.brand_skus.setdefault(p.brand.lower(), []).append(sku)

    def _match(self, text: str) -> list[str]:
        best, hits = 0, []
        for sku, aliases in self.aliases.items():
            for a in aliases:
                if re.search(rf"(?<![a-z]){re.escape(a)}(?:e?s)?(?![a-z])", text):   # plural: "parachutes"
                    if len(a) > best:
                        best, hits = len(a), [sku]
                    elif len(a) == best and sku not in hits:
                        hits.append(sku)
        if not hits:   # brand alone -> every SKU of that brand (ambiguous)
            for brand, skus in self.brand_skus.items():
                if re.search(rf"(?<![a-z]){re.escape(brand)}(?:e?s)?(?![a-z])", text):
                    hits.extend(skus)
        return hits

    def resolve(self, mention: str, pack: str | None = None) -> Resolution:
        text = f"{mention} {pack or ''}".lower().replace("-", " ")
        text = re.sub(r"\s+", " ", text).strip()
        cands = self._match(text)
        if not cands:
            return Resolution("not_found", reason=f"no product matches '{mention}'")
        size = parse_pack(text)
        if size is not None:
            sized = [s for s in cands if parse_pack(self.store.products[s].pack) == size]
            if len(sized) == 1:
                return Resolution("resolved", sized[0], reason="name and pack size match")
            if not sized:
                return Resolution("ambiguous", options=sorted(cands),
                                  reason=f"no {mention} in that pack size; available packs listed")
            cands = sized
        if len(cands) == 1:
            vague = set(text.split()) & VAGUE_SIZE
            return Resolution("resolved", cands[0],
                              reason="unique match" + (" (size word ignored)" if vague else ""))
        return Resolution("ambiguous", options=sorted(cands, key=lambda s: parse_pack(
            self.store.products[s].pack) or 0), reason="several packs or products match; ask which")

    def convert_units(self, sku: str, qty: float | None, unit: str | None,
                      unit_table: dict) -> UnitResult:
        if qty is None:
            return UnitResult("vague_quantity", reason="no number given; ask how many")
        u = (unit or "piece").strip().lower()
        p = self.store.products[sku]
        if u in unit_table:
            n = qty * unit_table[u]
        elif u in LITRE_WORDS:
            pack_ml = parse_pack(p.pack)
            if p.pack.endswith(("litre", "liter")) and pack_ml:
                n = qty * 1000 / pack_ml          # README: 10 litres of 1L Saffola = 10 units
                if n != int(n):
                    return UnitResult("bad_conversion",
                                      reason=f"{qty} litres is not a whole number of {p.pack} packs")
            else:
                return UnitResult("unknown_unit", reason=f"{p.label} is not sold by the litre")
        else:
            return UnitResult("unknown_unit",
                              reason=f"no conversion for '{u}' in the data; ask how many pieces")
        if n != int(n) or n <= 0:
            return UnitResult("bad_conversion", reason="quantity must be a positive whole number")
        return UnitResult("ok", int(n))
