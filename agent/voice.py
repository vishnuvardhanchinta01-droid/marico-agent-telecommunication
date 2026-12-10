"""P5 voice layer: Sarvam speech-to-text (saaras:v4) and text-to-speech (bulbul:v4-flash).

Business logic never lives here: audio in -> text + confidence, text -> audio out.
Latency goes to Metrics as stt_sarvam / tts_sarvam, cost as stt_per_minute / tts_per_1k_chars
(prices in config.yaml costs_inr).
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
import wave
from dataclasses import dataclass

from . import http_pool
from .llm import load_env
from .nlu import NUM_WORDS

STT_URL = "https://api.sarvam.ai/speech-to-text"
TTS_URL = "https://api.sarvam.ai/text-to-speech"

LANG_CODES = {"Hindi": "hi-IN", "English": "en-IN", "Tamil": "ta-IN", "Telugu": "te-IN",
              "Kannada": "kn-IN", "Malayalam": "ml-IN", "Marathi": "mr-IN", "Gujarati": "gu-IN",
              "Bengali": "bn-IN", "Punjabi": "pa-IN", "Odia": "od-IN", "Assamese": "as-IN",
              "Urdu": "ur-IN"}
TTS_LANGS = {"hi-IN", "en-IN", "ta-IN", "te-IN", "kn-IN", "ml-IN", "mr-IN", "gu-IN", "bn-IN",
             "pa-IN", "od-IN"}


# domain words that are short or brand names: help saaras:v4 hear "bas", not "base"
KEYTERMS = ["Parachute", "Saffola", "Livon", "Set Wet", "Nihar", "Advansed", "Saffola Gold",
            "Saffola Oats", "haan", "nahi", "bas", "ml", "litre", "pieces", "bhej do"]


def lang_code(language: str | None, for_tts: bool = False) -> str:
    """Retailer language name -> Sarvam code; unsupported languages fall back to Hindi."""
    code = LANG_CODES.get((language or "").strip().title(), "hi-IN")
    if for_tts and code not in TTS_LANGS:
        return "hi-IN"
    return code


def wav_seconds(data: bytes) -> float:
    try:
        with wave.open(io.BytesIO(data)) as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except (wave.Error, EOFError):
        return len(data) / 32000.0          # unknown container: assume 16 kHz 16-bit mono


SIZE_UNITS = {"milliliter": "ml", "millilitre": "ml", "ml": "ml", "mil": "ml", "mal": "ml", "ems": "ml", "litre": "litre",
              "liter": "litre", "ltr": "litre", "gram": "g", "grams": "g", "gm": "g", "kilo": "kg",
              "kilogram": "kg", "kg": "kg"}
_NUM = {**NUM_WORDS, "sau": 100, "so": 100, "hazaar": 1000, "hazar": 1000, "hundred": 100,
        "aadha": 0.5, "dedh": 1.5}


MISHEARD = {r"^(beas|bus|baas|bass|bas s|base|be|bes|be s|vas|was)[.!]?$": "bas", r"^(bas|base|be s) (bil+ ?bata (do|two|to)|bill bata do)[.!]?$": "bas, bill bata do", r"^(hain|hai|ha)[.!]?$": "haan"}


BAS_SOUNDS = {"bas", "bass", "base", "bases", "beas", "beass", "beeas", "bes", "be", "bus", "baas", "vas", "was",
              "bash", "basse", "bais", "bees", "bis", "buzz", "bos", "boss", "bys", "beys", "baes", "bej", "baj", "bhej", "bez", "bedge"}


def _bas_like(text: str) -> str | None:
    """speech-to-text spells a short "bas" many ways ("Be as", "bas S.", "Base", "Beas")."""
    low = re.sub(r"[^a-z ]", " ", text.lower()).split()
    for n in (3, 2, 1):
        head = "".join(low[:n])
        if head in BAS_SOUNDS or (n > 1 and head.rstrip("s") in BAS_SOUNDS and len(head) <= 6):
            rest = " ".join(low[n:])
            if not rest:
                return "bas"
            if re.search(r"bil", rest):
                return "bas, bill bata do"
            return None
    return None


def normalize_transcript(text: str) -> str:
    t = text.strip()
    if re.fullmatch(r"[A-Za-z .,!?]+", t or "x") and len(t) <= 30 and (b := _bas_like(t)):
        return b
    for rx, rep in MISHEARD.items():        # one-word answers speech-to-text often mishears
        if re.match(rx, t.lower()):
            return rep
    return _normalize_sizes(text)


def _normalize_sizes(text: str) -> str:
    """saaras translit spells pack sizes out ("paanch sau milliliter"); the order engine
    and the NLU size checks need digits ("500 ml"). Only number words directly before a
    size unit are rewritten; order quantities are left for the NLU."""
    def value(words):
        total, cur = 0.0, 0.0
        for w in words:
            v = _NUM[w.lower()]
            if v in (100, 1000):
                cur = (cur or 1) * v
                if v == 1000:
                    total, cur = total + cur, 0.0
            else:
                cur += v
        return total + cur

    nums = "|".join(sorted(map(re.escape, _NUM), key=len, reverse=True))
    units = "|".join(sorted(map(re.escape, SIZE_UNITS), key=len, reverse=True))
    rx = re.compile(rf"(?<![A-Za-z])((?:(?:{nums})\s+)+)({units})(?![A-Za-z])", re.I)
    # only ASCII words are touched, so other scripts (Tamil vowel signs etc.) stay intact
    text = rx.sub(lambda mo: f"{value(mo.group(1).split()):g} {SIZE_UNITS[mo.group(2).lower()]}", text or "")
    text = re.sub(r"^\s*base\b(?=\s+itna)", "bas", text, flags=re.I)       # "base itna hi" = "bas itna hi"
    return re.sub(r"^\s*b\.?\s*a?\.?\s*s\b\.?", "bas", text, flags=re.I)   # spelled-out "B A S"


@dataclass
class STTResult:
    text: str
    confidence: float
    language_code: str | None
    ms: float
    audio_sec: float


def stt_confidence(text: str) -> float:
    """Sarvam REST returns no confidence, so score the transcript itself: empty or
    punctuation-only text is unusable (ask to repeat), a lone filler is weak."""
    words = re.findall(r"\w+", text or "")
    if not words:
        return 0.0
    if len(words) == 1 and words[0].lower() in {"hmm", "umm", "uh", "aa", "haa"}:
        return 0.4
    return 0.9


def _http(url: str, data: bytes, headers: dict, timeout: int = 20) -> dict:
    return json.loads(http_pool.post(url, data, headers, timeout))


def speech_chunks(text: str, first_max: int = 45, max_len: int = 80) -> list[str]:
    """Split a reply for speaking: a short first piece so audio starts quickly, then
    sentence/clause pieces that can be synthesised in parallel and played in order."""
    parts = [p.strip() for p in re.split(r"(?<=[.?!।])\s+", text.strip()) if p.strip()]
    out = []
    for p in parts:
        limit = first_max if not out else max_len
        while len(p) > limit:
            cut = max(p.rfind(", ", 0, limit), p.rfind(": ", 0, limit))
            if cut < (8 if not out else 20):
                break
            out.append(p[:cut + 1].strip())
            p = p[cut + 1:].strip()
            limit = max_len
        out.append(p)
    # glue tiny pieces ("Dhanyavaad.") to the next one so there is no stutter
    merged = []
    for p in out:
        cap = first_max if len(merged) == 1 else max_len
        if merged and (len(merged[-1]) < 25 or len(p) < 15) and len(merged[-1]) + len(p) < cap:
            merged[-1] = f"{merged[-1]} {p}"
        else:
            merged.append(p)
    if len(merged) > 1 and len(merged[0]) > first_max + 10:      # keep the first piece short
        head = merged[0]
        cut = max(head.rfind(", ", 0, first_max), head.rfind(": ", 0, first_max), head.rfind(". ", 0, first_max))
        if cut >= 8:
            merged[0:1] = [head[:cut + 1].strip(), head[cut + 1:].strip()]
    elif len(merged) == 1 and len(merged[0]) > first_max + 10:
        head = merged[0]
        cut = max(head.rfind(", ", 0, first_max), head.rfind(": ", 0, first_max), head.rfind(". ", 0, first_max))
        if cut >= 8:
            merged = [head[:cut + 1].strip(), head[cut + 1:].strip()]
    return merged or [text]


class SarvamVoice:
    def __init__(self, metrics=None, stt_model: str = "saaras:v4", tts_model: str = "bulbul:v4-flash",
                 speaker: str | None = None, stt_mode: str = "translit", sample_rate: int = 8000,
                 pace: float = 1.1, http=None):
        load_env()
        self.key = os.environ.get("SARVAM_API_KEY")
        if not self.key and http is None:
            raise RuntimeError("SARVAM_API_KEY not set (.env or environment)")
        self.m, self.http = metrics, http or _http
        self.stt_model, self.tts_model, self.speaker = stt_model, tts_model, speaker
        self.stt_mode, self.rate, self.pace = stt_mode, sample_rate, pace

    def _call(self, url, data, headers):
        for attempt in range(3):
            try:
                return self.http(url, data, {"api-subscription-key": self.key or "", **headers})
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503) and attempt < 2:
                    time.sleep(0.4 * (attempt + 1))          # short: a caller is waiting
                    continue
                raise RuntimeError(f"sarvam voice HTTP {e.code}: {e.read().decode()[:200]}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if attempt < 2:
                    time.sleep(0.4 * (attempt + 1))
                    continue
                raise RuntimeError(f"sarvam voice network error: {e}") from None

    # ------------------------------------------------------------------ speech to text
    def transcribe(self, audio: bytes, language: str | None = None, filename: str = "turn.wav") -> STTResult:
        code = lang_code(language)
        # Hindi/English: Roman Hinglish (the rule NLU reads it). Other languages: own script with
        # digits for numbers ("codemix"), which the LLM reads and the quantity checks rely on.
        mode = self.stt_mode if code in ("hi-IN", "en-IN") else "codemix"
        fields = {"model": self.stt_model, "language_code": code, "mode": mode}
        if self.stt_model == "saaras:v4":
            fields["keyterms"] = json.dumps(KEYTERMS)
        b = uuid.uuid4().hex
        body = b"".join(
            [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
             for k, v in fields.items()]
            + [f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
               f'Content-Type: audio/wav\r\n\r\n'.encode() + audio + b"\r\n", f"--{b}--\r\n".encode()])
        t0 = time.perf_counter()
        d = self._call(STT_URL, body, {"Content-Type": f"multipart/form-data; boundary={b}"})
        ms = (time.perf_counter() - t0) * 1000
        text = normalize_transcript((d.get("transcript") or "").strip())
        sec = wav_seconds(audio)
        if self.m:
            self.m.add_timing("stt_sarvam", ms)
            self.m.add_usage("stt_per_minute", sec / 60)
        return STTResult(text, stt_confidence(text), d.get("language_code"), ms, sec)

    # ------------------------------------------------------------------ text to speech
    def synthesize(self, text: str, language: str | None = None) -> tuple[bytes, float]:
        body = {"text": text[:2500], "language_code": lang_code(language, for_tts=True),
                "model": self.tts_model, "speech_sample_rate": self.rate, "pace": self.pace}
        if self.speaker:
            body["speaker"] = self.speaker
        t0 = time.perf_counter()
        d = self._call(TTS_URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
        ms = (time.perf_counter() - t0) * 1000
        audio = base64.b64decode((d.get("audios") or [""])[0])
        if self.m:
            self.m.add_timing("tts_sarvam", ms)
            self.m.add_usage("tts_per_1k_chars", len(body["text"]))
        return audio, ms
