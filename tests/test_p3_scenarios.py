"""P3 gate: every scripted scenario passes its deterministic check (stand-in NLU)."""
import pytest

from agent.data import DataStore
from agent.harness import run_scenario, scenarios

_store = DataStore()


@pytest.mark.parametrize("sc", scenarios(_store), ids=lambda s: f"{s.sid}-{s.name}")
def test_scenario(sc, tmp_path):
    ok, s = run_scenario(_store, sc, out_dir=tmp_path)
    assert ok, "\n".join(f"{t['speaker']}: {t['text']}" for t in s.transcript)


def test_dnc_retailer_never_dialled(tmp_path):
    from agent.harness import Scenario
    sc = Scenario("DNC", "R001 is do-not-call", "R003", [], lambda s: True)
    ok, s = run_scenario(_store, sc, out_dir=tmp_path)
    from agent.catalog import Catalog
    from agent.dialogue import CallSession
    from agent.nlg import TemplateResponder
    from agent.nlu import RuleNLU
    from agent.orders import OrderBook, Policy, StockLedger
    brief = dict(s.brief, retailer_id="R001")
    led = StockLedger(_store)
    cat = Catalog(_store)
    cs = CallSession("X", brief, _store, led, Policy(_store, led), OrderBook(tmp_path / "o"), cat,
                     RuleNLU(cat), TemplateResponder(), records_dir=tmp_path / "c")
    assert cs.start() == "" and cs.outcome == "skipped_dnc"
