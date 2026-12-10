"""P6 demo backend: wraps CallSession for the browser page (scripts/demo.py serves it).

Offline mode uses the rule-based NLU (no API calls, no cost). Live mode uses Sarvam
(HybridNLU) and, for the mic, Sarvam speech-to-text / text-to-speech.
"""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import itertools
import tempfile
import time
from pathlib import Path

from .catalog import Catalog
from .data import DataStore
from .dialogue import CallSession
from .harness import scenarios
from .metrics import Metrics
from .nlg import TemplateResponder
from .nlu import RuleNLU
from .orders import OrderBook, Policy, StockLedger
from .planner import make_brief, plan_calls

CHECK_ACTIONS = {"cap_offer": "Stock cap", "oos": "Out of stock, alternative offered",
                 "oos_none": "Out of stock", "confirm_outlier": "Unusual quantity, confirming",
                 "ask_unit": "Unknown unit, asking pieces", "ask_pack": "Pack unclear, asking",
                 "ask_qty": "Quantity unclear, asking", "discount": "Discount refused, logged",
                 "repeat_please": "Unclear speech, asked to repeat", "escalate": "Escalated",
                 "human": "Human requested", "complaint": "Complaint logged",
                 "cross_sell": "Cross-sell offered (1 max)", "readback": "Read-back",
                 "what_change": "Change after read-back"}


from .voice import speech_chunks  # noqa: E402


class DemoApp:
    def __init__(self, store: DataStore | None = None, voice=None, llm_nlu_factory=None):
        self.store = store or DataStore()
        self.plan = plan_calls(self.store)
        self.cat = Catalog(self.store)
        self.out = Path(tempfile.mkdtemp(prefix="demo_"))
        self.calls: dict[str, dict] = {}
        self.ids = itertools.count(1)
        self._voice = voice
        self._llm_nlu_factory = llm_nlu_factory
        self.scen = {s.sid: s for s in scenarios(self.store)}
        self.pool = ThreadPoolExecutor(max_workers=8)
        self.saved_carts: dict[str, dict] = {}        # dropped / silent calls: resume next time
        self.book = None
        self.speak_ahead = True                   # the page speaks replies by default
        self.ledger = StockLedger(self.store)

    # ------------------------------------------------------------------ lookups
    def retailers(self) -> list[dict]:
        return [{"rid": r.rid, "name": r.name, "city": r.city, "language": r.language,
                 "segment": r.segment, "dnc": r.dnc, "distributor": r.distributor,
                 "typical_order_value": r.typical_order_value, "window": r.window}
                for r in self.store.retailers.values()]

    def scenario_list(self) -> list[dict]:
        return [{"sid": s.sid, "name": s.name, "retailer": s.retailer, "lines": s.lines}
                for s in self.scen.values()]

    def voice(self, metrics):
        if self._voice is not None:
            return self._voice
        from .voice import SarvamVoice
        return SarvamVoice(metrics=metrics)

    # ------------------------------------------------------------------ calls
    def start(self, rid: str, mode: str = "offline", fresh_stock: bool = False) -> dict:
        if rid not in self.store.retailers:
            raise KeyError(f"unknown retailer {rid}")
        m = Metrics(f"demo_{rid}", self.store.cfg)
        if mode == "live":
            if self._llm_nlu_factory:
                nlu = self._llm_nlu_factory(m)
            else:
                from .llm import ChatClient, HybridNLU, LLMNLU
                nlu = HybridNLU(LLMNLU(ChatClient("sarvam", metrics=m, tag="nlu", live=True), self.store, m),
                                self.cat, m)
        else:
            nlu = RuleNLU(self.cat)
        cid = f"DEMO{next(self.ids):03d}"
        if self.book is None:
            self.book = OrderBook(self.out / "orders")
        ledger = StockLedger(self.store) if fresh_stock else self.ledger   # shared: stock goes down across calls, like one distributor
        brief = make_brief(self.store, self.plan, rid)
        s = CallSession(cid, brief, self.store, ledger, Policy(self.store, ledger),
                        self.book, self.cat, nlu, TemplateResponder(), m,
                        self.out / "calls", resume_cart=self.saved_carts.pop(rid, None))
        reply = s.start()
        self.calls[cid] = {"s": s, "m": m, "mode": mode, "turns": []}
        if not reply:                                   # DNC: never dialled
            s.transcript.append({"speaker": "system", "text": "Do-not-call retailer: call skipped (FR-04)."})
        v = self.view(cid)
        v["chunks"] = speech_chunks(reply) if reply else []
        self._prefetch(self.calls[cid], v["chunks"])
        return v

    def turn(self, cid: str, text: str, stt_confidence: float | None = None) -> dict:
        c = self.calls[cid]
        t0 = time.perf_counter()
        r = c["s"].turn(text, stt_confidence)
        c["turns"].append({"engine_ms": round((time.perf_counter() - t0) * 1000)})
        v = self.view(cid)
        v["reply"] = r["reply"]
        v["chunks"] = speech_chunks(r["reply"]) if r["reply"] else []
        self._prefetch(c, v["chunks"])
        return v

    def voice_turn(self, cid: str, audio: bytes, filename: str = "turn.webm") -> dict:
        c = self.calls[cid]
        s, vo = c["s"], self.voice(c["m"])
        t0 = time.perf_counter()
        stt = vo.transcribe(audio, s.language, filename=filename)
        t1 = time.perf_counter()
        if not (stt.text or "").strip():                         # nothing heard: say so, keep the turn
            v = self.view(cid)
            v.update(reply="", heard="", chunks=[], audio="",
                     notice="I didn't catch anything. Hold the mic a little longer and speak again.")
            return v
        r = s.turn(stt.text, stt.confidence)
        t2 = time.perf_counter()
        chunks = speech_chunks(r["reply"]) if r["reply"] else []
        # all pieces are synthesised in parallel now; the first is returned, the page collects
        # the rest from the cache through /api/speak while the first one plays
        futs = self._tts_ahead(c, vo, chunks, s.language)
        audio_out = futs[0].result() if futs else b""
        t3 = time.perf_counter()
        c["turns"].append({"stt_ms": round((t1 - t0) * 1000), "engine_ms": round((t2 - t1) * 1000),
                           "tts_ms": round((t3 - t2) * 1000), "e2e_ms": round((t3 - t0) * 1000)})
        v = self.view(cid)
        v.update(reply=r["reply"], heard=stt.text, chunks=chunks,
                 audio=base64.b64encode(audio_out).decode() if audio_out else "")
        return v

    def _remember(self, cid):
        s = self.calls[cid]["s"]
        if s.state == "closed" and s.outcome in ("dropped", "no_response", "time_limit"):
            carts = [r.get("cart") for r in s.rec.log["records"] if r["type"] == "callback" and r.get("cart")]
            if carts:
                self.saved_carts[s.ret.rid] = carts[-1]

    def silence(self, cid: str, seconds: float) -> dict:
        r = self.calls[cid]["s"].silence(seconds)
        self._remember(cid)
        v = self.view(cid)
        reply = (r or {}).get("reply", "")
        v["chunks"] = speech_chunks(reply) if reply else []
        self._prefetch(self.calls[cid], v["chunks"])
        return v

    def hangup(self, cid: str) -> dict:
        self.calls[cid]["s"].hangup()
        self._remember(cid)
        return self.view(cid)

    def reset_stock(self) -> dict:
        self.ledger = StockLedger(self.store)
        return {"ok": True}

    def _tts_ahead(self, c, vo, chunks, language):
        cache = c.setdefault("tts", {})
        futs = []
        for ch in chunks:
            if ch not in cache:
                cache[ch] = self.pool.submit(lambda t=ch: vo.synthesize(t, language)[0])
            futs.append(cache[ch])
        return futs

    def _prefetch(self, c, chunks):
        """Live mode with voice: start speech for every piece now, so playback starts sooner."""
        if c["mode"] == "live" and chunks and self.speak_ahead:
            try:
                self._tts_ahead(c, self.voice(c["m"]), chunks, c["s"].language)
            except RuntimeError:
                pass

    def speak(self, cid: str, text: str) -> dict:
        c = self.calls[cid]
        f = c.get("tts", {}).pop(text, None)
        if f is not None:                                # synthesised ahead during the turn
            t0 = time.perf_counter()
            return {"audio": base64.b64encode(f.result()).decode(),
                    "tts_ms": round((time.perf_counter() - t0) * 1000)}
        audio, ms = self.voice(c["m"]).synthesize(text, c["s"].language)
        return {"audio": base64.b64encode(audio).decode(), "tts_ms": round(ms)}

    def replay(self, sid: str) -> dict:
        """Run a scripted scenario offline (rule NLU, no API) and return every step."""
        sc = self.scen[sid]
        v = self.start(sc.retailer, "offline", fresh_stock=True)   # replays start from the snapshot
        cid = v["call_id"]
        s = self.calls[cid]["s"]
        lines = list(sc.lines)
        auto = {k: (list(x) if isinstance(x, list) else x) for k, x in sc.auto.items()}
        steps, i = [v], 0
        while s.state != "closed" and s.turns < 14:
            last = s.transcript[-1].get("action") if s.transcript else None
            a = auto.get(last)
            if a is not None and (not isinstance(a, list) or a):
                say = a.pop(0) if isinstance(a, list) else a
            elif lines:
                say = lines.pop(0)
            else:
                break
            steps.append(self.turn(cid, say, sc.stt.get(i)))
            i += 1
        ok = False
        try:
            ok = bool(sc.check(s))
        except Exception:                                # noqa: BLE001
            pass
        return {"call_id": cid, "scenario": sid, "name": sc.name, "pass": ok, "steps": steps}

    # ------------------------------------------------------------------ what the page shows
    def view(self, cid: str) -> dict:
        c = self.calls[cid]
        s, m = c["s"], c["m"]
        d = s.ret.distributor
        cart = [{"sku": k, "label": s.store.products[k].name + " " + s.store.products[k].pack,
                 "qty": q, "price": s.store.products[k].price,
                 "value": q * s.store.products[k].price,
                 "available": s.ledger.available(d, k, cid)} for k, q in s.cart.lines.items()]
        checks = [{"turn": i, "action": t["action"], "what": CHECK_ACTIONS[t["action"]]}
                  for i, t in enumerate(s.transcript) if t.get("action") in CHECK_ACTIONS]
        cost = m.cost_summary()
        return {
            "call_id": cid, "mode": c["mode"], "state": s.state, "outcome": s.outcome,
            "language": s.language, "pending": (s.pending or {}).get("type"),
            "transcript": [{"speaker": t["speaker"], "text": t["text"], "action": t.get("action")}
                           for t in s.transcript],
            "brief": s.brief, "cart": cart, "cart_total": s.cart.total(),
            "stock": {l["sku"]: s.ledger.available(d, l["sku"], cid) for l in s.brief["lines"]},
            "checks": checks,
            "cross_sell": {"attempts": s.xs_gate.attempts, "refused": s.xs_gate.refused,
                           "candidate": s.brief.get("cross_sell")},
            "records": s.rec.log["records"], "signals": sorted(s.signals_seen),
            "order": s.cart.committed,
            "latency": c["turns"][-1] if c["turns"] else {},
            "latency_summary": m.latency_summary(),
            "llm_outage": getattr(s.nlu, "last_error", None),
            "cost_inr": cost["total_inr"] if cost["total_inr"] is not None else 0.0,
        }
