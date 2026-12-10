"""Text-mode call with the agent (demo fallback, FR-46).

  python scripts/chat.py --retailer R003                 # rule-based stand-in, no key needed
  python scripts/chat.py --retailer R003 --llm sarvam    # LLM understanding + wording
Type the retailer's lines; Ctrl-C to quit. The order JSON is printed at the end.
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.catalog import Catalog  # noqa: E402
from agent.data import DataStore  # noqa: E402
from agent.dialogue import CallSession  # noqa: E402
from agent.nlg import TemplateResponder  # noqa: E402
from agent.nlu import RuleNLU  # noqa: E402
from agent.orders import OrderBook, Policy, StockLedger  # noqa: E402
from agent.planner import make_brief, plan_calls  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--retailer", default="R003")
    ap.add_argument("--llm", default=None, choices=[None, "sarvam", "groq"])
    a = ap.parse_args()
    store = DataStore()
    plan = plan_calls(store)
    if a.retailer not in plan.eligible:
        print(f"{a.retailer} is not callable: {plan.excluded.get(a.retailer)}")
        return
    brief = make_brief(store, plan, a.retailer)
    cat, ledger = Catalog(store), StockLedger(store)
    nlu, resp = RuleNLU(cat), TemplateResponder()
    if a.llm:
        from agent.llm import ChatClient, LLMNLU, LLMResponder
        nlu = LLMNLU(ChatClient(a.llm, tag="nlu"), store)
        resp = LLMResponder(ChatClient(a.llm, tag="nlg"))
    out = ROOT / "outputs"
    s = CallSession("CHAT-" + a.retailer, brief, store, ledger, Policy(store, ledger),
                    OrderBook(out / "orders"), cat, nlu, resp, records_dir=out / "calls")
    print("BRIEF:", json.dumps({k: brief[k] for k in ("retailer_name", "language", "basket_value",
                                                      "typical_order_value")}, ensure_ascii=False))
    print("AGENT:", s.start())
    try:
        while s.state != "closed":
            r = s.turn(input("YOU:   "))
            print("AGENT:", r["reply"], f"   [state={r['state']} cart={r['cart']}]")
    except (KeyboardInterrupt, EOFError):
        pass
    print("\nOUTCOME:", s.outcome)
    if s.cart.committed:
        print(json.dumps(s.cart.committed, indent=2))


if __name__ == "__main__":
    main()
