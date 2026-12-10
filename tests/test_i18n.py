"""All-language support, offline: generated templates, script detection, a Tamil and a
Telugu call through HybridNLU with a fake LLM, Assamese fallback, voice STT mode."""
import json
import re

import pytest

from agent.catalog import Catalog
from agent.data import DataStore
from agent.harness import Scenario, order_lines, run_scenario
from agent.llm import HybridNLU, LLMNLU
from agent.nlg import (I18N, LANGUAGES, PENDING_TRANSLATION, TemplateResponder, english_source,
                       placeholders)
from agent.nlu import detect_language

_store = DataStore()
_cat = Catalog(_store)

NEW = ["Tamil", "Telugu", "Gujarati", "Marathi", "Kannada", "Malayalam", "Bengali", "Odia"]
FACTS = {"name": "Shop", "label": "Parachute Coconut Oil 500 ml", "qty": 6, "last": 4, "avail": 3,
         "alt": "Parachute Coconut Oil 200 ml", "options": "200 ml, 500 ml", "unit": "box",
         "usual": 5, "time": "5 pm", "price": 176, "brand": "Livon", "mechanic": "cross_category",
         "total": 1056, "moq": 6, "value": "1,056", "items": [{"label": "Parachute Coconut Oil 500 ml", "qty": 6, "last": 4}]}


def test_all_eight_languages_generated_and_valid():
    assert set(NEW) <= LANGUAGES
    src = english_source()
    for lang in NEW:
        ok = [k for k in src if k in I18N[lang]]
        todo = set(src) - PENDING_TRANSLATION                # new lines: English until translated
        assert len(set(ok) & todo) >= len(todo) - 2, (lang, todo - set(ok))   # at most 2 fall back
        assert all(placeholders(I18N[lang][k]) == placeholders(src[k]) for k in ok)


@pytest.mark.parametrize("lang", NEW + ["Hindi", "English", "Assamese"])
def test_every_action_renders_in_every_language(lang):
    r = TemplateResponder()
    for action in [k for k in english_source() if not k.startswith(("item", "rb_item", "pitch_"))]:
        text = r.render(action, FACTS, lang)
        assert text and "{" not in text, (lang, action, text)
    if lang in ("Tamil", "Telugu"):
        assert re.search(r"[஀-౿]", r.render("greet", FACTS, lang))     # own script
    if lang == "Assamese":                                                         # no voice -> Hindi
        assert r.render("greet", FACTS, lang) == r.render("greet", FACTS, "Hindi")


def test_language_from_script():
    assert detect_language("பாராசூட் 10 அனுப்புங்க", "Tamil") == "Tamil"
    assert detect_language("పారాచూట్ 10 పంపండి", "Hindi") == "Telugu"
    assert detect_language("પેરાશૂટ 10 મોકલો", "Gujarati") == "Gujarati"
    assert detect_language("হ্যাঁ", "Assamese") == "Assamese" and detect_language("হ্যাঁ", "Hindi") == "Bengali"
    assert detect_language("हो, पाठवा", "Marathi") == "Marathi" and detect_language("हाँ भेज दो", "Tamil") == "Hindi"
    assert detect_language("Be as itna hi", "Hindi") == "Hindi"        # misheard short line keeps language


LLM_SAYS = {   # utterance (contains) -> JSON a real LLM would return
    "ஆமாம்": dict(intent="affirm"), "பாராசூட்": dict(intent="order", products=[
        {"mention": "Parachute", "pack": "500 ml", "qty": 4}]),
    "போதும்": dict(intent="done"), "வேண்டாம்": dict(intent="deny"),
    "6 ஆக": dict(intent="affirm", confidence=0.3,                 # change at read-back, LLM unsure
                 products=[{"mention": "Parachute", "qty": 6}]),
    "சரி": dict(intent="affirm"),
    "అవును": dict(intent="affirm"), "పారాచూట్": dict(intent="order", products=[
        {"mention": "Parachute", "pack": "500 ml", "qty": 4}]),
    "చాలు": dict(intent="done"), "వద్దు": dict(intent="deny"), "సరే": dict(intent="affirm"),
}


class FakeClient:
    provider, m = "fake", None

    def chat(self, msgs, **k):
        said = msgs[-1]["content"].split("Retailer said: ")[-1]
        for key, d in LLM_SAYS.items():
            if key in said:
                base = {"intent": "other", "products": [], "language": "x", "confidence": 1,
                        "signals": [], "callback_time": None, "note": None}
                return json.dumps({**base, **d}), {}, 1
        return json.dumps({"intent": "other", "products": []}), {}, 1


class FakeLLM(LLMNLU):
    def __init__(self):
        self.c, self.m, self.system = FakeClient(), None, ""


def _run(rid, lines, auto, tmp_path):
    sc = Scenario("I18N", "i18n", rid, lines, lambda s: True, auto=auto)
    return run_scenario(_store, sc, out_dir=tmp_path, nlu=HybridNLU(FakeLLM(), _cat))[1]


def test_tamil_call_orders_and_changes_quantity_in_tamil(tmp_path):
    rid = next(r.rid for r in _store.retailers.values() if r.language == "Tamil" and not r.dnc)
    s = _run(rid, ["ஆமாம்", "பாராசூட் 500 ml 4 அனுப்புங்க", "போதும்"],
             {"cross_sell": "வேண்டாம்", "readback": ["6 ஆக மாத்துங்க", "சரி"]}, tmp_path)
    agent = [t["text"] for t in s.transcript if t["speaker"] == "agent"]
    assert all(re.search(r"[஀-௿]", a) for a in agent), agent     # every reply in Tamil
    assert 0 < order_lines(s).get("P001", 0) <= 6 and s.outcome == "order_placed"
    assert order_lines(s)["P001"] != 4                       # the change at read-back was applied


def test_telugu_call_orders_in_telugu(tmp_path):
    rid = next(r.rid for r in _store.retailers.values() if r.language == "Telugu" and not r.dnc)
    s = _run(rid, ["అవును", "పారాచూట్ 500 ml 4 పంపండి", "చాలు"],
             {"cross_sell": "వద్దు", "readback": "సరే"}, tmp_path)
    assert s.outcome == "order_placed" and s.language == "Telugu"
    assert re.search(r"[ఀ-౿]", s.transcript[-1]["text"])


def test_voice_uses_own_script_for_regional_languages():
    from tests.test_p5_voice import FakeHTTP, _wav
    from agent.voice import SarvamVoice
    http = FakeHTTP(transcript="பாராசூட் 500 ml 10")
    v = SarvamVoice(http=http)
    v.transcribe(_wav(1.0), "Tamil")
    v.transcribe(_wav(1.0), "Hindi")
    assert b"codemix" in http.calls[0][1] and b"ta-IN" in http.calls[0][1]
    assert b"translit" in http.calls[1][1]
