"""One-off: translate the English reply templates into the other supported languages.

  python scripts/gen_templates.py                 # all missing languages, one LLM call each
  python scripts/gen_templates.py --only Tamil    # just one

Writes agent/templates_i18n.json for native-speaker review. Placeholders ({label}, {qty} ...)
are checked; any line that loses or invents one falls back to English at render time.
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.data import DataStore  # noqa: E402
from agent.llm import ChatClient, _json  # noqa: E402
from agent.metrics import Metrics  # noqa: E402
from agent.nlg import I18N_FILE, english_source, placeholders  # noqa: E402

LANGS = ["Tamil", "Telugu", "Gujarati", "Marathi", "Kannada", "Malayalam", "Bengali", "Odia"]

PROMPT = """Translate these phone-call lines of a polite sales assistant (calling small Indian
kirana shops for Marico) from English into natural spoken {lang}, written in {lang} script.
Rules: keep every {{placeholder}} exactly as it is (same name, same braces); keep brand and
company names (Marico) and the words "ml", "kg", "litre" in Latin letters; keep it short,
warm and respectful, like a real sales rep on the phone; numbers stay as placeholders.
Return ONLY a JSON object with exactly the same keys.

{src}"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only")
    ap.add_argument("--chunk", type=int, default=0, help="lines per call (0 = all in one call)")
    ap.add_argument("--no-json-mode", action="store_true")
    ap.add_argument("--keys", help="comma list: translate only these lines and merge (e.g. new lines)")
    a = ap.parse_args()
    store = DataStore()
    m = Metrics("templates_i18n", store.cfg)
    client = ChatClient("sarvam", metrics=m, tag="i18n")
    src = english_source()
    if a.keys:
        src = {k: v for k, v in src.items() if k in a.keys.split(",")}
    out = json.loads(I18N_FILE.read_text()) if I18N_FILE.exists() else {}
    for lang in ([a.only] if a.only else LANGS):
        if lang in out and not a.only and not a.keys:
            print(lang, "exists, skipped")
            continue
        keys, d, ms = list(src), {}, 0.0
        chunks = [keys] if not a.chunk else [keys[i:i + a.chunk] for i in range(0, len(keys), a.chunk)]
        for ks in chunks:                    # long scripts (Odia) can overflow one reply
            part = {k: src[k] for k in ks}
            for attempt in range(2):         # retry once if the reply is cut short or left in English
                text, _, t = client.chat([{"role": "user", "content": PROMPT.format(
                    lang=lang, src=json.dumps(part, ensure_ascii=False, indent=0))}],
                    max_tokens=6000, temperature=0.2, json_mode=not a.no_json_mode)
                ms += t
                try:
                    got = _json(text)
                except ValueError:
                    got = {}
                good = {k: v for k, v in got.items() if k in part and isinstance(v, str)
                        and re.search(r"[^\x00-\x7F]", re.sub(r"\{\w+\}", "", v))}
                if len(good) >= len(part) - 1:
                    break
                print(f"  {lang}: chunk {len(good)}/{len(part)} translated, retrying" if attempt == 0 else
                      f"  {lang}: chunk still {len(good)}/{len(part)}")
            d.update(good)
        bad = [k for k, v in src.items() if k not in d or placeholders(d[k]) != placeholders(v)]
        out[lang] = {**(out.get(lang, {}) if a.keys else {}), **{k: v for k, v in d.items() if k in src
                                                                 and placeholders(v) == placeholders(src[k])}}
        print(f"{lang}: {len(d)}/{len(src)} lines, {len(bad)} with placeholder problems "
              f"{bad[:6]} ({ms:.0f} ms)")
        I18N_FILE.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print("spend INR", m.cost_summary()["total_inr"], "tokens", m.values.get("tokens_i18n_sarvam"))


if __name__ == "__main__":
    main()
