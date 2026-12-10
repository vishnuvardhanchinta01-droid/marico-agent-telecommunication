"""P4 regression (offline): LLM output shapes seen in the bake-off, replayed through
HybridNLU + dialogue. A fake LLM returns the awkward JSON real models produced."""
import json

import pytest

from agent.catalog import Catalog
from agent.data import DataStore
from agent.harness import run_scenario, scenarios
from agent.llm import HybridNLU, LLMNLU
from agent.nlu import RuleNLU

_store = DataStore()
_cat = Catalog(_store)
_rule = RuleNLU(_cat)

AWKWARD = {   # utterance (lowercase, contains) -> what an LLM returned
    "pichhli baar jaisa": dict(intent="order", products=[{"mention": "pichhli baar jaisa"}]),
    "kal call": dict(intent="not_interested"),
    "200 ml wala": dict(intent="order", products=[{"mention": "", "pack": "200 ml", "unit": "null", "qty": 1}]),
    "200 ml 6": dict(intent="deny", products=[{"mention": "", "pack": "200 ml", "qty": 6}]),
    "also want 2 saffola": dict(intent="order", language="Hindi",
                                products=[{"mention": "Saffola Gold", "pack": "1 litre", "qty": 2}]),
    # second live bake-off (Sarvam)
    "15 kar do": dict(intent="affirm", products=[{"mention": "Parachute", "qty": 15}]),
    "24 pieces": dict(intent="order", products=[{"mention": "Parachute", "qty": 24, "unit": "piece"}]),
    "thoda zyada": dict(intent="repeat_last", products=[{"mention": "Parachute Coconut Oil 500 ml",
                                                         "pack": "500 ml"}]),
    "small bottle": dict(intent="order", products=[{"mention": "Parachute Coconut Oil 200 ml",
                                                    "pack": "200 ml", "qty": 6}]),
    "[unclear]": dict(intent="repeat_last"),
    # simulated-call slips (Sarvam sims)
    "order repeat karo": dict(intent="repeat_last"),
    "pichla maal kam kyun": dict(intent="affirm"),
    "gold 1 litre ke das": dict(intent="order", products=[{"mention": "Saffola Gold", "pack": "1 litre", "qty": 10}]),
    "200 ml ke chhe": dict(intent="order", products=[{"mention": "Parachute", "pack": "200 ml", "qty": 6, "unit": "ml"}]),
    "500 ml pandara": dict(intent="order", products=[{"mention": "Parachute", "pack": "500 ml", "qty": 1}]),
    "wahi bhej do": dict(intent="repeat_last", products=[{"mention": "Saffola"}]),
    "gold 10 litre": dict(intent="order", products=[{"mention": "Saffola Gold", "qty": 10, "unit": "litre"}]),
    "delivery poori nahi": dict(intent="affirm", signals=["complaint"], note="last delivery short"),
    "aur kuch nahi chahiye": dict(intent="not_interested"),
    "500 ml 10 bhej": dict(intent="order", products=[{"mention": "Parachute Coconut Oil", "pack": "500 ml",
                                                      "qty": 10, "unit": "bhej do"}]),
}


class FakeClient:
    provider, m = "fake", None

    def chat(self, msgs, **k):
        said = msgs[-1]["content"].split("Retailer said: ")[-1].lower()
        for key, d in AWKWARD.items():
            if key in said:
                base = {"intent": "other", "products": [], "language": "Hindi", "confidence": 1,
                        "signals": [], "callback_time": None, "note": None}
                return json.dumps({**base, **d}), {}, 1
        return None, {}, 1


class FakeLLMNLU(LLMNLU):
    def __init__(self):
        self.c, self.m, self.system = FakeClient(), None, ""

    def parse(self, text, ctx=None):
        if self.c.chat([{"content": "Retailer said: " + text}])[0] is None:
            return _rule.parse(text, ctx)           # lines the fake has no opinion on
        return LLMNLU.parse(self, text, ctx)


@pytest.mark.parametrize("sid", ["SP01", "SP02", "CS05", "CS12", "CS17", "CS04", "CS07", "CS11", "CS18", "CS08", "CS13", "CS14", "SP04"])
def test_awkward_llm_outputs(sid, tmp_path):
    sc = next(s for s in scenarios(_store) if s.sid == sid)
    ok, s = run_scenario(_store, sc, out_dir=tmp_path, nlu=HybridNLU(FakeLLMNLU(), _cat))
    assert ok, "\n".join(f"{t['speaker']}: {t['text']}" for t in s.transcript)


def test_cross_sell_line_has_no_internal_reason(tmp_path):
    sc = next(s for s in scenarios(_store) if s.sid == "CS14")
    ok, s = run_scenario(_store, sc, out_dir=tmp_path)
    line = next(t["text"] for t in s.transcript if t.get("action") == "cross_sell")
    assert "recent orders" not in line and "range" not in line and "null" not in line


from agent.harness import Scenario, actions as _actions, order_lines as _order_lines  # noqa: E402


@pytest.mark.parametrize("lines,auto,check", [
    # "order repeat karo" after building a cart = read it back, never load last month's order
    (["haan", "parachute 500 ml 10 bhej do", "order repeat karo"], {"cross_sell": "nahi", "readback": "haan"},
     lambda s: _order_lines(s) == {"P001": 10}),
    # complaint said together with "yes" at the identity check is recorded, and the call goes on
    (["haan, par pichli delivery poori nahi aayi", "parachute 500 ml 10 bhej do", "bas"],
     {"cross_sell": "nahi", "readback": "haan"},
     lambda s: "complaint" in s.rec.kinds() and _order_lines(s).get("P001") == 10),
    # complaint phrased as a question at the identity check (sim: "pichla maal kam kyun aaya")
    (["haan, pehle ye batao pichla maal kam kyun aaya tha?", "parachute 500 ml 10 bhej do", "bas"],
     {"cross_sell": "nahi", "readback": "haan"},
     lambda s: "complaint" in s.rec.kinds()),
    # STT spelling "pandara" (15): the LLM read it as 1; the rule's number word wins
    (["haan", "parachute 500 ml pandara bhej do", "bas"], {"cross_sell": "nahi", "readback": "haan"},
     lambda s: _order_lines(s).get("P001") == 15),
    # voice: "1 litre ke das" is 10 packs of 1 litre, and "200 ml" is a pack, not a unit
    (["haan", "saffola gold 1 litre ke das bhej do", "parachute 200 ml ke chhe", "bas"],
     {"cross_sell": "nahi", "readback": "haan"},
     lambda s: _order_lines(s).get("P006") == 10 and _order_lines(s).get("P002") == 6),
    # "aur kuch nahi chahiye" with a cart = that's all, not "cancel the call"
    (["haan", "parachute 500 ml 10 bhej do", "bas"], {"cross_sell": "nahi, aur kuch nahi chahiye", "readback": "haan"},
     lambda s: _order_lines(s).get("P001") == 10),
    # "wahi bhej do" right after a suggestion = accept the suggestion, not last month's quantities
    (["haan", "theek hai, wahi bhej do"], {"cross_sell": "nahi", "readback": "haan"},
     lambda s: bool(_order_lines(s)) and all(
         q == l["suggested_qty"] for l in s.brief["lines"] for k, q in _order_lines(s).items() if k == l["sku"])),
])
def test_sim_call_slips(lines, auto, check, tmp_path):
    sc = Scenario("SIMX", "sim slip", "R003", lines, check, auto=auto)
    ok, s = run_scenario(_store, sc, out_dir=tmp_path, nlu=HybridNLU(FakeLLMNLU(), _cat))
    assert ok, "\n".join(f"{t['speaker']}: {t['text']}" for t in s.transcript)
