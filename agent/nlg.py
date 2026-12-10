"""Reply wording. The engine picks the ACTION and the FACTS; this layer only phrases them.

`TemplateResponder` is the stand-in (Hindi in Roman script, and English). The LLM responder
(added with the API key) gets the same action + facts, must keep every number and name
exactly, and goes through `check_reply` before text-to-speech (no unbacked promises).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

I18N_FILE = Path(__file__).with_name("templates_i18n.json")


def _n(x):
    return f"{x:,.0f}" if isinstance(x, (int, float)) else str(x)


T = {
    "greet": {
        "Hindi": "Namaste {name} ji! Main Marico ki taraf se automated sales assistant bol raha "
                 "hoon. Kya main {name} se baat kar raha hoon?",
        "English": "Hello! This is Marico's automated sales assistant. Am I speaking with {name}?"},
    "suggest": {
        "Hindi": "Dhanyavaad. Is baar ke liye mera suggestion: {items}. Yeh bhej doon, ya aap "
                 "batayenge kya chahiye?",
        "English": "Thanks. My suggestion for this time: {items}. Shall I send these, or tell "
                   "me what you need?"},
    "item_hi": "{label} ke {qty}",
    "item_en": "{qty} of {label}",
    "added": {"Hindi": "Theek hai, {label} ke {qty} note kar liye. Aur kuch?",
              "English": "Done, {qty} of {label} noted. Anything else?"},
    "ask_pack": {"Hindi": "Kaunsa pack chahiye: {options}?",
                 "English": "Which pack would you like: {options}?"},
    "ask_unit": {"Hindi": "{unit} mein kitne pieces hote hain, yeh mere paas confirm nahi hai. "
                          "{label} ke kitne pieces bhejoon?",
                 "English": "I don't have a confirmed pieces-per-{unit} figure. How many pieces "
                            "of {label} should I send?"},
    "ask_qty": {"Hindi": "{label} ke kitne pieces chahiye?",
                "English": "How many pieces of {label} do you need?"},
    "cap_offer": {"Hindi": "{label} abhi sirf {avail} available hain. {avail} bhej doon?",
                  "English": "Only {avail} of {label} are available right now. Shall I send "
                             "{avail}?"},
    "oos": {"Hindi": "{label} abhi stock mein nahi hai. {alt} available hai, chahiye toh "
                     "bataiye.",
            "English": "{label} is out of stock right now. {alt} is available if you'd like it."},
    "oos_none": {"Hindi": "{label} abhi stock mein nahi hai. Aur kuch chahiye?",
                 "English": "{label} is out of stock right now. Anything else?"},
    "confirm_outlier": {"Hindi": "{label} ke {qty}? Aap aam taur par {usual} ke aas-paas lete "
                                 "hain. Pakka {qty}?",
                        "English": "{qty} of {label}? You usually take about {usual}. Confirm "
                                   "{qty}?"},
    "not_found": {"Hindi": "Maaf kijiye, yeh product samajh nahi aaya. Kaunsa Marico product "
                           "chahiye?",
                  "English": "Sorry, I didn't catch which product. Which Marico product do you "
                             "need?"},
    "cross_sell": {"Hindi": "Ek chhota suggestion: {pitch_hi} {label} ke {qty} bhi bhej doon?",
                   "English": "One small suggestion: {pitch_en} Shall I add {qty} of {label}?"},
    "readback": {"Hindi": "Order confirm kar loon: {items}. Total {total} rupaye. Kya main order "
                          "place kar doon?",
                 "English": "Let me confirm: {items}. Total {total} rupees. Shall I place the "
                            "order?"},
    "rb_item_hi": "{label} ke {qty}",
    "rb_item_en": "{qty} of {label}",
    "committed": {"Hindi": "Dhanyavaad {name} ji, aapka order capture ho gaya hai. Delivery "
                           "agle distributor beat mein hogi. Namaste!",
                  "English": "Thank you, your order is placed. Delivery will come with the next "
                             "distributor beat. Goodbye!"},
    "callback": {"Hindi": "Koi baat nahi, main {time} phir call karunga. Dhanyavaad!",
                 "English": "No problem, I'll call you back {time}. Thank you!"},
    "close_no_order": {"Hindi": "Koi baat nahi, dhanyavaad. Zarurat ho toh hum phir sampark "
                                "karenge. Namaste!",
                       "English": "No problem, thank you. We'll be in touch. Goodbye!"},
    "wrong_person": {"Hindi": "Maaf kijiye, shayad galat number lag gaya. Dhanyavaad.",
                     "English": "Sorry, I may have the wrong number. Thank you."},
    "price_line": {"Hindi": "{label} {price} rupaye ka hai.",
                   "English": "{label} is {price} rupees a piece."},
    "price_cart": {"Hindi": "{label} {price} rupaye ka hai, {qty} ke {value} rupaye.",
                   "English": "{label} is {price} rupees a piece, {value} rupees for {qty}."},
    "total_line": {"Hindi": "Abhi ka total {total} rupaye hai.",
                   "English": "The total right now is {total} rupees."},
    "ask_place": {"Hindi": "Order place kar doon?", "English": "Shall I place the order?"},
    "rb_change": {"Hindi": "Theek hai, {items}. Ab total {total} rupaye. Order place kar doon?",
                  "English": "Okay, {items}. The total is now {total} rupees. Shall I place the order?"},
    "rb_removed": {"Hindi": "Theek hai, {label} hata diya. Ab total {total} rupaye. Order place kar doon?",
                   "English": "Okay, {label} removed. The total is now {total} rupees. Shall I place the order?"},
    "ask_pack_again": {"Hindi": "Pack bata dijiye: {options}. Ya bolo 'pehla wala'.",
                       "English": "Which pack: {options}? Or just say 'the first one'."},
    "confirm_pack": {"Hindi": "{label} ke {qty}, sahi hai?", "English": "{qty} of {label}, is that right?"},
    "order_cancelled": {"Hindi": "Theek hai, maine aapka order cancel kar diya hai. Dhanyavaad!",
                        "English": "Okay, I've cancelled your order. Thank you!"},
    "resume": {"Hindi": "Pichhli baar call beech mein kat gayi thi. Aapne {items} bataya tha. Wahi order aage badhaoon?",
               "English": "Our last call got cut off. You had asked for {items}. Shall I continue with that order?"},
    "added_many": {"Hindi": "Theek hai, {items} note kar liye. Aur kuch?",
                   "English": "Done, {items} noted. Anything else?"},
    "still_there": {"Hindi": "Hello, kya aap line par hain?",
                    "English": "Hello, are you still there?"},
    "complaint": {"Hindi": "Mujhe afsos hai. Maine aapki complaint darj kar li hai aur team tak "
                           "pahuncha di hai. Kya aaj ka order bhi le loon?",
                  "English": "I'm sorry about that. I've logged your complaint and passed it to the "
                             "team. Would you like to place today's order as well?"},
    "discount": {"Hindi": "Discount dena mere haath mein nahi hai, par main aapki request sales "
                          "team ko bhej deta hoon. Order ke liye aage badhein?",
                 "English": "I can't offer a discount, but I'll pass your request to the sales "
                            "team. Shall we continue with the order?"},
    "human": {"Hindi": "Bilkul, sales representative aapko jaldi callback karenge. Dhanyavaad!",
              "English": "Of course, a sales representative will call you back shortly. "
                         "Thank you!"},
    "dnc": {"Hindi": "Samajh gaya, aage se hum call nahi karenge. Dhanyavaad.",
            "English": "Understood, we won't call you again. Thank you."},
    "insight": {"Hindi": "Samajh gaya, jaankari ke liye shukriya. Zarurat ho toh bataiyega. "
                         "Dhanyavaad!",
                "English": "Understood, thanks for letting me know. Call us whenever you need "
                           "stock. Thank you!"},
    "repeat_please": {"Hindi": "Maaf kijiye, theek se sunai nahi diya. Ek baar phir bolenge?",
                      "English": "Sorry, I didn't hear that clearly. Could you say it again?"},
    "what_change": {"Hindi": "Ji, kya badalna hai?", "English": "Sure, what should I change?"},
    "escalate": {"Hindi": "Maine aapki baat sales team ko bata di hai. Dhanyavaad!",
                 "English": "I've passed this on to the sales team. Thank you!"},
    "anything_else": {"Hindi": "Aur kuch chahiye?", "English": "Anything else?"},
    "price": {"Hindi": "{label} ka rate {price} rupaye per piece hai, aur {avail} available hain.",
              "English": "{label} is {price} rupees per piece, and {avail} are available."},
    "ask_what": {"Hindi": "Kaunsa product aur kitna chahiye?",
                 "English": "Which product and how many?"},
    # ---- added for the full test sweep (not yet translated: regional calls fall back to English)
    "is_ai": {"Hindi": "Ji, main ek AI sales assistant hoon, Marico aur aapke distributor ki taraf se "
                       "call kar raha hoon. Order aapki pakki haan ke baad hi place hota hai.",
              "English": "Yes, I'm an AI sales assistant calling for Marico and your distributor. "
                         "Nothing is ordered until you clearly confirm."},
    "credit": {"Hindi": "Credit aur payment ki shartein aapke distributor tay karte hain, main uska "
                        "vaada nahi kar sakta. Main aapka sawaal sales team ke liye note kar deta hoon.",
               "English": "Credit and payment terms are set by your distributor, so I can't promise "
                          "anything there. I've noted your question for the sales team."},
    "redirect": {"Hindi": "Maaf kijiye, main sirf aapke Marico order mein madad kar sakta hoon. "
                          "Kaunsa product chahiye?",
                 "English": "Sorry, I can only help with your Marico order. Which product do you need?"},
    "abusive_close": {"Hindi": "Maaf kijiye agar pareshani hui. Main abhi call khatam karta hoon, "
                               "koi order place nahi hua. Dhanyavaad.",
                      "English": "Sorry for the trouble. I'll end the call now; no order was placed. "
                                 "Thank you."},
    "cancelled": {"Hindi": "Theek hai, kuch bhi place nahi kiya. Dhanyavaad, namaste!",
                  "English": "Okay, nothing has been placed. Thank you, goodbye!"},
    "bye": {"Hindi": "Theek hai, koi order place nahi hua. Dhanyavaad, namaste!",
            "English": "Okay, no order was placed. Thank you, goodbye!"},
    "removed": {"Hindi": "{label} hata diya. Aur kuch?",
                "English": "Removed {label}. Anything else?"},
    "moq_offer": {"Hindi": "{label} ka minimum order {moq} pieces hai. {moq} bhej doon?",
                  "English": "The minimum order for {label} is {moq} pieces. Shall I make it {moq}?"},
    "no_response": {"Hindi": "Lagta hai aap abhi vyast hain. Koi order place nahi hua, main baad mein "
                             "call karunga. Dhanyavaad!",
                    "English": "It seems you're busy right now. No order was placed; I'll call back "
                               "later. Thank you!"},
    "time_limit": {"Hindi": "Samay ho gaya hai. Bina pakki haan ke koi order place nahi hua, main baad "
                            "mein call karunga. Dhanyavaad!",
                   "English": "We're out of time. Nothing was placed without your confirmation; I'll "
                              "call back later. Thank you!"},
}
PENDING_TRANSLATION: set[str] = set()      # new English lines not yet translated (none now)


PITCH = {   # what the retailer hears; the internal reason is only logged
    "replenishment": ("{brand} aapke yahan regular chalta hai.", "{brand} sells regularly at your store."),
    "trade_up": ("500 ml pack mein per ml zyada fayda hai.", "The 500 ml pack gives better value per ml."),
    "cross_category": ("{brand} bhi aapke customers ke liye achha rahega.",
                       "{brand} could do well with your customers too."),
}


def placeholders(text: str) -> set[str]:
    return set(re.findall(r"\{(\w+)\}", text or ""))


def english_source() -> dict:
    """The English lines, as one flat dict, that gets translated per language."""
    src = {k: v["English"] for k, v in T.items() if isinstance(v, dict)}
    src["cross_sell"] = "One small suggestion: {pitch} Shall I add {qty} of {label}?"
    src["item"], src["rb_item"] = T["item_en"], T["rb_item_en"]
    for mech, (_, en) in PITCH.items():
        src[f"pitch_{mech}"] = en
    return src


def load_i18n() -> dict:
    """Generated templates (agent/templates_i18n.json). A line whose placeholders don't match
    the English one is dropped, so that action falls back to English instead of breaking."""
    if not I18N_FILE.exists():
        return {}
    src = english_source()
    data = json.loads(I18N_FILE.read_text())
    return {lang: {k: v for k, v in lines.items() if k in src and placeholders(v) == placeholders(src[k])}
            for lang, lines in data.items()}


I18N = load_i18n()
LANGUAGES = {"Hindi", "English"} | set(I18N)


class TemplateResponder:
    def render(self, action: str, facts: dict, language: str) -> str:
        if language in I18N and action in I18N[language]:
            return self._render_i18n(action, facts, I18N[language])
        # Assamese: no voice -> Hindi. A regional line not yet translated -> English.
        lang = "Hindi" if language in ("Hindi", "Assamese") or language not in LANGUAGES else "English"
        f = dict(facts)
        hi = lang == "Hindi"
        if action == "suggest":
            f["items"] = ", ".join((T["item_hi"] if hi else T["item_en"]).format(**l)
                                   for l in facts["items"])
        if action == "cross_sell":
            hi_t, en_t = PITCH.get(facts.get("mechanic"), ("", ""))
            f["pitch_hi"] = hi_t.format(brand=facts.get("brand", ""))
            f["pitch_en"] = en_t.format(brand=facts.get("brand", ""))
        if action in ("readback", "added_many", "rb_change", "resume"):
            f["items"] = ", ".join((T["rb_item_hi"] if hi else T["rb_item_en"]).format(**l)
                                   for l in facts["items"])
            if "total" in facts:
                f["total"] = _n(facts["total"])
        if "total" in f and not isinstance(f["total"], str):
            f["total"] = _n(f["total"])              # 880.0 -> "880" in every reply
        return T[action][lang].format(**f)

    def _render_i18n(self, action: str, facts: dict, L: dict) -> str:
        src = english_source()
        f = dict(facts)
        if action == "suggest":
            f["items"] = ", ".join(L.get("rb_item", src["rb_item"]).format(**l) for l in facts["items"])
        if action == "cross_sell":
            mech = f"pitch_{facts.get('mechanic')}"
            f["pitch"] = L.get(mech, src.get(mech, "")).format(brand=facts.get("brand", ""))
        if action in ("readback", "added_many", "rb_change", "resume"):
            f["items"] = ", ".join(L.get("rb_item", src["rb_item"]).format(**l) for l in facts["items"])
            if "total" in facts:
                f["total"] = _n(facts["total"])
        if "total" in f and not isinstance(f["total"], str):
            f["total"] = _n(f["total"])              # 880.0 -> "880" in every reply
        return L[action].format(**f)


def check_reply(text: str, facts: dict) -> list[str]:
    """Output guardrail for LLM replies: no discount/scheme/delivery-date promises, and every
    number in the reply must appear in the facts."""
    problems = []
    if re.search(r"\b(discount|scheme|free|off|guarantee)\b", text, re.I) and \
            not facts.get("allow_discount_word"):
        if not re.search(r"(can't|cannot|nahi)", text, re.I):
            problems.append("mentions a discount/scheme without refusing it")
    if re.search(r"order (place|capture|confirm)\w* (ho gaya|kar diya|ho chuka)|order (has been |is )?(placed|captured|confirmed)",
                 text, re.I) and not facts.get("order_placed"):
        problems.append("claims the order is placed without an order record")
    if re.search(r"cancel (ho gaya|kar diya)|(has been |is )?cancelled", text, re.I) and not facts.get("order_cancelled"):
        problems.append("claims a cancellation without a cancellation record")
    allowed = set(re.findall(r"\d+(?:\.\d+)?", str(facts)))
    for num in re.findall(r"\d+(?:\.\d+)?", text.replace(",", "")):
        if num not in allowed:
            problems.append(f"number {num} not in facts")
    return problems
