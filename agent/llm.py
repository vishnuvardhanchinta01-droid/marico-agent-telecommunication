"""LLM layer: one OpenAI-compatible client for Sarvam and Groq, plus
  - LLMNLU:       utterance -> Turn schema (FR-15..17), retry once, then ask to repeat
  - LLMResponder: action + facts -> one short reply; output check, template fallback
  - RetailerSim:  plays a retailer persona for the P4 harness (never decides pass/fail)
No SDK needed (urllib only). Keys come from .env or the environment.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request

from . import http_pool
from pathlib import Path

from .nlg import TemplateResponder, check_reply
from .nlu import INTENTS, SIGNALS, NLU, ProductMention, RuleNLU, Turn, detect_language

ROOT = Path(__file__).resolve().parents[1]

PROVIDERS = {
    "sarvam": {"url": "https://api.sarvam.ai/v1/chat/completions", "key": "SARVAM_API_KEY",
               "header": lambda k: {"api-subscription-key": k}, "model": "sarvam-105b"},
    "sarvam_gemma": {"url": "https://api.sarvam.ai/v2/chat/completions", "key": "SARVAM_API_KEY",
                     "header": lambda k: {"api-subscription-key": k}, "model": "gemma4"},
    "groq": {"url": "https://api.groq.com/openai/v1/chat/completions", "key": "GROQ_API_KEY",
             "header": lambda k: {"Authorization": f"Bearer {k}"}, "model": "openai/gpt-oss-20b"},
}


def load_env():
    for p in (ROOT / ".env", Path.home() / ".marico.env"):
        if p.exists():
            for line in p.read_text().splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    k, v = line.strip().split("=", 1)
                    os.environ.setdefault(k, v)


class ChatClient:
    def __init__(self, provider: str, model: str | None = None, metrics=None, tag: str = "llm",
                 live: bool = False):
        # live calls: a person is waiting, so fail fast to the rule fallback instead of
        # backing off for 14 s; batch runs keep the patient retries
        self.timeout, self.retries, self.backoff = (8, 1, 0.3) if live else (60, 3, 2)
        load_env()
        cfg = PROVIDERS[provider]
        key = os.environ.get(cfg["key"])
        if not key:
            raise RuntimeError(f"{cfg['key']} not set (.env or environment)")
        self.provider, self.url, self.model = provider, cfg["url"], model or cfg["model"]
        self.headers = {**cfg["header"](key), "Content-Type": "application/json",
                        "User-Agent": "marico-telecalling-prototype"}
        self.m, self.tag = metrics, tag
        # gemma4 spends the whole budget on hidden reasoning when reasoning_effort is sent
        self.extra = {} if provider == "sarvam_gemma" else {"reasoning_effort": "low"}

    def chat(self, messages, max_tokens=300, temperature=0.2, json_mode=False):
        if self.provider == "sarvam":          # reasoning model: hidden thinking needs room
            max_tokens += 1024
        body = {"model": self.model, "messages": messages, "max_tokens": max_tokens,
                "temperature": temperature, **self.extra}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        for attempt in range(4):
            t0 = time.perf_counter()
            try:
                data = json.loads(http_pool.post(self.url, json.dumps(body).encode(), self.headers,
                                                 timeout=self.timeout))
                ms = (time.perf_counter() - t0) * 1000
                break
            except urllib.error.HTTPError as e:
                msg = e.read().decode()[:300]
                if e.code == 400 and ("reasoning" in msg or "response_format" in msg) and \
                        (self.extra or json_mode):
                    self.extra, json_mode = {}, False          # provider rejects an option
                    body.pop("reasoning_effort", None)
                    body.pop("response_format", None)
                    continue
                if e.code in (429, 500, 502, 503) and attempt < self.retries:
                    time.sleep(self.backoff * 2 ** attempt)
                    continue
                raise RuntimeError(f"{self.provider} HTTP {e.code}: {msg}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if attempt < self.retries:
                    time.sleep(self.backoff * 2 ** attempt)
                    continue
                raise RuntimeError(f"{self.provider} network error: {e}") from None
        msg = data["choices"][0]["message"]
        text = (msg.get("content") or "").strip()
        u = data.get("usage", {})
        if self.m:
            self.m.add_timing(f"{self.tag}_{self.provider}", ms)
            if self.provider.startswith("sarvam"):   # priced; Groq free tier = Rs 0
                self.m.add_usage("llm_per_1k_input_tokens", u.get("prompt_tokens", 0))
                self.m.add_usage("llm_per_1k_output_tokens", u.get("completion_tokens", 0))
            self.m.values.setdefault(f"tokens_{self.tag}_{self.provider}", {"in": 0, "out": 0})
            t = self.m.values[f"tokens_{self.tag}_{self.provider}"]
            t["in"] += u.get("prompt_tokens", 0)
            t["out"] += u.get("completion_tokens", 0)
        return text, u, ms


class FallbackChat:
    """Primary provider first; on a rate limit / outage, switch to the backup for the rest of
    the run (Groq free tier runs out after ~200K tokens a day)."""

    def __init__(self, primary: ChatClient, backup: ChatClient | None):
        self.primary, self.backup, self.active = primary, backup, primary
        self.provider = primary.provider

    def chat(self, *a, **k):
        try:
            return self.active.chat(*a, **k)
        except RuntimeError as e:
            if self.backup is None or self.active is self.backup:
                raise
            if self.active.m:
                self.active.m.note(f"switched {self.primary.provider} -> {self.backup.provider}: {str(e)[:80]}")
            self.active = self.backup
            self.provider = self.backup.provider
            return self.active.chat(*a, **k)


def _clean(v):
    return None if v is None or str(v).strip().lower() in ("", "null", "none", "n/a") else v


def _json(text: str) -> dict:
    text = re.sub(r"^```(json)?|```$", "", text.strip(), flags=re.M).strip()
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0) if m else text)


# ------------------------------------------------------------------ understanding
NLU_SYSTEM = """You convert ONE utterance from an Indian kirana retailer (talking to a Marico
sales agent on the phone) into JSON. It may be Hindi in Roman script mixed with English, or
any Indian language (Tamil, Telugu, Gujarati, Marathi, Kannada, Malayalam, Bengali, Odia,
Assamese) in its own script. Understand it the same way whatever the language.
Return ONLY this JSON object:
{"intent": one of %s,
 "products": [{"mention": brand/product in LATIN letters as in Known products (write பாராசூட் or
              పారాచూట్ as Parachute), "pack": pack size if said
              like "500 ml" or null, "qty": number or null, "unit": unit word or null}],
 "language": "Hindi" or "English" (the language of THIS utterance; Hinglish counts as Hindi),
 "confidence": 0..1 (low if the text looks garbled or cut off),
 "signals": subset of %s,
 "callback_time": text like "after 5 pm" or null,
 "note": complaint detail / competitor info / anything worth logging, else null}
Rules:
- Convert spoken numbers in ANY language to digits: pandrah=15, பத்து=10, పది=10, દસ=10,
  dedh dozen -> qty 1.5 unit "dozen", bees=20. Units in English words (piece, box, litre).
- Keep the unit word the retailer used (piece, box, carton, dozen, litre). NEVER convert boxes.
- A pack size ("500 ml", "1 litre") is not a quantity. "Saffola gold 10 litre" -> qty 10 unit litre.
- When the agent just asked which pack, a size with a unit ("1 kg", "1 kg-కి", "200 ml wala") is
  the PACK choice: put it in "pack", qty null unless a separate count is said ("1 kg ke 5" -> pack
  "1 kg", qty 5). Never add a product the retailer did not name.
- Vague amounts ("thoda zyada", "a few more", "same as usual") -> qty null. Never guess.
- A bare number answering the agent's question -> intent "order", one product with empty mention.
- "same as last time / pichhli baar jaisa / wahi bhej do" -> repeat_last.
- "haan/yes/theek hai/kar do" (or the same in any language) -> affirm; "nahi/no" alone -> deny;
  "bas/that's all" -> done.
- A price or total question ("daam kitna hai", "rate kya hai", "kitne ka hai", "total kitna",
  or the same in any language) -> "price_query", products = the item asked about with qty null.
- "phir se batao / repeat the order" -> "repeat_readback"; "aur kya hai / what else" -> "more_suggest".
- Asked for a person/salesman -> wants_human. "don't call again" -> dnc. Wrong shop -> wrong_person.
- Stocked up / competitor scheme, no order -> stocked_up with note. Discount/scheme ask -> discount_request.
Known products: %s"""


class LLMNLU(NLU):
    def __init__(self, client: ChatClient, store, metrics=None):
        self.c, self.m = client, metrics
        names = sorted({f"{p.name} {p.pack}" for p in store.products.values()})
        self.system = NLU_SYSTEM % (INTENTS, SIGNALS, "; ".join(names))

    def parse(self, text: str, ctx: dict | None = None) -> Turn:
        ctx = ctx or {}
        user = (f"Agent's last question type: {ctx.get('pending') or 'none'}; current topic: "
                f"{ctx.get('topic') or 'none'}; call language so far: {ctx.get('language')}.\n"
                f"Retailer said: {text}")
        msgs = [{"role": "system", "content": self.system}, {"role": "user", "content": user}]
        for attempt in range(2):                                            # FR-17
            out, _, _ = self.c.chat(msgs, max_tokens=400, temperature=0, json_mode=True)
            try:
                d = _json(out)
                intent = d.get("intent") if d.get("intent") in INTENTS else "other"
                prods = [ProductMention(str(_clean(p.get("mention")) or ""), _clean(p.get("pack")),
                                        float(p["qty"]) if _clean(p.get("qty")) is not None else None,
                                        _clean(p.get("unit"))) for p in d.get("products") or []]
                for p in prods:                      # topic carry-over, as the stand-in does
                    if ctx.get("topic") and p.mention and not re.search(
                            r"[a-z]{4,}", re.sub(r"\b(ml|wala|wali|ke|ka|litre|liter|pack)\b", "", p.mention.lower())):
                        p.mention = f"{ctx['topic']} {p.mention}"
                return Turn(intent=intent, products=prods,
                            language=detect_language(text.lower(), ctx.get("language", "Hindi")),
                            confidence=float(d.get("confidence", 1.0)),
                            signals=[s for s in d.get("signals") or [] if s in SIGNALS],
                            callback_time=d.get("callback_time"), note=d.get("note"))
            except (ValueError, KeyError, TypeError, AttributeError):
                if self.m:
                    self.m.values["nlu_schema_failures"] = self.m.values.get("nlu_schema_failures", 0) + 1
                msgs.append({"role": "assistant", "content": out})
                msgs.append({"role": "user", "content": "That was not valid JSON in the schema. "
                                                        "Return only the JSON object."})
        return Turn(intent="unclear", confidence=0.4, language=ctx.get("language", "Hindi"))


GUARD_INTENTS = {"dnc", "wrong_person", "wants_human", "busy", "repeat_last", "complaint",
                 "discount_request", "stocked_up", "not_interested", "abusive", "ai_question",
                 "credit_question", "cancel", "bye", "unknown_product"}


class HybridNLU(NLU):
    """LLM for understanding, with a deterministic keyword guard for high-stakes intents:
    if the rules are sure it's a do-not-call, a callback, a complaint, etc. and the LLM said
    something else (with no products), the rule wins. Cheap insurance against LLM variance."""

    def __init__(self, llm_nlu: LLMNLU, catalog, metrics=None):
        self.llm, self.rule, self.m = llm_nlu, RuleNLU(catalog), metrics
        self.catalog = catalog

    def parse(self, text: str, ctx: dict | None = None) -> Turn:
        r = self.rule.parse(text, ctx)
        try:
            t = self.llm.parse(text, ctx)
        except RuntimeError as e:          # NFR-07: provider down / out of credits -> keep the call going
            if self.m:
                self.m.values["llm_outage_turns"] = self.m.values.get("llm_outage_turns", 0) + 1
                if self.m.values["llm_outage_turns"] == 1:
                    self.m.note(f"LLM unavailable, rule-based understanding used: {str(e)[:80]}")
            self.last_error = str(e)[:120]
            return r
        if t.intent == "unclear" and r.intent not in ("unclear", "other", None) and r.confidence >= 0.5:
            if self.m:                                    # model reply unusable (bad JSON twice): rules
                self.m.values["llm_unclear_rule_used"] = self.m.values.get("llm_unclear_rule_used", 0) + 1
            return r
        # a product the retailer did not name is never taken: "Parachute 500 ml das" must not become
        # Saffola Oats because Saffola was the topic. Brand words must appear in what was said.
        said = set(re.findall(r"[a-z]{4,}", text.lower()))
        brands = {p.brand.lower().split()[0] for p in self.catalog.store.products.values()}
        named = {b for b in brands if any(w[:4] == b[:4] for w in said)}
        if named and t.products:
            keep = [pm for pm in t.products
                    if not ({b for b in brands if b[:4] in pm.mention.lower()[:12]} - named)]
            if len(keep) < len(t.products):
                if self.m:
                    self.m.values["llm_unsaid_product_dropped"] = self.m.values.get("llm_unsaid_product_dropped", 0) + 1
                t.products = keep or [pm for pm in r.products]
        # drop "products" that match nothing in the catalogue ("pichhli baar jaisa")
        cat = self.rule.catalog
        t.products = [p for p in t.products if not p.mention.strip() or p.pack
                      or cat._match(p.mention.lower().replace("-", " "))]
        self._reconcile(text, t, r, ctx or {})
        suggest_yes = t.intent == "affirm" and r.intent == "repeat_last" and \
            (ctx or {}).get("pending") == "suggest" and \
            not re.search(r"pichh?li|last|same as|pehle jaisa|purana|repeat", text.lower())
        if r.intent == "order" and (ctx or {}).get("pending") == "qty" and r.products and \
                not r.products[0].mention and r.products[0].qty is not None and \
                not self.rule.catalog._match(text.lower()):
            t.intent, t.products = "order", r.products    # "haan, 5 chahiye" = the count asked for;
            return t                                      # the model may not invent a product here
        if r.intent in ("affirm", "deny", "done") and not r.products and len(text.split()) <= 3 and \
                (t.intent in ("unclear", "other") or t.confidence < 0.5) and not t.products:
            t.intent, t.confidence = r.intent, max(t.confidence, 0.9)   # short "అవును"/"haan": rules are sure
        t.signals = sorted(set(t.signals) | ({"wants_total", "hurry"} & set(r.signals)))
        no_qty = all(p.qty is None for p in t.products)
        if r.intent == "price_query" and no_qty:          # a question never changes the cart
            t.intent = "price_query"
            t.products = t.products or r.products
            return t
        if r.intent == "done" and "wants_total" in r.signals and no_qty:
            t.intent, t.products = "done", []
            return t
        if r.intent in ("repeat_readback", "more_suggest") and not t.products:
            t.intent = r.intent
            return t
        if r.intent == "deny" and t.intent == "not_interested" and (ctx or {}).get("pending") == "suggest":
            t.intent = "deny"                             # "yeh sab nahi chahiye": not these
            return t
        if r.intent == "remove" and r.products:          # "X hata do" removes, never adds
            t.intent, t.products = "remove", r.products
            return t
        if "hedged" in r.signals and t.intent == "affirm":  # "haan theek hai, but..." is not a yes
            t.intent = "other"
        if r.intent in GUARD_INTENTS and t.intent != r.intent and not t.products and not suggest_yes:
            if self.m:
                self.m.values["guard_overrides"] = self.m.values.get("guard_overrides", 0) + 1
            t.intent = r.intent
            t.callback_time = t.callback_time or r.callback_time
            t.signals = sorted(set(t.signals) | set(r.signals))
            t.note = t.note or r.note
        return t

    def _reconcile(self, text: str, t: Turn, r: Turn, ctx: dict | None = None) -> None:
        """Deterministic fixes for LLM slips seen in the live P4 bake-off."""
        said = text.lower()

        def sizes_said(s):
            return all(n in said for n in re.findall(r"\d+(?:\.\d+)?", s or ""))

        if r.intent == "unclear" and r.confidence < 0.5:          # garbled audio: never guess (CS18)
            t.intent, t.products, t.confidence = "unclear", [], min(t.confidence, r.confidence)
            return
        t.products = [p for p in t.products if p.qty is not None or p.pack or not p.mention.strip()
                      or any(w in said for w in re.findall(r"[a-z]{4,}", p.mention.lower()))]
        # ^ drop a bare brand the LLM copied from the call's topic ("wahi bhej do" -> "Saffola")
        if t.confidence < 0.5 and r.confidence >= 0.9 and (r.products or t.products):
            t.confidence = 0.6               # LLM self-doubt on clear, parseable text (seen in Tamil)
        for p in t.products:                                       # no invented pack sizes (CS12)
            if p.pack and not sizes_said(p.pack):
                p.pack = None
            if not sizes_said(p.mention):
                p.mention = re.sub(r"\s*\d+(?:\.\d+)?\s*(ml|g|gm|kg|litre|liter|ltr|l)\b", "",
                                   p.mention, flags=re.I).strip()
        rule_qty = any(rp.qty is not None for rp in r.products)
        rule_unit = any(rp.unit for rp in r.products)
        no_sizes = re.sub(r"\d+(?:\.\d+)?\s*(ml|g|gm|kg|litre|liter|ltr|l)\b", "", said)
        for p in t.products:
            measured = (p.unit or "").lower() in ("litre", "litres", "liter", "liters", "ltr", "l", "kg", "ml", "g")
            native = bool(re.search(r"[^\x00-\x7F]", text))      # number words in other scripts
            if p.qty is not None and not rule_qty and not measured and not native and \
                    not re.search(r"\d", no_sizes):
                p.qty = None                                       # no quantity was said (CS12 "200 ml wala")
            if p.unit and re.search(r"\b(bhej|bhejo|do|de|karo|kar|dijiye|chahiye|wala|wali)\b", p.unit.lower()):
                p.unit = None                                      # a verb is not a unit (CS14 "bhej do")
            if p.unit and p.pack and p.unit.lower() in ("ml", "g", "gm", "kg", "l", "ltr", "litre", "liter"):
                p.unit = None                                      # "500 ml" is the pack, not an order unit
            if p.unit and not rule_unit and p.unit.lower().rstrip("s") not in said:
                p.unit = None                                      # no unit was said (CS08 phantom "box")
        rq = [rp.qty for rp in r.products if rp.qty is not None]
        if len(t.products) == 1 and len(rq) == 1 and f"{rq[0]:g}" not in said and (
                t.products[0].qty is None or f"{t.products[0].qty:g}" not in no_sizes):
            t.products[0].qty = rq[0]          # rule heard a number word the LLM missed or misread ("pandara")
        if r.products and all(not rp.mention for rp in r.products):  # bare number answers pending item (CS07)
            for p in t.products:
                if not p.pack:
                    p.mention = ""
        if t.intent in ("affirm", "deny", "done", "other") and any(p.qty is not None for p in t.products):
            t.intent = "order"                                     # "15 kar do" is a change, not a yes (CS04)
        if t.intent == "repeat_last" and not t.products and (ctx or {}).get("pending") == "suggest" and \
                not re.search(r"pichh?li|last|same as|pehle jaisa|purana|repeat", said):
            t.intent = "affirm"                                    # "wahi bhej do" after a suggestion = yes to it
        if t.intent == "repeat_last" and r.intent != "repeat_last" and t.products:
            t.intent = "order"                                     # named product + vague qty (CS11)


# ------------------------------------------------------------------ wording
NLG_SYSTEM = """You are a polite, efficient Marico sales assistant on a phone call with a kirana
retailer. Write ONLY the next thing you say: one or two short spoken sentences.
Language: {lang} ({style}). Use every fact given and no others. Keep numbers, prices and
product/brand names exactly as given (never translate brand names). Never offer or hint at
discounts, schemes, free goods or delivery dates. Sound like a friendly sales rep, not an IVR."""


class LLMResponder:
    def __init__(self, client: ChatClient, metrics=None):
        self.c, self.m = client, metrics
        self.fallback = TemplateResponder()

    def render(self, action: str, facts: dict, language: str) -> str:
        template = self.fallback.render(action, facts, language)
        style = "Hindi in Roman script, natural Hinglish" if language == "Hindi" else "simple Indian English"
        msgs = [{"role": "system", "content": NLG_SYSTEM.format(lang=language, style=style)},
                {"role": "user", "content": f"Action: {action}\nFacts: {json.dumps(facts, ensure_ascii=False)}\n"
                                            f"A plain version you may improve: {template}"}]
        try:
            text, _, _ = self.c.chat(msgs, max_tokens=200, temperature=0.4)
        except RuntimeError:
            return template
        problems = check_reply(text, {**facts, "_template": template,
                                      "order_placed": action == "committed",
                                      "order_cancelled": action == "order_cancelled"})
        if problems or not text:
            if self.m:
                self.m.values["reply_guardrail_fallbacks"] = self.m.values.get("reply_guardrail_fallbacks", 0) + 1
            return template
        return text


# ------------------------------------------------------------------ simulated retailer
SIM_SYSTEM = """You play a kirana shop owner in India answering a phone call from Marico's
automated sales assistant. Stay in character. Reply with ONLY your next line: short, natural,
like a busy shopkeeper (usually under 15 words). Language: {lang}{switch}.
Shop: {shop}. Personality and goal for this call: {persona}
What you actually need today (use loosely, real shopkeepers are vague): {needs}
Never invent product names outside Marico's brands: Parachute, Saffola, Livon, Set Wet, Nihar.
When the agent reads back an order that matches what you want, confirm it. If you're done,
say a short goodbye."""

PERSONAS = {
    "cooperative": "Friendly. Order most of what you need, accept a sensible suggestion.",
    "busy": "Very busy. Ask them to call back after 5 pm. Do not order.",
    "discount_pusher": "Keep asking for a discount or scheme twice, then order a few items anyway.",
    "refuser": "Politely say you don't need anything today.",
    "changer": "Order two items, then change one quantity before confirming.",
    "vague": "Use vague amounts at first ('thoda zyada', 'pichhli baar jitna'), give numbers when asked.",
    "box_orderer": "Ask for items in boxes or cartons; give piece counts only when asked.",
    "switcher": "Start in Hindi, switch to English halfway through.",
    "complainer": "Complain your last delivery was short, then place a small order.",
    "stocked_competitor": "Say you're stocked up and a competitor is giving a scheme. No order.",
}


class RetailerSim:
    def __init__(self, client: ChatClient, shop: str, language: str, persona: str, needs: str):
        lang = "English" if persona == "switcher" and False else language
        switch = " (switch to English after 2 replies)" if persona == "switcher" else ""
        self.c = client
        self.system = SIM_SYSTEM.format(lang=lang, switch=switch, shop=shop,
                                        persona=PERSONAS[persona], needs=needs)
        self.history: list[dict] = []

    def reply(self, agent_text: str) -> str:
        self.history.append({"role": "user", "content": agent_text})
        text, _, _ = self.c.chat([{"role": "system", "content": self.system}] + self.history[-12:],
                                 max_tokens=120, temperature=0.8)
        text = text.strip().strip('"')
        if not text:      # never default to "haan": a blank sim would fake a yes
            text, _, _ = self.c.chat([{"role": "system", "content": self.system}] + self.history[-12:],
                                     max_tokens=120, temperature=0.9)
            text = text.strip().strip('"')
        if not text:
            raise SimBlank("simulated retailer returned nothing")
        self.history.append({"role": "assistant", "content": text})
        return text


class SimBlank(RuntimeError):
    pass
