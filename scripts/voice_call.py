"""P5: voice call loop. Audio -> Sarvam STT -> CallSession.turn -> Sarvam TTS -> speaker.

  python scripts/voice_call.py --roundtrip               # automated: TTS-made retailer audio, no mic
  python scripts/voice_call.py --roundtrip --runs 3      # repeat for steadier latency numbers
  python scripts/voice_call.py --wav a.wav b.wav         # your own recordings, one per turn
  python scripts/voice_call.py --mic                     # live: Enter to talk, Enter to stop

Per-turn latency = STT + understanding/engine + TTS (end of retailer speech -> agent audio ready).
Barge-in (mic mode): pressing Enter while the agent is speaking stops playback and starts listening.
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.catalog import Catalog  # noqa: E402
from agent.data import DataStore  # noqa: E402
from agent.dialogue import CallSession  # noqa: E402
from agent.metrics import Metrics  # noqa: E402
from agent.nlg import TemplateResponder  # noqa: E402
from agent.nlu import RuleNLU  # noqa: E402
from agent.orders import OrderBook, Policy, StockLedger  # noqa: E402
from agent.planner import make_brief, plan_calls  # noqa: E402
from agent.voice import SarvamVoice  # noqa: E402

REPORTS = ROOT / "reports"
TARGET_P50_MS, TARGET_P95_MS = 1500, 2500

# retailer lines for the automated round trip (spoken by TTS, heard back by STT)
ROUNDTRIP = [
    ["haan ji, bol raha hoon", "parachute 500 ml pandrah bhej do", "bas itna hi"],
    ["haan", "saffola gold ek litre ke das bhej do", "aur parachute do sau ml ke chhe", "bas itna hi"],
    ["haan", "abhi busy hoon, shaam paanch baje call karna"],
]


LANG_TRIPS = {   # one short order call per language: lines, cross-sell answer, read-back answer
    "Tamil": (["ஆமாம், சொல்லுங்க", "பாராசூட் 500 ml 4 அனுப்புங்க", "போதும்"], "வேண்டாம்", "சரி, ஆர்டர் பண்ணுங்க"),
    "Telugu": (["అవును, చెప్పండి", "పారాచూట్ 500 ml 4 పంపండి", "చాలు"], "వద్దు", "సరే, ఆర్డర్ చేయండి"),
}


def words(t):
    return re.findall(r"[a-z0-9]+", (t or "").lower())


def wer(ref, hyp):
    r, h = words(ref), words(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
    return d[len(h)] / max(1, len(r))


class Player:
    def __init__(self, enabled):
        self.enabled, self.p = enabled, None

    def play(self, audio: bytes):
        if not self.enabled or not audio:
            return
        f = Path(tempfile.mkstemp(suffix=".wav")[1])
        f.write_bytes(audio)
        self.p = subprocess.Popen(["afplay", str(f)])

    def stop(self):                     # barge-in
        if self.p and self.p.poll() is None:
            self.p.terminate()
            return True
        return False

    def wait(self):
        if self.p:
            self.p.wait()


def record_mic(path: Path) -> bytes:
    input("   [Enter] to speak > ")
    p = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-y", "-f", "avfoundation", "-i", ":0",
                          "-ac", "1", "-ar", "16000", str(path)], stdin=subprocess.PIPE)
    input("   ... speaking, [Enter] to stop > ")
    p.communicate(b"q")
    return path.read_bytes() if path.exists() else b""


POOL = ThreadPoolExecutor(4)


def speak(voice, text, language):
    """Sentence pipelining: synthesize all sentences at once, return when the FIRST is ready
    (that is when the agent starts talking); the rest finish while it plays."""
    parts = [p for p in re.split(r"(?<=[.?!\u0964])\s+", text.strip()) if p] or [text]
    futs = [POOL.submit(voice.synthesize, p, language) for p in parts]
    first, _ = futs[0].result()
    return first, futs[1:]


def make_session(store, rid, nlu, m, out, call_id):
    plan = plan_calls(store)
    brief = make_brief(store, plan, rid)
    ledger = StockLedger(store)
    return CallSession(call_id, brief, store, ledger, Policy(store, ledger), OrderBook(out / "orders"),
                       Catalog(store), nlu, TemplateResponder(), m, out / "calls")


def run_call(store, rid, voice, nlu, m, out, call_id, source, player, log, auto=None):
    s = make_session(store, rid, nlu, m, out, call_id)
    pref = store.retailers[rid].language
    agent_text = s.start()
    audio, _ = voice.synthesize(agent_text, s.language)
    print(f"agent: {agent_text}")
    player.play(audio)
    sec_audio = 0.0
    queue, i = list(source), -1
    while s.state != "closed" and s.turns < 14:
        i += 1
        last = s.transcript[-1].get("action") if s.transcript else None
        if callable(auto) and last in ("cross_sell", "readback"):
            item = auto(last)                  # answer what the agent actually asked
        elif queue:
            item = queue.pop(0)
        else:
            break
        if item == "MIC":
            barged = player.stop()
            if barged:
                m.values["barge_ins"] = m.values.get("barge_ins", 0) + 1
            wav = record_mic(out / f"{call_id}_{i}.wav")
            ref = None
        else:
            player.wait()
            ref, wav = item
        sec_audio += voice_seconds(wav)
        t0 = time.perf_counter()
        stt = voice.transcribe(wav, pref if i == 0 else s.language)
        t1 = time.perf_counter()
        r = s.turn(stt.text, stt.confidence)
        t2 = time.perf_counter()
        first_audio, rest = speak(voice, r["reply"], s.language) if r["reply"] else (b"", [])
        t3 = time.perf_counter()                               # agent can start speaking here
        reply_audio = [first_audio] + [f.result()[0] for f in rest]
        m.add_timing("turn_understand_and_engine", (t2 - t1) * 1000)
        m.add_timing("tts_first_audio", (t3 - t2) * 1000)
        m.add_timing("turn_end_to_end", (t3 - t0) * 1000)
        row = {"call": call_id, "heard": stt.text, "conf": stt.confidence, "reply": r["reply"],
               "stt_ms": round(stt.ms), "nlu_engine_ms": round((t2 - t1) * 1000),
               "tts_first_audio_ms": round((t3 - t2) * 1000), "e2e_ms": round((t3 - t0) * 1000)}
        if ref is not None:
            row["said"], row["wer"] = ref, round(wer(ref, stt.text), 2)
        log.append(row)
        print(f"retailer: {stt.text!r}  (stt {row['stt_ms']} ms)" + (f"  said {ref!r}" if ref else ""))
        print(f"agent: {r['reply']}  [e2e {row['e2e_ms']} ms]")
        for chunk in reply_audio:
            player.wait()
            player.play(chunk)
    player.wait()
    sm = s.summary()
    sm["retailer_audio_sec"] = round(sec_audio, 1)
    return sm


def voice_seconds(wav):
    from agent.voice import wav_seconds
    return wav_seconds(wav)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--retailer", default=None, help="retailer id (default: first eligible Hindi)")
    ap.add_argument("--roundtrip", action="store_true")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--wav", nargs="*")
    ap.add_argument("--mic", action="store_true")
    ap.add_argument("--nlu", default="sarvam", help="sarvam|rule")
    ap.add_argument("--play", action="store_true", help="play audio in --roundtrip/--wav mode")
    ap.add_argument("--lang", help="one short round-trip call in this language (Tamil, Telugu)")
    a = ap.parse_args()
    REPORTS.mkdir(exist_ok=True)
    store = DataStore()
    m = Metrics("P5_voice", store.cfg)
    voice = SarvamVoice(metrics=m)
    if a.nlu == "rule":
        nlu = RuleNLU(Catalog(store))
    else:
        from agent.llm import ChatClient, HybridNLU, LLMNLU
        nlu = HybridNLU(LLMNLU(ChatClient("sarvam", metrics=m, tag="nlu"), store, m), Catalog(store), m)
    plan = plan_calls(store)
    rid = a.retailer or next(r for r in plan.eligible if store.retailers[r].language == "Hindi")
    out = Path(tempfile.mkdtemp())
    log, calls = [], []
    player = Player(a.play or a.mic)
    if a.lang:
        rid = a.retailer or next(r for r in plan.eligible if store.retailers[r].language == a.lang)
        gen = SarvamVoice()
        lines, xs, rb = LANG_TRIPS[a.lang]
        answers = {"cross_sell": (xs, gen.synthesize(xs, a.lang)[0]), "readback": (rb, gen.synthesize(rb, a.lang)[0])}
        src = [(t, gen.synthesize(t, a.lang)[0]) for t in lines]
        calls.append(run_call(store, rid, voice, nlu, m, out, f"VOICE_{a.lang.upper()}", src, player, log,
                              auto=answers.get))
        m.phase = f"P5_voice_{a.lang}"
    elif a.mic:
        calls.append(run_call(store, rid, voice, nlu, m, out, "VOICE_MIC", ["MIC"] * 12, player, log))
    elif a.wav:
        src = [(None, Path(p).read_bytes()) for p in a.wav]
        calls.append(run_call(store, rid, voice, nlu, m, out, "VOICE_WAV", src, player, log))
    else:                                          # --roundtrip (default)
        gen = SarvamVoice()                        # makes the retailer's test audio; not timed or costed
        answers = {"cross_sell": ("nahi", gen.synthesize("nahi", "Hindi")[0]),
                   "readback": ("haan ji, confirm", gen.synthesize("haan ji, confirm", "Hindi")[0])}
        for run in range(a.runs):
            for k, lines in enumerate(ROUNDTRIP):
                src = [(t, gen.synthesize(t, "Hindi")[0]) for t in lines]
                calls.append(run_call(store, rid, voice, nlu, m, out, f"VOICE_RT{run}{k}", src, player, log,
                                      auto=answers.get))
    lat = m.latency_summary()
    e2e = lat.get("turn_end_to_end", {})
    cost = m.cost_summary()
    m.set("calls", len(calls))
    m.set("outcomes", [c["outcome"] for c in calls])
    m.set("turns", len(log))
    m.set("stt_word_error_rate_mean", round(sum(r["wer"] for r in log if "wer" in r)
                                            / max(1, sum("wer" in r for r in log)), 3))
    m.set("stt_low_confidence_turns", sum(r["conf"] < 0.5 for r in log))
    m.set("e2e_meets_target", {"p50<1500": (e2e.get("p50_ms") or 1e9) < TARGET_P50_MS,
                               "p95<2500": (e2e.get("p95_ms") or 1e9) < TARGET_P95_MS})
    if cost["total_inr"] is not None and calls:
        m.set("voice_and_llm_cost_per_call_inr", round(cost["total_inr"] / len(calls), 3))
    m.note("Round trip: retailer audio is Sarvam TTS (clean); real 8 kHz shop audio will be harder.")
    m.note("End-to-end = STT + understanding/engine + TTS of the first sentence (sentences are "
           "synthesized in parallel; the rest finish while the first plays). 8 kHz telephony audio.")
    m.save()
    (REPORTS / f"p5_voice_turns{'_' + a.lang if a.lang else ''}.json").write_text(json.dumps(log, indent=2, ensure_ascii=False))
    print(json.dumps({k: lat.get(k) for k in ("stt_sarvam", "turn_understand_and_engine", "tts_first_audio", "tts_sarvam",
                                              "turn_end_to_end")}, indent=1))
    print("cost", cost["total_inr"], "per call", m.values.get("voice_and_llm_cost_per_call_inr"),
          "WER", m.values["stt_word_error_rate_mean"], "outcomes", m.values["outcomes"])


if __name__ == "__main__":
    main()
