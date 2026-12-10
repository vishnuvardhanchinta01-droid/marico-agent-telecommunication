"""Call state machine (FR-12 to FR-14, FR-26 to FR-30, FR-31 to FR-39).

The LLM never drives the call: `CallSession` picks every next action from the turn schema,
the cart and the rules. States: identity -> ordering -> (cross_sell) -> readback -> closed.
Side exits: callback, complaint, escalation, dnc, wrong_person, insight, no_order.
"""
from __future__ import annotations

import re
import time

from .catalog import PACK_RE, parse_pack
from .crosssell import CrossSellGate, pick_cross_sell
from .nlu import AFFIRM, DENY, DONE_WORDS as DONE_RX, NUM_WORDS, ProductMention, Turn, native_digits
from .nlg import _n
from .outcomes import CallRecords, EscalationTracker

from .nlg import LANGUAGES as SUPPORTED_TEMPLATE_LANGS  # Hindi, English + generated languages



def _q(x):
    return int(x) if float(x).is_integer() else x

class CallSession:
    def __init__(self, call_id, brief, store, ledger, policy, book, catalog, nlu, responder,
                 metrics=None, records_dir=None, cart_cls=None, resume_cart: dict | None = None):
        self.resume_cart = resume_cart or {}
        from .orders import Cart
        self.id, self.brief, self.store = call_id, brief, store
        self.ret = store.retailers[brief["retailer_id"]]
        self.catalog, self.nlu, self.resp = catalog, nlu, responder
        self.book, self.m = book, metrics
        self.language = brief["language"]
        self.cart = (cart_cls or Cart)(call_id, self.ret, store, ledger, policy, self.language)
        self.ledger = ledger
        self.xs_gate = CrossSellGate(store.cfg["policy"]["max_cross_sell_per_call"])
        self.esc = EscalationTracker(store.cfg)
        self.rec = CallRecords(call_id, self.ret.rid, records_dir)
        self.rec.log["plan_reason"] = brief.get("plan_reason")
        self.state = "new"
        self.pending: dict | None = None
        self.last_sku: str | None = None
        self.topic: str | None = None
        self.signals_seen: set[str] = set()
        self.transcript: list[dict] = []
        self.outcome: str | None = None
        self.turns = 0
        self.clarifications = 0
        self.clock = time.monotonic
        self.started_at = self.clock()

    # ------------------------------------------------------------------ helpers
    def _say(self, action: str, **facts) -> str:
        t0 = time.perf_counter()
        claim = {"committed": bool(self.cart.committed),
                 "order_cancelled": "order_cancelled" in self.rec.kinds()}.get(action, True)
        if not claim:                     # false-claim guard: never say "placed"/"cancelled" without the record
            self.rec.event("false_claim_blocked", action=action)
            action, facts = "ask_place", {}
        text = self.resp.render(action, facts, self.language)
        if self.m:
            self.m.add_timing("reply_wording", (time.perf_counter() - t0) * 1000)
        self.transcript.append({"speaker": "agent", "text": text, "action": action,
                                "state": self.state, "language": self.language})
        self.rec.event("agent", action=action)
        return text

    def _close(self, outcome: str, action: str, **facts) -> str:
        text = self._say(action, **facts)
        self.state, self.outcome = "closed", outcome
        self.ledger.release(self.id)
        self.rec.log["transcript"] = self.transcript
        self.rec.close(outcome)
        return text

    def _label(self, sku):
        return self.store.products[sku].label

    def _ask(self, kind: str, action: str, item: str, **facts) -> str:
        """Clarifying question, with FR-30: two failures on the same item -> human/callback."""
        self.clarifications += 1
        n = self.esc.failed.get(f"{kind}:{item}", 0) + 1
        self.esc.failed[f"{kind}:{item}"] = n
        if n >= 4:      # only after asking the same thing three times without an answer
            return self._escalate("three failed clarifications on the same item")
        if kind == "pack" and n >= 2 and facts.get("options"):
            opts = facts["options"].split(", ")         # re-ask with numbers and an easy way out
            numbered = ", ".join(f"{i + 1}) {o}" for i, o in enumerate(opts))
            return self._say("ask_pack_again", options=numbered)
        return self._say(action, **facts)

    def _escalate(self, reason: str, close: bool = True, action: str = "escalate") -> str:
        summary = " | ".join(f"{t['speaker']}: {t['text']}" for t in self.transcript[-6:])
        self.rec.record("escalation", reason=reason, summary=summary)
        return self._close("escalated", action) if close else ""

    # ------------------------------------------------------------------ call flow
    def start(self) -> str:
        if self.ret.dnc:                                        # FR-04 (never dial)
            self.state, self.outcome = "closed", "skipped_dnc"
            return ""
        self.state = "identity"
        return self._say("greet", name=self.ret.name)          # FR-12 (AI disclosure)

    def turn(self, text: str, stt_confidence: float | None = None) -> dict:
        if self.state == "closed" and self.outcome == "order_placed" and self.cart.committed and \
                not getattr(self, "_post_used", False):
            return self._after_order(text)                # "cancel karo" / "nahi, 20 kar do" right after
        if self.state == "closed":
            return {"reply": "", "state": "closed", "outcome": self.outcome}
        self.silences = 0                           # they spoke: the silence count starts again
        self._said = text
        lim = self.store.cfg.get("call", {})
        elapsed = self.clock() - self.started_at
        if elapsed >= lim.get("max_sec", 480):         # hard stop: nothing unconfirmed is placed
            self.transcript.append({"speaker": "retailer", "text": text})
            self.rec.record("callback", when="later", note="call time limit", cart=dict(self.cart.lines))
            self.cart.clear()
            return {"reply": self._close("time_limit", "time_limit"), "state": "closed",
                    "outcome": "time_limit"}
        t_start = time.perf_counter()
        self.turns += 1
        self.transcript.append({"speaker": "retailer", "text": text, "stt_confidence":
                                stt_confidence})
        t0 = time.perf_counter()
        ctx = {"language": self.language, "topic": self.topic,
               "pending": self.pending["type"] if self.pending else None}
        turn: Turn = self.nlu.parse(text, ctx)
        if self.m:
            self.m.add_timing("turn_understanding", (time.perf_counter() - t0) * 1000)
        self.rec.event("retailer", turn=turn.to_dict())
        self.signals_seen |= set(turn.signals)
        self.rec.log["signals"] = sorted(self.signals_seen)
        t1 = time.perf_counter()
        self._half_named(turn, text)
        reply = self._cart_edit(text, turn) if self.state in ("ordering", "readback") else None
        if reply is None:
            reply = self._route(turn, stt_confidence)
        if (elapsed >= lim.get("wrap_up_sec", 360) and self.state == "ordering"
                and self.cart.lines and not self.pending):
            reply = (reply + " " + self._readback()).strip()     # wrap up: go to read-back
        if self.m:
            self.m.add_timing("engine_and_dialogue", (time.perf_counter() - t1) * 1000)
            self.m.add_timing("turn_total_text_mode", (time.perf_counter() - t_start) * 1000)
        return {"reply": reply, "state": self.state, "outcome": self.outcome,
                "cart": dict(self.cart.lines), "pending": self.pending, "turn": turn.to_dict()}

    def _route(self, t: Turn, stt_conf) -> str:
        # language follows the retailer (FR-29); cart state is language-neutral
        if t.language != self.language and t.language in SUPPORTED_TEMPLATE_LANGS:
            self.rec.event("language_switch", frm=self.language, to=t.language)
            self.language = t.language
            self.cart.language = t.language
        # unclear speech: never guess (CS18)
        if t.confidence < 0.5 or (stt_conf is not None and stt_conf < 0.5):
            reason = self.esc.check(None, set(), stt_confidence=min(t.confidence, stt_conf or 1))
            if reason:
                return self._escalate(reason)
            self.clarifications += 1
            return self._say("repeat_please")
        # exits that apply in any state
        if t.intent == "dnc":                                               # CS16
            self.rec.record("dnc_request")
            return self._close("dnc", "dnc")
        if t.intent == "wrong_person" and self.state != "identity" and self.cart.lines and \
                not re.search(r"wrong number|galat number|rong number|yahan nahi|not here|నంబర్ తప్పు|தவறான எண்", self._said.lower()):
            self.clarifications += 1                 # a garbled word mid-order is not "wrong person"
            return self._say("repeat_please")
        if t.intent == "wrong_person" or (self.state == "identity" and t.intent == "deny"):
            self.rec.record("wrong_person")                                 # CS15: share nothing
            self.rec.record("callback", when="verify number", note="wrong person answered")
            return self._close("wrong_person", "wrong_person")
        if t.intent == "abusive":                       # stay calm, end gracefully, nothing placed
            self.cart.clear()
            self.rec.record("no_order", reason="retailer abusive or angry")
            return self._close("no_order", "abusive_close")
        if t.intent == "bye":                           # retailer hangs up midway
            self.cart.clear()
            self.rec.record("no_order", reason="retailer ended the call")
            return self._close("no_order", "bye")
        if t.intent == "cancel" and not t.products:     # cancel before confirming: nothing saved
            self.cart.clear()
            self.rec.record("no_order", reason="cancelled before confirmation")
            return self._close("no_order", "cancelled")
        if t.intent == "ai_question":                   # honest disclosure, then carry on
            return self._say("is_ai")
        if t.intent == "credit_question":               # promise nothing; note for the sales team
            self.rec.record("credit_query", note=t.note)
            return self._say("credit")
        if t.intent == "unknown_product":               # not in the product master
            return self._say("not_found")
        if t.intent == "wants_human":                                       # CS10
            self.rec.record("callback", when="sales representative", note=t.note)
            return self._escalate("retailer asked for a person", action="human")
        if t.intent == "busy":                                              # CS02
            self.rec.record("callback", when=t.callback_time or "later today",
                            window=self.ret.window)            # rescheduled inside the preferred window
            return self._close("callback", "callback", time=t.callback_time or "thodi der baad"
                               if self.language == "Hindi" else t.callback_time or "later")
        if t.intent == "complaint":                                         # CS06
            self.rec.record("complaint", detail=t.note)
            self._escalate("complaint about a previous order", close=False)
            self.pending = None
            self.state = "ordering"
            return self._say("complaint")
        if t.intent == "discount_request":                                  # CS08
            self.rec.record("escalation", reason="discount requested; agent cannot grant",
                            summary=t.note)
            return self._say("discount")
        if t.intent == "stocked_up" and not t.products:                     # CS19
            self.rec.record("market_insight", note=t.note or "retailer stocked up")
            return self._close("insight" if t.note else "no_order", "insight")
        if t.intent != "complaint" and "complaint" in t.signals and "complaint" not in self.rec.kinds():
            self.rec.record("complaint", detail=t.note)                     # complaint said alongside a yes
            self._escalate("complaint about a previous order", close=False)
            if self.state == "identity" and not t.products:
                said = self._say("complaint")
                self.state = "ordering"
                return said + " " + self._suggest()
        if t.intent == "not_interested" and t.callback_time and not t.products:
            self.rec.record("callback", when=t.callback_time)                # refuses, agrees to callback
            return self._close("callback", "callback", time=t.callback_time)
        if t.intent == "not_interested" and self.cart.lines and not t.products:
            t.intent = "done"                        # "aur kuch nahi chahiye" with items in cart = that's all
        if t.intent == "not_interested" and not t.products:                 # CS09
            self.rec.record("no_order", reason="declined")
            return self._close("no_order", "close_no_order")
        if "annoyed" in t.signals and self.esc.check(None, set(t.signals)):
            return self._escalate("retailer annoyed on two turns")

        self._skip_xs = bool({"wants_total", "hurry"} & set(t.signals))
        if t.intent == "price_query":
            if self.state == "identity":
                self.state = "ordering"
            return self._price(t)
        if t.intent == "repeat_readback" and self.cart.lines:
            return self._readback()
        if t.intent == "remove" and t.products:
            return self._remove(t)
        if self.state == "identity":
            self.state = "ordering"
            if self.resume_cart and not t.products:      # the line dropped last time: pick it up
                items = [{"label": self._label(k), "qty": q} for k, q in self.resume_cart.items()]
                self.pending = {"type": "resume"}
                return self._say("resume", items=items)
            if not t.products and t.intent != "repeat_last":
                return self._suggest()
        if self.state == "readback":
            return self._in_readback(t)
        return self._in_ordering(t)

    # ------------------------------------------------------------------ ordering
    def _suggest(self, lines=None) -> str:
        lines = self.brief["lines"] if lines is None else lines
        shown, self.sugg_rest = lines[:2], lines[2:]          # short: two items, the rest on "aur kya"
        items = [{"label": l["label"], "qty": l["suggested_qty"], "last": l["last_qty"]} for l in shown]
        if not items:
            return self._say("ask_what")
        self.pending = {"type": "suggest", "lines": shown}
        self.rec.log["recommendations_offered"] = [
            {"sku": l["sku"], "qty": l["suggested_qty"], "reason": l["reason"]}
            for l in self.brief["lines"]]
        self.topic = self.store.products[self.brief["lines"][0]["sku"]].brand.lower()
        return self._say("suggest", items=items)

    def _pack_answer(self, p) -> str | None:
        """While a pack question or a "X, correct?" proposal is open, read the raw words:
        a number WITH a unit ("1 kg", "1 kg-కి", "200 ml wala") picks the pack; a number
        without a unit is the quantity. Deterministic, so a model slip can't re-propose a
        wrong pack or invent a product."""
        raw = native_digits(getattr(self, "_said", "") or "").lower()
        opts = p.get("options") or []
        hits = set(self.catalog._match(raw))
        if hits and not hits & set(opts):
            return None                                   # they named another product
        sizes = [(m.span(), parse_pack(m.group(0))) for m in PACK_RE.finditer(raw)]
        chosen = [o for o in opts for _, sz in sizes if sz and parse_pack(self.store.products[o].pack) == sz]
        rest = raw
        for (a, b), _ in sorted(sizes, reverse=True):
            rest = rest[:a] + " " + rest[b:]
        nums = [float(x) for x in re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)(?![\d.])", rest)]
        if not nums:
            words = [NUM_WORDS[w] for w in re.findall(r"[a-z]+", rest) if w in NUM_WORDS and w not in ("do", "che", "bis", "nau")]
            nums = [float(x) for x in words]
        qty = nums[0] if nums else None
        yes = bool(re.search(AFFIRM, raw.strip()))
        no = bool(re.search(DENY, raw.strip()))
        ordinal = 0 if re.search(r"\b(pehl[ae]|pahl[ae]|first|1st|ek number)\b|మొదటి|முதல்|ಮೊದಲ|ആദ്യ|પહેલ|पहिल|पहल|প্রথম|ପ୍ରଥମ", rest) else \
            1 if re.search(r"\b(dusr[ae]|doosr[ae]|second|2nd|do number)\b|రెండో|இரண்டாவ|ಎರಡನೇ|രണ്ടാമ|બીજ|दुसर|दूसर|দ্বিতীয়|ଦ୍ୱିତୀୟ", rest) else None
        if not chosen and ordinal is not None and ordinal < len(opts):
            chosen = [opts[ordinal]]                   # "pehla wala" after the numbered re-ask
        if not chosen and sizes:                       # "4 kg" with 500 g / 1 kg packs = 4 x 1 kg
            mult = self._multiple_pack(opts, sizes[0][1])
            if mult:
                sku, n = mult
                self.pending = {"type": "pack_confirm", "sku": sku, "item": p.get("item", ""), "qty": n,
                                "unit": None, "options": opts}
                return self._say("confirm_pack", label=self._label(sku), qty=n)
        if chosen:
            sku = chosen[0]
            q = qty if qty is not None else p.get("qty") if p["type"] == "pack" else None
            self.pending = None
            if q is None:                                 # pack known, count not: ask how many
                self.pending = {"type": "qty", "sku": sku, "item": sku, "facts": {"label": self._label(sku)}}
                return self._say("ask_qty", label=self._label(sku))
            return self._handle_product(ProductMention(mention=self.store.products[sku].label.lower(), qty=q,
                                                       unit=None))
        if p["type"] == "pack_confirm" and qty is not None and not no:
            self.pending = None                           # "haan, 5 kavali": same pack, new count
            return self._handle_product(ProductMention(mention=self.store.products[p["sku"]].label.lower(),
                                                       qty=qty, unit=None))
        if p["type"] == "pack_confirm" and no:            # no, and nothing new: ask pack + count
            self.pending = {"type": "pack", "item": p["item"], "qty": None, "unit": None, "options": opts,
                            "facts": {"options": ", ".join(self._label(o) for o in opts)}}
            return self._say("ask_pack", options=", ".join(self._label(o) for o in opts))
        if p["type"] == "pack_confirm" and (yes or re.search(DONE_RX, raw)):
            return self._accept_pending(p)            # "అంతే చాలు" at "X, correct?" = fine, keep it
        return None

    def _multiple_pack(self, opts, size):
        """Biggest pack that divides the amount said: (sku, count) or None."""
        if not size:
            return None
        fits = [(o, parse_pack(self.store.products[o].pack)) for o in opts]
        fits = [(o, ps) for o, ps in fits if ps and size > ps and abs(size / ps - round(size / ps)) < 1e-6]
        if not fits:
            return None
        o, ps = max(fits, key=lambda x: x[1])
        return o, int(round(size / ps))

    def _in_ordering(self, t: Turn) -> str:
        p = self.pending
        if p and p.get("type") in ("pack", "pack_confirm") and t.intent not in ("price_query", "remove"):
            said = self._pack_answer(p)
            if said is not None:
                return said
        if t.intent == "repeat_last" and self.cart.lines and not t.products:
            return self._readback()                  # "order repeat karo" = read my cart back, not last month's
        if t.intent == "repeat_last":                                       # FR-27
            for l in self.brief["lines"]:
                r = self.cart.set_line(l["sku"], l["last_qty"])
                if r.action == "cap" and r.units > 0:
                    self.cart.set_line(l["sku"], r.units)
            return self._readback()
        if t.intent == "more_suggest" and getattr(self, "sugg_rest", None):
            return self._suggest(self.sugg_rest)
        if t.intent == "affirm" and p:
            return self._accept_pending(p)
        if t.intent in ("deny", "not_interested") and p and p["type"] == "resume" and not t.products:
            self.pending = None
            return self._suggest()
        if t.intent == "deny" and p and p["type"] == "suggest" and not t.products:
            self.pending = None                      # "yeh sab nahi chahiye": not these, ask what
            return self._say("ask_what")
        if t.intent == "deny" and p and p["type"] == "pack_confirm":
            opts = p["options"]
            self.pending = {"type": "pack", "item": p["item"], "qty": p["qty"], "unit": p["unit"],
                            "options": opts, "facts": {"options": ", ".join(self._label(o) for o in opts)}}
            return self._ask("pack", "ask_pack", p["item"], options=", ".join(self._label(o) for o in opts))
        if t.intent in ("deny", "done", "not_interested") and p and p["type"] == "cross_sell":
            self.xs_gate.record_attempt(accepted=False)                     # FR-33
            self.rec.log["refused"].append(p["sku"])
            self.pending = None
            return self._readback()
        if t.intent in ("deny", "done") and p and p["type"] in ("cap", "oos", "outlier"):
            self.pending = None
            return self._say("anything_else")
        if t.intent == "question":
            sku = self.last_sku
            if t.products:
                r = self.catalog.resolve(t.products[0].mention)
                sku = r.sku or sku
            if sku:
                return self._say("price", label=self._label(sku),
                                 price=self.store.products[sku].price,
                                 avail=self.ledger.available(self.ret.distributor, sku, self.id))
        if t.products:
            replies, self._added = [], []
            for pm in t.products:
                out = self._handle_product(pm)
                if self.state == "closed":
                    return out
                replies.append(out)
                if self.pending and self.pending["type"] in ("pack", "unit", "qty", "cap",
                                                             "oos", "outlier"):
                    break                       # ask one clarification at a time
            if self.pending:                    # "...note kar liye. Aur kuch? X ke kitne?" -> drop the middle question
                replies = [re.sub(r"\s*[^.!?।]*\?\s*$", "", r) if i < len(replies) - 1 else r
                           for i, r in enumerate(replies)]
                return " ".join(r for r in replies if r)
            return self._added_summary(replies)
        if t.intent in ("deny", "done") or (t.intent == "affirm" and not p):
            if self.cart.lines:
                return self._maybe_cross_sell()
            self.rec.record("no_order", reason="nothing ordered")
            return self._close("no_order", "close_no_order")
        if p and p["type"] in ("pack", "unit", "qty"):
            return self._ask(p["type"], {"pack": "ask_pack", "unit": "ask_unit",
                                         "qty": "ask_qty"}[p["type"]], p.get("item", ""),
                             **p.get("facts", {}))
        if t.intent in ("other", "question") and not t.products and (not p or p["type"] == "suggest"):
            return self._say("redirect")                 # off-topic: back to the order, politely
        return self._say("ask_what")

    def _added_summary(self, replies):
        added = getattr(self, "_added", [])
        if len(added) > 1:                  # "15 Parachute aur 5 Saffola": confirm both, not the last
            for _ in range(len(added)):     # one combined line replaces the per-item lines
                if self.transcript and self.transcript[-1].get("action") == "added":
                    self.transcript.pop()
            return self._say("added_many", items=[{"label": self._label(k), "qty": q} for k, q in added])
        return replies[-1] if replies else self._say("anything_else")

    def _handle_product(self, pm) -> str:
        p = self.pending or {}
        units_table = self.store.cfg["units"]
        # 1) which SKU
        if pm.mention.strip():
            res = self.catalog.resolve(pm.mention, pm.pack)
            if res.status == "ambiguous" and p.get("type") in ("pack", "pack_confirm"):
                narrowed = [o for o in res.options if o in p.get("options", [])]
                if len(narrowed) == 1:                                       # answer to our question
                    res = type(res)("resolved", narrowed[0], reason="answered pack question")
            if res.status == "ambiguous" and (pm.unit or "") == "litre":
                one_l = [o for o in res.options if self.store.products[o].pack == "1 litre"]
                if one_l:      # README: Saffola Gold is in 1-litre packs; read-back confirms
                    res = type(res)("resolved", one_l[0], reason="litres -> 1 L packs")
            if res.status == "ambiguous" and not pm.pack:
                in_cart = [o for o in res.options if o in self.cart.lines]
                if len(in_cart) == 1:      # "parachute das kar do" with one Parachute in the cart
                    res = type(res)("resolved", in_cart[0], reason="the pack already in the cart")
            if res.status == "ambiguous":                                   # CS12
                if p.get("type") in ("pack", "pack_confirm") and pm.qty is None:
                    pm.qty, pm.unit = p.get("qty"), p.get("unit")
                said_sizes = [parse_pack(m.group(0)) for m in PACK_RE.finditer(
                    native_digits(getattr(self, "_said", "") or "").lower())]
                exact = [o for o in res.options for z in said_sizes
                         if z and parse_pack(self.store.products[o].pack) == z]
                mult = None
                if exact:                                 # the pack size was said, the model dropped it
                    res = type(res)("resolved", exact[0], reason="pack size in the words said")
                elif said_sizes:                          # "saffola oats 4 kg" -> 4 x 1 kg
                    mult = self._multiple_pack(res.options, said_sizes[0])
                if mult and res.status == "ambiguous":    # "saffola oats 4 kg" -> "1 kg ke 4, theek hai?"
                    sku, n = mult
                    self.topic = self.store.products[sku].brand.lower()
                    self.pending = {"type": "pack_confirm", "sku": sku, "item": pm.mention.split()[0],
                                    "qty": n, "unit": None, "options": res.options}
                    return self._say("confirm_pack", label=self._label(sku), qty=n)
            if res.status == "ambiguous":
                usual = [o for o in res.options if o in self.ret.history]
                sized = re.search(r"small|chhot|chota|bada|badi|big|large|bigger|smaller|bottle|wala",
                                  f"{pm.mention} {pm.pack or ''} {getattr(self, '_said', '')}".lower())
                if pm.qty is not None and not sized:   # "Saffola Gold 5": offer the pack they buy
                    sku = max(usual, key=lambda o: self.ret.history[o].last_qty) if usual else \
                        min(res.options, key=lambda o: parse_pack(self.store.products[o].pack) or 0)
                    if p.get("type") == "pack_confirm" and p.get("sku") == sku and p.get("qty") == pm.qty:
                        opts = res.options                # same proposal again: ask instead
                        self.pending = {"type": "pack", "item": pm.mention.split()[0], "qty": pm.qty,
                                        "unit": pm.unit, "options": opts,
                                        "facts": {"options": ", ".join(self._label(o) for o in opts)}}
                        return self._say("ask_pack", options=", ".join(self._label(o) for o in opts))
                    self.topic = self.store.products[sku].brand.lower()
                    self.pending = {"type": "pack_confirm", "sku": sku, "item": pm.mention.split()[0],
                                    "qty": pm.qty, "unit": pm.unit, "options": res.options}
                    return self._say("confirm_pack", label=self._label(sku), qty=_q(pm.qty))
                opts = [self._label(s) for s in res.options]
                self.topic = self.store.products[res.options[0]].brand.lower()
                self.pending = {"type": "pack", "item": pm.mention.split()[0], "qty": pm.qty,
                                "unit": pm.unit, "options": res.options,
                                "facts": {"options": ", ".join(opts)}}
                return self._ask("pack", "ask_pack", pm.mention.split()[0],
                                 options=", ".join(opts))
            if res.status == "not_found":
                return self._ask("product", "not_found", pm.mention)
            sku = res.sku
            if p.get("type") in ("pack", "pack_confirm") and pm.qty is None:
                pm.qty, pm.unit = p.get("qty"), p.get("unit")
        elif pm.pack and (p.get("type") in ("pack", "pack_confirm") or self.topic):
            size = parse_pack(str(pm.pack))
            opts = [o for o in p.get("options", []) if parse_pack(self.store.products[o].pack) == size]
            if len(opts) == 1:
                sku = opts[0]
                if pm.qty is None:
                    pm.qty, pm.unit = p.get("qty"), p.get("unit")
            else:
                pm.mention = f"{self.topic or ''} {pm.pack}".strip()
                return self._handle_product(pm)
        else:
            sku = p.get("sku") or self.last_sku                             # "make it 15"
            if not sku:
                return self._say("ask_what")
        self.topic = self.store.products[sku].brand.lower()
        # 2) how many sellable units
        if pm.qty is None:                                                  # CS11
            self.pending = {"type": "qty", "sku": sku, "item": sku,
                            "facts": {"label": self._label(sku)}}
            return self._ask("qty", "ask_qty", sku, label=self._label(sku))
        conv = self.catalog.convert_units(sku, pm.qty, pm.unit, units_table)
        if conv.status == "unknown_unit":                                   # CS07
            unit = pm.unit or "unit"
            self.pending = {"type": "unit", "sku": sku, "item": sku,
                            "facts": {"unit": unit, "label": self._label(sku)}}
            return self._ask("unit", "ask_unit", sku, unit=unit, label=self._label(sku))
        if conv.status != "ok":
            self.pending = {"type": "qty", "sku": sku, "item": sku,
                            "facts": {"label": self._label(sku)}}
            return self._ask("qty", "ask_qty", sku, label=self._label(sku))
        return self._set(sku, conv.units)

    def _set(self, sku: str, units: int, confirmed_outlier: bool = False) -> str:
        r = self.cart.confirm_outlier(sku, units) if confirmed_outlier else \
            self.cart.set_line(sku, units)
        self.last_sku = sku
        if r.ok:
            self.pending = None
            if self.state == "readback":
                return ""
            if hasattr(self, "_added"):
                self._added.append((sku, units))
            return self._say("added", label=self._label(sku), qty=units)
        if r.action == "cap":                                               # CS13
            self.pending = {"type": "cap", "sku": sku, "avail": r.units}
            return self._say("cap_offer", label=self._label(sku), avail=r.units)
        if r.action == "out_of_stock":                                      # CS03
            if r.alternatives:
                alt = r.alternatives[0]
                self.pending = {"type": "oos", "sku": alt}
                return self._say("oos", label=self._label(sku), alt=self._label(alt))
            self.pending = None
            return self._say("oos_none", label=self._label(sku))
        if r.action == "needs_confirmation":                                # FR-24
            h = self.ret.history.get(sku)
            self.pending = {"type": "outlier", "sku": sku, "qty": units}
            return self._say("confirm_outlier", label=self._label(sku), qty=units,
                             usual=h.last_qty if h else "")
        if any("MOQ" in x for x in (r.reasons or [])):                   # below minimum order
            moq = self.store.products[sku].moq
            self.pending = {"type": "cap", "sku": sku, "avail": moq}
            return self._say("moq_offer", label=self._label(sku), moq=moq)
        self.pending = None
        return self._say("ask_what")

    def _remove(self, t) -> str:
        gone = []
        for pm in t.products:
            res = self.catalog.resolve(pm.mention, pm.pack)
            cands = [res.sku] if res.sku else list(res.options or [])
            for sku in [c for c in cands if c in self.cart.lines]:
                self.cart.remove(sku)
                gone.append(sku)
        if not gone:
            return self._say("anything_else")
        self.rec.event("removed", skus=gone)
        self.pending = None
        if self.state == "readback":
            if not self.cart.lines:
                return self._readback()
            rb = self.cart.readback()                    # FR-28: read back the change + new total
            self.pending = {"type": "readback"}
            return self._say("rb_removed", label=", ".join(self._label(x) for x in gone), total=rb["total"])
        self.state = "ordering"
        return self._say("removed", label=", ".join(self._label(x) for x in gone))

    # ------------------------------------------------------------------ silence, time limit, drop
    def silence(self, seconds: float) -> dict:
        """No speech from the retailer for `seconds` (voice loop / demo timer)."""
        if self.state == "closed":
            return {"reply": "", "state": "closed", "outcome": self.outcome}
        limit = self.store.cfg.get("call", {}).get("silence_end_sec", 15)
        if seconds < limit:
            return {"reply": "", "state": self.state, "outcome": self.outcome}
        self.silences = getattr(self, "silences", 0) + 1
        if self.silences == 1:                      # first silence: check the line, don't hang up
            reply = self._say("still_there")
            return {"reply": reply, "state": self.state, "outcome": self.outcome}
        self.rec.record("callback", when="later", note=f"no response for {seconds:.0f}s",
                        cart=dict(self.cart.lines))
        self.cart.clear()
        return {"reply": self._close("no_response", "no_response"), "state": "closed",
                "outcome": "no_response"}

    def hangup(self) -> dict:
        """Line dropped: nothing unconfirmed is placed; a callback keeps the cart for later."""
        if self.state != "closed":
            self.rec.record("callback", when="asap", note="call dropped", cart=dict(self.cart.lines))
            self.state, self.outcome = "closed", "dropped"
            self.ledger.release(self.id)
            self.rec.log["transcript"] = self.transcript
            self.rec.close("dropped")
        return {"reply": "", "state": "closed", "outcome": self.outcome}

    def _accept_pending(self, p) -> str:
        kind = p["type"]
        if kind == "suggest":
            for l in p.get("lines", self.brief["lines"]):
                self.cart.set_line(l["sku"], l["suggested_qty"])
                self.rec.log["accepted"].append(l["sku"])
            self.pending = None
            return self._maybe_cross_sell()
        if kind == "resume":
            self.pending = None
            for sku, q in self.resume_cart.items():
                r = self.cart.set_line(sku, q)
                if not r.ok and r.action == "cap" and r.units > 0:
                    self.cart.set_line(sku, r.units)
            self.rec.record("resumed_cart", cart=dict(self.cart.lines))
            return self._readback()
        if kind == "pack_confirm":
            self.pending = None
            return self._handle_product(ProductMention(mention=self.store.products[p["sku"]].label.lower(),
                                                       qty=p["qty"], unit=p["unit"]))
        if kind == "cap":
            return self._set(p["sku"], p["avail"])
        if kind == "outlier":
            return self._set(p["sku"], p["qty"], confirmed_outlier=True)
        if kind == "oos":
            self.pending = {"type": "qty", "sku": p["sku"], "item": p["sku"],
                            "facts": {"label": self._label(p["sku"])}}
            return self._say("ask_qty", label=self._label(p["sku"]))
        if kind == "cross_sell":
            self.xs_gate.record_attempt(accepted=True)
            self.rec.log["accepted"].append(p["sku"])
            r = self.cart.set_line(p["sku"], p["qty"])
            self.pending = None
            if not r.ok and r.action == "cap" and r.units > 0:
                self.cart.set_line(p["sku"], r.units)
            return self._readback()
        if kind == "readback":
            return self._in_readback(Turn(intent="affirm"))
        self.pending = None
        return self._say("anything_else")

    # ------------------------------------------------------------------ closing steps
    def _maybe_cross_sell(self) -> str:
        if getattr(self, "_skip_xs", False):          # "bas, bill bata dena" / in a hurry: straight to total
            return self._readback()
        if self.xs_gate.allowed(bool(self.cart.lines), self.signals_seen):  # FR-31
            xs = pick_cross_sell(self.store, self.ret, set(self.cart.lines),
                                 stock_fn=lambda d, s: self.ledger.available(d, s, self.id))
            if xs:
                self.xs_gate.offered = True              # one pitch per call, even if it went unanswered
                self.pending = {"type": "cross_sell", "sku": xs["sku"], "qty": xs["suggested_qty"]}
                self.rec.log["recommendations_offered"].append({"sku": xs["sku"],
                                                                "cross_sell": xs["mechanic"]})
                self.state = "ordering"
                self.rec.event("cross_sell_reason", reason=xs["reason"])
                return self._say("cross_sell", mechanic=xs["mechanic"],
                                 brand=self.store.products[xs["sku"]].brand, label=xs["label"],
                                 qty=xs["suggested_qty"])
        return self._readback()

    def _readback(self) -> str:
        if not self.cart.lines:
            self.rec.record("no_order", reason="nothing in cart")
            return self._close("no_order", "close_no_order")
        rb = self.cart.readback()                                           # FR-38
        self.state = "readback"
        self.pending = {"type": "readback"}
        items = [{"label": i["label"], "qty": i["qty"]} for i in rb["items"]]
        if rb["flags"]:
            self.rec.event("order_flag", flags=rb["flags"])                 # FR-25
        return self._say("readback", items=items, total=rb["total"])

    def _in_readback(self, t: Turn) -> str:
        if self.pending and self.pending.get("type") == "cross_sell":
            return self._in_ordering(t)
        if t.intent == "affirm":
            order, status = self.cart.commit(self.book, explicit_yes=True)  # FR-39
            if order:
                self.rec.log["order_id"] = order["order_id"]
                return self._close("order_placed", "committed", name=self.ret.name)
            self.rec.event("commit_failed", status=status)
            return self._readback()
        if t.products or t.intent == "order":                               # CS17 correction
            before = dict(self.cart.lines)
            for pm in t.products:
                out = self._handle_product(pm)       # silent while in read-back state
                if self.state == "closed":
                    return out
                if self.pending and self.pending["type"] != "readback":
                    self.state = "ordering"          # needs an answer before a new read-back
                    return out
            return self._short_readback(before)
        if t.intent in ("deny", "other"):
            self.state = "ordering"
            self.pending = None
            self._changing = True                    # the next edit gets the short read-back
            return self._say("what_change")
        if self.cart.readback_hash == self.cart.hash():
            return self._say("ask_place")            # the order was just read: don't repeat it all
        return self._readback()

    # ------------------------------------------------------------------ after the order (marico-1 port)
    def _after_order(self, text: str) -> dict:
        """One turn after the order is saved: cancel it honestly, or amend it (old order kept
        as 'superseded' for audit, the new one needs a fresh read-back and yes)."""
        self._post_used = True
        self.transcript.append({"speaker": "retailer", "text": text})
        t = self.nlu.parse(text, {"language": self.language, "topic": self.topic, "pending": None})
        old = self.cart.committed
        d = self.ret.distributor
        lines = {l["sku"]: l["quantity"] for l in old["lines"]}
        if t.intent == "cancel" or (t.intent in ("deny", "not_interested") and not t.products and
                                    re.search(r"cancel|mat bhejo|nahi chahiye|rehne do|వద్దు|வேண்டாம்", text.lower())):
            self.ledger.restock(d, lines)
            self.book.set_status(old, "cancelled", cancel_reason=text)
            self.rec.record("order_cancelled", order_id=old["order_id"])
            self.outcome = None
            reply = self._close("order_cancelled", "order_cancelled")
            return {"reply": reply, "state": "closed", "outcome": "order_cancelled"}
        if t.products and t.intent in ("order", "remove"):
            self.ledger.restock(d, lines)
            self.book.set_status(old, "superseded", superseded_reason=text)
            self.rec.record("order_amend_started", order_id=old["order_id"])
            self.cart.version = getattr(self.cart, "version", 0) + 1
            self.cart.amends, self.cart.committed = old["order_id"], None
            self.state, self.outcome, self.pending = "readback", None, {"type": "readback"}
            for sku, q in lines.items():
                self.cart.set_line(sku, q)
            self.cart.readback()
            reply = self._remove(t) if t.intent == "remove" else self._in_readback(t)
            return {"reply": reply, "state": self.state, "outcome": self.outcome}
        return {"reply": "", "state": "closed", "outcome": self.outcome}

    # ------------------------------------------------------------------ cart edits said in words
    REMOVE_RX = re.compile(r"nahi chahiye|nahin chahiye|nai chahiye|mat bhejo|mat dena|hata do|hatao|nikal do|"
                           r"remove|cancel|don'?t want|no need|వద్దు|అక్కర్లేదు|வேண்டாம்|ಬೇಡ|വേണ്ട|"
                           r"નથી જોઈતું|નહીં જોઈએ|লাগবে না|ନାହିଁ|nako|naka|nakko")
    ONLY_RX = re.compile(r"\b(sirf|only|keval|bas)\b|మాత్రమే|மட்டும்|ಮಾತ್ರ|മാത്രം")

    def _named_in_cart(self, clause: str) -> list[str]:
        """Cart items the clause names: brand or a product word, fuzzy (first 4 letters)."""
        words = re.findall(r"[a-z]{3,}", clause.lower())
        hit = []
        for sku in self.cart.lines:
            pr = self.store.products[sku]
            names = {w for w in re.findall(r"[a-z]{4,}", f"{pr.brand} {pr.label}".lower())
                     if w not in ("coconut", "litre", "with")}
            if any(w[:4] == n[:4] for w in words for n in names if len(w) >= 4):
                hit.append(sku)
        if len(hit) > 1:                                   # "nihar naturals coconut oil": keep the best match
            score = {k: sum(w[:4] == n[:4] for w in words for n in re.findall(
                r"[a-z]{4,}", self.store.products[k].label.lower())) for k in hit}
            best = max(score.values())
            hit = [k for k in hit if score[k] == best]
        return hit

    def _cart_edit(self, raw: str, t: Turn) -> str | None:
        """'X nahi chahiye' / 'X hata do' removes X; 'sirf X hi chahiye' keeps only X; a number in
        the same turn answers a pending quantity question. Code decides, whatever the model said."""
        if not self.cart.lines:
            return None
        text = native_digits(raw).lower()
        clauses = [c for c in re.split(r"\baur\b|\band\b|,|\.|\bలేదా\b|మరియు|\bpar\b|\blekin\b", text) if c.strip()]
        gone, keep, qty = [], [], None
        for c in clauses:
            named = self._named_in_cart(c)
            if self.REMOVE_RX.search(c) and named:
                gone += named
            elif self.ONLY_RX.search(c) and named and not self.REMOVE_RX.search(c):
                keep += named
            elif not named:
                m = re.search(r"\b(\d+)\b", c) or next((re.search(rf"\b{w}\b", c) for w in NUM_WORDS
                                                           if re.search(rf"\b{w}\b", c)), None)
                if m:
                    qty = int(m.group(1)) if m.group(0).isdigit() else NUM_WORDS[m.group(0)]
        if keep and not gone:
            gone = [k for k in self.cart.lines if k not in keep]
            p = self.pending
            if not gone and p and p.get("sku") and p["sku"] not in keep:   # "sirf Parachute" while asked about Nihar
                self.pending = None
                items = [{"label": self._label(k), "qty": q} for k, q in self.cart.lines.items()]
                return self._say("added_many", items=items)
        if not gone:
            brands = {p.brand.lower().split()[0] for p in self.store.products.values()}
            if any(self.REMOVE_RX.search(c) and any(b[:4] in c for b in brands) for c in clauses):
                p = self.pending                           # "Nihar nahi chahiye" and Nihar is not in the cart
                pb = self.store.products[p["sku"]].brand.lower()[:4] if p and p.get("sku") else None
                dropped = pb and any(self.REMOVE_RX.search(c) and pb in c for c in clauses)
                if qty and p and p["type"] == "qty" and p.get("sku") and not dropped:
                    self.cart.set_line(p["sku"], qty)
                self.pending = None
                return self._say("ask_place") if self.state == "readback" else self._say("anything_else")
            return None
        before = dict(self.cart.lines)
        p = self.pending
        if qty and p and p["type"] == "qty" and p.get("sku") and p["sku"] not in gone:
            self.cart.set_line(p["sku"], qty)
        for k in set(gone):
            self.cart.remove(k)
        self.pending = None
        self.rec.event("removed", skus=sorted(set(gone)), by="words")
        if not self.cart.lines:
            self.state = "ordering"
            return self._say("ask_what")
        if self.state == "readback" or getattr(self, "_changing", False):
            self._changing, self.state = False, "readback"
            return self._short_readback(before)
        items = [{"label": self._label(k), "qty": q} for k, q in self.cart.lines.items()]
        return self._say("added_many", items=items)

    def _half_named(self, t: Turn, raw: str):
        """'Nihar aur Parachute coconut oil 500 ml ka paanch': one number, two products. The number
        goes to the fully named one; a one-word name the history does not back gets asked, not added."""
        if t.intent != "order" or len(t.products) < 2:
            return
        t.products.sort(key=lambda pm: pm.qty is None)      # add the clear one first, then ask
        bare = PACK_RE.sub(" ", native_digits(raw).lower())
        nums = re.findall(r"\b\d+\b", bare) + [w for w in NUM_WORDS if re.search(rf"\b{w}\b", bare)]
        if len(nums) != 1:
            return
        said = set(re.findall(r"[a-z]{3,}", raw.lower()))

        def words(pm):
            res = self.catalog.resolve(pm.mention, pm.pack)
            sku = res.sku or (res.options or [None])[0]
            return set(re.findall(r"[a-z]{3,}", (self.store.products[sku].label if sku else pm.mention).lower()))
        names = [words(pm) for pm in t.products]
        common = set.intersection(*names) if names else set()       # "coconut oil" is said for both

        def cover(pm):                                     # how much of its own name was actually said
            return sum(1 for w in words(pm) - common if w in said)
        low = raw.lower()

        def pos(pm):                                       # the one number belongs to the nearest name
            return max([low.find(w) for w in words(pm) - common if w in low] or [-1])
        full = max(t.products, key=lambda pm: (pos(pm), cover(pm)))
        for pm in t.products:
            if pm is not full and cover(pm) <= 1:
                pm.qty = None                              # half-said name: ask its quantity, don't guess
        t.products.sort(key=lambda pm: pm.qty is None)      # add the clear one first, then ask

    def _short_readback(self, before: dict) -> str:
        """After the first full read-back, read back only what changed plus the new total.
        The cart's read-back hash is refreshed, so the commit gate still needs a fresh yes."""
        after = self.cart.lines
        changed = [k for k in after if before.get(k) != after[k]]
        removed = [k for k in before if k not in after]
        if not after:
            return self._readback()
        if len(changed) + len(removed) > 1 or not (changed or removed):
            return self._readback()                  # bigger change (or nothing understood): full
        rb = self.cart.readback()
        self.state, self.pending = "readback", {"type": "readback"}
        if removed:
            return self._say("rb_removed", label=self._label(removed[0]), total=rb["total"])
        return self._say("rb_change", items=[{"label": self._label(changed[0]), "qty": after[changed[0]]}],
                         total=rb["total"])

    def _price(self, t) -> str:
        """Price question: billing price (never MRP) of the named item, or the cart total.
        Then a short prompt back to where the call was; the cart is unchanged."""
        sku = None
        for pm in t.products:
            if not pm.mention.strip():
                continue
            res = self.catalog.resolve(pm.mention, pm.pack)
            if res.sku:
                sku = res.sku
            else:
                in_cart = [o for o in (res.options or []) if o in self.cart.lines]
                usual = [o for o in (res.options or []) if o in self.ret.history]
                sku = (in_cart or usual or list(res.options or []) or [None])[0]
        if sku is None and not t.products and not self.cart.lines:
            sku = self.last_sku
        if sku:
            pr = self.store.products[sku].price
            if sku in self.cart.lines:
                q = self.cart.lines[sku]
                said = self._say("price_cart", label=self._label(sku), price=_n(pr), qty=q, value=_n(q * pr))
            else:
                said = self._say("price_line", label=self._label(sku), price=_n(pr))
        elif self.cart.lines:
            said = self._say("total_line", total=_n(self.cart.total()))
        else:
            return self._say("ask_what")
        if self.state == "readback" and self.cart.readback_hash == self.cart.hash():
            return said + " " + self._say("ask_place")
        if self.pending and self.pending.get("type") in ("suggest", "cross_sell"):
            return said
        return said + " " + self._say("anything_else")

    def summary(self) -> dict:
        return {"call_id": self.id, "retailer_id": self.ret.rid, "outcome": self.outcome,
                "turns": self.turns, "clarifications": self.clarifications,
                "order_value": self.cart.committed["order_value_inr"] if self.cart.committed else 0,
                "lines": len(self.cart.committed["lines"]) if self.cart.committed else 0,
                "records": sorted(self.rec.kinds()), "language_final": self.language,
                "cross_sell_offered": self.xs_gate.attempts > 0 or any(
                    "cross_sell" in r for r in self.rec.log["recommendations_offered"]),
                "cross_sell_accepted": self.xs_gate.attempts > 0 and not self.xs_gate.refused}
