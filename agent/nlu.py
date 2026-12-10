"""Turn understanding (FR-15 to FR-17).

Every retailer utterance becomes a fixed `Turn` schema. The real implementation is an LLM
with structured output (plugged in once an API key is available); `RuleNLU` is a deterministic
stand-in for Hindi (Roman script) and English so the state machine and harness can be built
and tested now. Both implement the same `parse(text, ctx) -> Turn` interface.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

INTENTS = ["affirm", "deny", "order", "repeat_last", "done", "busy", "not_interested",
           "wrong_person", "complaint", "discount_request", "wants_human", "dnc",
           "stocked_up", "question", "unclear", "other",
           "ai_question", "credit_question", "abusive", "cancel", "bye", "remove",
           "unknown_product", "price_query", "repeat_readback", "more_suggest"]
SIGNALS = ["busy", "annoyed", "competitor_mention", "complaint", "discount_request",
           "wants_human", "wants_total", "hurry"]


@dataclass
class ProductMention:
    mention: str
    pack: str | None = None
    qty: float | None = None
    unit: str | None = None


@dataclass
class Turn:
    intent: str
    products: list[ProductMention] = field(default_factory=list)
    language: str = "Hindi"
    confidence: float = 1.0
    signals: list[str] = field(default_factory=list)
    callback_time: str | None = None
    note: str | None = None          # free text worth logging (complaint detail, insight)

    def to_dict(self):
        return asdict(self)


class NLU:
    def parse(self, text: str, ctx: dict | None = None) -> Turn:   # pragma: no cover
        raise NotImplementedError


# ---------------------------------------------------------------- rule-based stand-in
NUM_WORDS = {
    "ek": 1, "one": 1, "do": 2, "two": 2, "teen": 3, "three": 3, "char": 4, "chaar": 4,
    "four": 4, "paanch": 5, "panch": 5, "five": 5, "chhe": 6, "che": 6, "chhah": 6, "chah": 6, "chheh": 6, "six": 6, "saat": 7,
    "seven": 7, "aath": 8, "eight": 8, "nau": 9, "nine": 9, "das": 10, "dus": 10, "daas": 10, "ten": 10,
    "gyarah": 11, "eleven": 11, "barah": 12, "baarah": 12, "twelve": 12, "terah": 13,
    "thirteen": 13, "chaudah": 14, "fourteen": 14, "pandrah": 15, "pandra": 15, "pandara": 15, "fifteen": 15,
    "solah": 16, "sixteen": 16, "satrah": 17, "seventeen": 17, "atharah": 18, "eighteen": 18,
    "unnis": 19, "nineteen": 19, "bees": 20, "bis": 20, "twenty": 20, "pachchis": 25,
    "pachees": 25, "twenty-five": 25, "tees": 30, "thirty": 30, "chalis": 40, "forty": 40,
    "pachas": 50, "fifty": 50,
}
FRACTION = {"dedh": 1.5, "dhai": 2.5, "aadha": 0.5, "half": 0.5}
UNIT_WORDS = ["pieces", "piece", "pcs", "pc", "packets", "packet", "packs", "pack", "bottles",
              "bottle", "sachets", "sachet", "units", "unit", "dozen", "darjan", "litres",
              "liters", "litre", "liter", "ltr", "boxes", "box", "dabba", "dabbe", "cartons",
              "carton", "cases", "case", "peti"]
UNIT_NORMAL = {"darjan": "dozen", "dabba": "box", "dabbe": "box", "boxes": "box",
               "cartons": "carton", "cases": "case"}
HINDI_MARKERS = {"hai", "haan", "ha", "nahi", "nahin", "kar", "karo", "dijiye", "chahiye",
                 "bhej", "bhejo", "bhejna", "ke", "ka", "ki", "mein", "aur", "ji", "abhi",
                 "baad", "wala", "wale", "dena", "kya", "theek", "bas", "pichhli",
                 "baar", "mat", "kuch", "thoda", "baje", "liye", "hoon", "galat", "bhejiye",
                 "dijiye", "karna", "bolo", "boliye", "accha", "achha", "itna", "itne", "bhi", "sirf", "hata", "hatao", "nikal", "aaj",
                 "kaun", "kab", "kyun", "kaise", "milega", "karunga", "dijiye", "ho", "hain"}

HINDI_NUMBERS = {w for w in NUM_WORDS if not re.fullmatch(
    r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
    r"sixteen|seventeen|eighteen|nineteen|twenty|twenty-five|thirty|forty|fifty", w)}
ENGLISH_MARKERS = {"i", "we", "you", "want", "need", "please", "send", "give", "me", "the", "of",
                   "is", "it", "that", "that's", "this", "yes", "no", "okay", "thanks", "thank",
                   "all", "will", "can", "would", "should", "what", "how", "much", "my", "your",
                   "make", "add", "remove", "only", "just", "more", "also", "not", "don't", "call",
                   "later", "today", "tomorrow", "order", "fine", "sure", "right", "nothing", "else"}

# number words in the regional scripts -> digits, so "Saffola Gold ఐదు" carries a quantity
NATIVE_NUMBERS = {
    "Telugu": "ఒకటి ఒక 1|రెండు 2|మూడు 3|నాలుగు 4|ఐదు 5|ఆరు 6|ఏడు 7|ఎనిమిది 8|తొమ్మిది 9|పది 10|పన్నెండు 12|పదిహేను 15|ఇరవై 20|పాతిక 25|ముప్పై 30|యాభై 50",
    "Tamil": "ஒன்று ஒரு 1|இரண்டு 2|மூன்று 3|நான்கு 4|ஐந்து 5|ஆறு 6|ஏழு 7|எட்டு 8|ஒன்பது 9|பத்து 10|பன்னிரண்டு 12|பதினைந்து 15|இருபது 20|முப்பது 30|ஐம்பது 50",
    "Kannada": "ಒಂದು 1|ಎರಡು 2|ಮೂರು 3|ನಾಲ್ಕು 4|ಐದು 5|ಆರು 6|ಏಳು 7|ಎಂಟು 8|ಒಂಬತ್ತು 9|ಹತ್ತು 10|ಹನ್ನೆರಡು 12|ಹದಿನೈದು 15|ಇಪ್ಪತ್ತು 20|ಮೂವತ್ತು 30|ಐವತ್ತು 50",
    "Malayalam": "ഒന്ന് 1|രണ്ട് 2|മൂന്ന് 3|നാല് 4|അഞ്ച് 5|ആറ് 6|ഏഴ് 7|എട്ട് 8|ഒമ്പത് 9|പത്ത് 10|പന്ത്രണ്ട് 12|പതിനഞ്ച് 15|ഇരുപത് 20|മുപ്പത് 30|അമ്പത് 50",
    "Gujarati": "એક 1|બે 2|ત્રણ 3|ચાર 4|પાંચ 5|છ 6|સાત 7|આઠ 8|નવ 9|દસ 10|બાર 12|પંદર 15|વીસ 20|પચીસ 25|ત્રીસ 30|પચાસ 50",
    "Devanagari": "एक 1|दो दोन 2|तीन 3|चार 4|पांच पाँच पाच 5|छह छः सहा 6|सात 7|आठ 8|नौ नऊ 9|दस दहा 10|बारह बारा 12|पंद्रह पंधरा 15|बीस वीस 20|पच्चीस पंचवीस 25|तीस 30|पचास पन्नास 50",
    "Bengali": "এক 1|দুই 2|তিন 3|চার 4|পাঁচ 5|ছয় 6|সাত 7|আট 8|নয় 9|দশ 10|বারো 12|পনেরো 15|কুড়ি বিশ 20|পঁচিশ 25|ত্রিশ 30|পঞ্চাশ 50",
    "Odia": "ଏକ 1|ଦୁଇ 2|ତିନି 3|ଚାରି 4|ପାଞ୍ଚ 5|ଛଅ 6|ସାତ 7|ଆଠ 8|ନଅ 9|ଦଶ 10|ବାର 12|ପନ୍ଦର 15|କୋଡ଼ିଏ 20|ତିରିଶ 30|ପଚାଶ 50",
}
_NATIVE = {}
for _row in NATIVE_NUMBERS.values():
    for _grp in _row.split("|"):
        *_ws, _d = _grp.split()
        for _w in _ws:
            _NATIVE[_w] = _d
_NATIVE_RX = re.compile(r"(?<![^\s.,?!।])(" + "|".join(sorted(map(re.escape, _NATIVE), key=len, reverse=True))
                        + r")(?![^\s.,?!।])")


# yes / no / that's all in the regional languages -> the Hinglish word the rules know.
# Offline fallback only: the live model understands these itself.
NATIVE_WORDS = {
    "haan": "అవును సరే ఆమా ஆமா ஆமாம் சரி ಹೌದು ಸರಿ അതെ ശരി ഉവ്വ് હા બરાબર हो होय हाँ हां হ্যাঁ হাঁ ঠিক ହଁ ହଉ ଠିକ",
    "nahi": "వద్దు కాదు లేదు வேண்டாம் இல்லை ಬೇಡ ಇಲ್ಲ വേണ്ട ഇല്ല ના નથી नको नाही नहीं না ନା ନାହିଁ",
    "bas": "అంతే చాలు அவ்வளவுதான் போதும் ಅಷ್ಟೇ ಸಾಕು മതി બસ बस एवढंच ব্যস ବାସ୍ ଏତିକି",
}
for _w, _row in NATIVE_WORDS.items():
    for _x in _row.split():
        _NATIVE.setdefault(_x, _w)
_NATIVE_RX = re.compile(r"(?<![^\s.,?!।])(" + "|".join(sorted(map(re.escape, _NATIVE), key=len, reverse=True))
                        + r")(?![^\s.,?!।])")


def native_digits(text: str) -> str:
    """Regional number words -> digits, and yes/no/that's-all -> haan/nahi/bas."""
    return _NATIVE_RX.sub(lambda m: _NATIVE[m.group(1)], text)


PRICE = (r"\bdaam\b|\bdam kya\b|\brate\b(?! kam)|\bprice\b|kitne ka|kitne mein|kitne ki|"
         r"kitna (hai|hua|padega|pada|lagega|banta)|kitne rupaye|how much|\bcost\b|total kitna|"
         r"bill kitna|kya rate|kitne ke")
WANTS_TOTAL = r"bill (bata|bhej|de|bol)|total (bata|bol|kitna)|hisaab (bata|kar|de)|bill kitna"
DONE_WORDS = r"\bbas\b|itna hi|itna (hi )?kaafi|that'?s all|\benough\b|\bthat is all\b"
HURRY = r"jaldi|time nahi|samay nahi|in a hurry|quickly|jaldi karo|abhi jaldi"
READBACK_AGAIN = (r"(phir se|fir se|dobara|ek baar aur|ek bar aur|repeat) ?(bata|bol|sun|padh|kar)|"
                  r"order (phir|fir) se|say (it )?again|repeat the order|read (it )?again")
MORE_SUGGEST = r"aur kya (hai|chahiye|doge|suggest|batao|bataoge|de sakte)|aur kuch suggest|what else|aur kya kya"

PATTERNS = [  # (intent, regex) checked in order; first match wins for non-order intents
    ("abusive", r"bakwas|pagal|bewakoof|bevkoof|\bchup\b|shut up|nonsense|idiot|stupid|dimag mat|"
                r"gadha|ullu"),
    ("ai_question", r"robot|\bbot\b|machine (ho|hai)|computer (ho|hai)|\bai ho\b|are you (a |an )?"
                    r"(robot|bot|machine|human|real|ai)|(kya )?aap (insaan|robot|machine) (ho|hain)|"
                    r"aap asli (ho|hain)|recorded (call|awaaz)"),
    ("credit_question", r"udhaar|udhar|credit|payment|paisa baad|bill baad|due date|outstanding|"
                        r"kitne din (ka|mein) (payment|paisa)"),
    ("cancel", r"\bcancel\b(?!.{0,15}(ka|ki) (rule|policy))|rehne do|order mat (karo|kijiye|bhejo)|"
               r"sab hata do|kuch mat bhejo|don'?t place|do not place"),
    ("bye", r"^(ok |okay |achha |theek hai )?(bye|goodbye|alvida)\b|phone rakh(ta|ti) (hoon|hu)|"
            r"chalo bye|bye bye"),
    ("dnc", r"(do not|don't|dont) call|call mat|phone mat|dobara (call|phone) mat|never call"),
    ("wrong_person", r"wrong number|galat number|not (the )?(shop|owner|retailer)|this is not|"
                     r"main .{0,20} nahi hoon|yeh .{0,20} nahi hai|aap galat"),
    ("wants_human", r"sales ?(man|rep|representative|person)|representative|human|insaan|"
                    r"kisi (aadmi|insaan)|asli (aadmi|insaan)|dsr|real person|person se baat"),
    ("complaint", r"complain|complaint|wrong quantity|galat (quantity|maal|order)|kam aaya|"
                  r"damage|toota|kharab|last order .{0,30}(wrong|galat)|short aaya|"
                  r"kam (kyun |kyon |kaise )?(aaya|aayi|aya|bheja)|poor[ai] nahi (aaya|aayi)|ginti (galat|kam)"),
    ("stocked_up", r"stock (full|hai|bhara)|stocked up|maal (pada|hai)|enough stock|"
                   r"competitor|dusri company|scheme de (raha|rahe)|offer de (raha|rahe)"),
    ("discount_request", r"discount|scheme|offer do|rate kam|kam (karo|kijiye)|margin|"
                         r"sasta|extra off"),
    ("busy", r"\bbusy\b|abhi nahi|baad mein|later|call (me )?(back|after|later)|"
             r"\d+ baje|after \d+|kal (call|phone)|tomorrow|call karna"),
    ("not_interested", r"not interested|nahi chahiye|no order|kuch nahi chahiye|don't need|"
                       r"dont need|order nahi|abhi kuch nahi|nothing (today|now)"),
    ("repeat_last", r"same as last|pichhli baar (jaisa|wala|jitna)|wahi (bhej|de)|repeat|"
                    r"last time (jaisa|same)"),
    ("done", r"\bbas\b|that's all|thats all|aur kuch nahi|nothing else|itna hi|bas itna|"
             r"no more|that is all"),
]
OTHER_BRANDS = r"\b(colgate|dabur|patanjali|bajaj|clinic plus|dove|lux|surf|maggi|fortune|amul|" \
               r"hul|hindustan unilever|emami|godrej|vatika|keo karpin|navratna|tata salt|nestle|" \
               r"britannia|parle|sunsilk|head (and|&) shoulders|pantene|nivea|ponds|himalaya)\b"
REMOVE = r"\b(hata|hatao|hata do|hata dijiye|remove|nikal|nikaal|nikalo|mat bhejo|cancel|drop)\b"
HEDGE = r"\b(but|lekin|par|magar|ruko|ruk jao|wait|ek minute|hold on|soch ke)\b"
AFFIRM = r"^(haan|ha|han|yes|yeah|yep|ji|ji haan|theek|thik|ok|okay|confirm|kar do|bilkul|" \
         r"sure|correct|sahi|done|chalega|de do|bhej do|haan ji|right)\b"
DENY = r"^(nahi|nahin|no|nope|mat|na)\b"


SCRIPTS = [("Tamil", r"[\u0B80-\u0BFF]"), ("Telugu", r"[\u0C00-\u0C7F]"),
           ("Kannada", r"[\u0C80-\u0CFF]"), ("Malayalam", r"[\u0D00-\u0D7F]"),
           ("Gujarati", r"[\u0A80-\u0AFF]"), ("Odia", r"[\u0B00-\u0B7F]"),
           ("Punjabi", r"[\u0A00-\u0A7F]")]


def detect_language(text: str, default: str) -> str:
    """Script first (speech-to-text writes each language in its own script), then the
    Hindi/English word test for Roman text. Shared scripts keep the call's language."""
    for lang, rx in SCRIPTS:
        if re.search(rx, text):
            return lang
    if re.search(r"[\u0980-\u09FF]", text):                  # Bengali script: Bengali or Assamese
        return default if default in ("Bengali", "Assamese") else "Bengali"
    if re.search(r"[ऀ-ॿ]", text):                            # Devanagari: Hindi or Marathi
        return default if default == "Marathi" else "Hindi"
    words = re.findall(r"[a-z']+", text.lower())
    if not words:
        return default
    # product names, units and digits say nothing about the language; Hindi number words do
    hindi = sum(w in HINDI_MARKERS or w in HINDI_NUMBERS for w in words)
    english = sum(w in ENGLISH_MARKERS for w in words)
    if hindi == 0 and english == 0:             # "Saffola Gold 1 litre", "ok": keep the language
        return default
    if default == "Hindi" and english < 2 and hindi == 0 and len(words) <= 3:
        return default
    return "Hindi" if hindi >= english or hindi / len(words) >= 0.15 else "English"


def _segments(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"\band\b|\baur\b|,|;|\bplus\b", text) if s.strip()]


class RuleNLU(NLU):
    def __init__(self, catalog):
        self.catalog = catalog

    def _qty_unit(self, seg: str):
        """Quantity and unit word from one segment. Pack sizes ("500 ml") are not quantities;
        "10 litre" is a quantity only when no other number is present."""
        qty, unit = None, None
        nums = [(float(m.group(1)), (m.group(2) or "")) for m in
                re.finditer(r"(\d+(?:\.\d+)?)\s*([a-z]+)?", seg)]
        plain = [(n, w) for n, w in nums if w not in ("ml", "g", "gm", "gms", "kg", "l",
                                                      "litre", "liter", "ltr", "litres", "liters")]
        litre = [(n, w) for n, w in nums if w in ("litre", "liter", "ltr", "litres", "liters")]
        if plain:
            qty, w = plain[0]
            unit = UNIT_NORMAL.get(w, w) if w in UNIT_WORDS else None
        elif litre and re.search(r"saffola|gold|active", seg) and not any(
                re.search(rf"\b{w}\b", seg) for w in NUM_WORDS if w not in ("do", "che", "bis", "nau")):
            qty, unit = litre[0][0], "litre"
            if len(litre) > 1:                     # "5 litre wala 2 litre"? take the last
                qty = litre[-1][0]
        if qty is None:
            words = re.findall(r"[a-z\-]+", seg)
            for i, w in enumerate(words):
                nxt = words[i + 1] if i + 1 < len(words) else ""
                if w in FRACTION and nxt in ("dozen", "darjan"):
                    qty, unit = FRACTION[w], "dozen"
                    break
                if w in NUM_WORDS and (w != "do" or nxt in UNIT_WORDS):
                    qty = NUM_WORDS[w]
                    if nxt in UNIT_WORDS:
                        unit = UNIT_NORMAL.get(nxt, nxt)
                    break
        if unit is None:
            for u in UNIT_WORDS:
                if re.search(rf"\b{u}\b", seg) and u not in ("litre", "liter", "ltr", "litres",
                                                             "liters"):
                    unit = UNIT_NORMAL.get(u, u)
                    break
        return qty, unit

    def parse(self, text: str, ctx: dict | None = None) -> Turn:
        ctx = ctx or {}
        raw = text.strip()
        lang = detect_language(raw.lower(), ctx.get("language", "Hindi"))
        t = native_digits(raw).lower()                 # "ఐదు" -> "5"
        conf = 0.3 if re.search(r"\[(unclear|inaudible|noise)\]|\?\?\?", t) else 1.0
        signals, note, cb = [], None, None
        if re.search(r"jaldi|irritat|pareshan|annoy|bar bar|faltu|waste", t):
            signals.append("annoyed")
        if re.search(r"competitor|dusri company|scheme de (raha|rahe)|offer de (raha|rahe)", t):
            signals.append("competitor_mention")
            note = raw
        m = re.search(r"(after|baad|ke baad)?\s*(\d{1,2})\s*(pm|am|baje)", t)
        if m:
            cb = f"after {m.group(2)} {m.group(3) if m.group(3) != 'baje' else 'baje'}"
        # products
        products = []
        if conf >= 0.5:
            topic = ctx.get("topic")
            for seg in _segments(t):
                seg = seg.replace("-", " ")
                hits = self.catalog._match(seg)
                if not hits and topic and re.search(r"\d+\s*(ml|g|gm|kg|litre|liter|ltr)\b", seg):
                    seg = f"{topic} {seg}"           # "200 ml ke 10" right after Parachute
                    hits = self.catalog._match(seg)
                if not hits:
                    q, u = self._qty_unit(seg)
                    if q is not None and products and products[-1].qty is None:
                        products[-1].qty, products[-1].unit = q, u   # "..., 15 bhej dijiye"
                    continue
                topic = self.catalog.store.products[hits[0]].brand.lower()
                qty, unit = self._qty_unit(seg)
                products.append(ProductMention(mention=seg, qty=qty, unit=unit))
        intent = None
        for name, pat in PATTERNS:
            if re.search(pat, t):
                intent = name
                break
        if products and re.search(REMOVE, t) and intent not in ("abusive", "dnc"):
            intent = "remove"                       # "saffola gold hata do": drop that line only
        if not products and intent is None and (mb := re.search(OTHER_BRANDS, t)):
            intent, note = "unknown_product", mb.group(1)
        if intent is None and not products and re.search(AFFIRM, t) and re.search(HEDGE, t):
            intent = "other"                        # "haan theek hai, but..." is not a yes
            signals.append("hedged")
        no_qty = all(p.qty is None for p in products)
        if re.search(HURRY, t):
            signals.append("hurry")
        if intent in (None, "done", "question", "not_interested") and no_qty and \
                (re.search(WANTS_TOTAL, t) or re.search(r"\b(bill|total)\b", t)) and \
                (re.search(DONE_WORDS, t) or re.search(r"bata (dena|do|dijiye|dijie)|bhej (dena|do)", t)):
            intent = "done"                         # "bas, bill bata dena": finished, wants the total
            signals.append("wants_total")
        elif intent in (None, "done", "question", "order") and no_qty and re.search(PRICE, t):
            intent = "price_query"                  # "coconut oil ka daam kitna hai?"
        elif intent is None and not products and re.search(READBACK_AGAIN, t):
            intent = "repeat_readback"
        elif intent is None and not products and re.search(MORE_SUGGEST, t):
            intent = "more_suggest"
        if intent == "not_interested" and re.search(r"\b(ye|yeh|ie)( sab| saare| wale| wala)?\b|\bthese\b", t) \
                and not re.search(r"kuch (bhi )?nahi|order nahi|nothing|abhi nahi|kuch nahi", t):
            intent = "deny"                         # "yeh sab nahi chahiye": not these, maybe others
        if intent in ("complaint", "discount_request", "wants_human"):
            signals.append(intent)
            note = note or raw
        if intent == "busy":
            signals.append("busy")
        if intent is None or (intent in ("done",) and products):
            if products:
                intent = "order"
            elif re.search(r"few more|thoda (zyada|aur)|kuch (zyada|aur)|some more", t):
                intent = "order"
                products = [ProductMention(mention=ctx.get("last_product_mention", ""), qty=None)]
            elif re.search(AFFIRM, t) and self._qty_unit(t)[0] is not None and \
                    (ctx.get("pending") in ("qty", "pack", "pack_confirm")):
                intent = "order"                    # "haan, 5 chahiye" answers how many
                q, u = self._qty_unit(t)
                products = [ProductMention(mention="", qty=q, unit=u)]
            elif re.search(AFFIRM, t):
                intent = "affirm"
            elif re.search(DENY, t) and self._qty_unit(t)[0] is not None:
                intent = "order"                    # "nahi, 15 kar do" corrects the quantity
                q, u = self._qty_unit(t)
                products = [ProductMention(mention="", qty=q, unit=u)]
            elif re.search(DENY, t):
                intent = "deny"
            elif re.search(r"(kitna|kitne|price|rate|daam|kya hai|how much)", t):
                intent = "question"
            elif conf < 0.5:
                intent = "unclear"
            else:
                # a bare number answers the agent's last question ("15", "pandrah")
                qty, unit = self._qty_unit(t)
                intent = "order" if qty is not None else "other"
                if qty is not None:
                    products = [ProductMention(mention="", qty=qty, unit=unit)]
        if conf < 0.5:
            intent, products = "unclear", []
        return Turn(intent=intent, products=products, language=lang, confidence=conf,
                    signals=signals, callback_time=cb, note=note)
