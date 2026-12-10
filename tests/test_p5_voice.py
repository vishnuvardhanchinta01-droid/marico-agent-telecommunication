"""P5 voice layer, offline: Sarvam HTTP is mocked."""
import base64
import io
import json
import wave

from agent.metrics import Metrics
from agent.data import DataStore
from agent.voice import SarvamVoice, lang_code, normalize_transcript, stt_confidence, wav_seconds


def _wav(sec=1.0, rate=16000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes(b"\0\0" * int(sec * rate))
    return buf.getvalue()


class FakeHTTP:
    def __init__(self, transcript="parachute paanch sau milliliter pandrah bhej do"):
        self.calls, self.transcript = [], transcript

    def __call__(self, url, data, headers):
        self.calls.append((url, data, headers))
        if url.endswith("speech-to-text"):
            return {"request_id": "x", "transcript": self.transcript, "language_code": "hi-IN"}
        body = json.loads(data)
        return {"request_id": "y", "audios": [base64.b64encode(_wav(0.5, body["speech_sample_rate"])).decode()]}


def test_language_codes_and_fallback():
    assert lang_code("Hindi") == "hi-IN" and lang_code("telugu") == "te-IN"
    assert lang_code("Klingon") == "hi-IN"                 # unsupported -> Hindi
    assert lang_code("Urdu", for_tts=True) == "hi-IN"      # STT-only language -> Hindi voice


def test_normalize_pack_sizes_only():
    assert normalize_transcript("Parachute paanch sau milliliter Pandara bhej do.") == \
        "Parachute 500 ml Pandara bhej do."
    assert normalize_transcript("saffola gold ek litre ke das") == "saffola gold 1 litre ke das"
    assert normalize_transcript("do sau mil wala") == "200 ml wala"
    assert normalize_transcript("B A S.") == "bas"
    for native in ("ஆமாம், சொல்லுங்க.", "అవును, చెప్పండి.", "Parachute 500 ml 4 அனுப்புங்க."):
        assert normalize_transcript(native) == native          # other scripts left intact


def test_confidence_heuristic():
    assert stt_confidence("") == 0.0 and stt_confidence("...") == 0.0
    assert stt_confidence("hmm") < 0.5 and stt_confidence("haan ji") > 0.5


def test_transcribe_and_synthesize_log_latency_and_cost():
    m = Metrics("P5_test", DataStore().cfg)
    http = FakeHTTP()
    v = SarvamVoice(metrics=m, http=http)
    r = v.transcribe(_wav(3.0), "Hindi")
    assert r.text == "parachute 500 ml pandrah bhej do" and r.confidence > 0.5
    assert abs(r.audio_sec - 3.0) < 0.01
    body = http.calls[0][1]
    assert b'name="model"\r\n\r\nsaaras:v4' in body and b"hi-IN" in body and b"keyterms" in body
    audio, _ = v.synthesize("Theek hai, note kar liya.", "Tamil")
    tts_body = json.loads(http.calls[1][1])
    assert tts_body["language_code"] == "ta-IN" and tts_body["model"] == "bulbul:v4-flash"
    assert tts_body["speech_sample_rate"] == 8000 and wav_seconds(audio) > 0.4
    assert {"stt_sarvam", "tts_sarvam"} <= set(m.latency_summary())
    c = m.cost_summary()["lines"]
    assert abs(c["stt_per_minute"]["usage"] - 0.05) < 0.001                 # 3 s = 0.05 min
    assert c["tts_per_1k_chars"]["usage"] == len("Theek hai, note kar liya.")


def test_blank_transcript_means_ask_again(tmp_path):
    from agent.catalog import Catalog
    from agent.harness import Scenario, run_scenario
    v = SarvamVoice(http=FakeHTTP(transcript=""))
    r = v.transcribe(_wav(1.0), "Hindi")
    assert r.confidence < 0.5
    store = DataStore()
    sc = Scenario("V1", "blank audio", "R003", ["haan", r.text or "", "bas"], lambda s: True,
                  stt={1: r.confidence})
    ok, s = run_scenario(store, sc, out_dir=tmp_path)
    assert "repeat_please" in [t["action"] for t in s.transcript if t["speaker"] == "agent"]
