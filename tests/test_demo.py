"""P6 demo server endpoints, offline (rule NLU, fake voice: no API calls)."""
import json
import threading
import urllib.request

import pytest

from agent.demo_app import DemoApp
from agent.voice import STTResult
from scripts.demo import ThreadingHTTPServer, make_handler


class FakeVoice:
    def __init__(self):
        self.heard = "parachute 500 ml 10 bhej do"

    def transcribe(self, audio, language=None, filename="turn.wav"):
        return STTResult(self.heard, 0.9, language or "hi-IN", 0.0, 1.0)

    def synthesize(self, text, language=None):
        return b"RIFFfake", 1.0


@pytest.fixture(scope="module")
def srv():
    app = DemoApp(voice=FakeVoice())
    s = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_address[1]}", app
    s.shutdown()


def call(base, path, body=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(base + path, data=data, method="POST" if data is not None else "GET",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read()) if "json" in r.headers["Content-Type"] else r.read()
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_page_and_lists(srv):
    base, _ = srv
    code, page = call(base, "/")
    assert code == 200 and b"Telecalling" in page
    code, rs = call(base, "/api/retailers")
    assert code == 200 and len(rs) == 100 and {"language", "segment", "dnc"} <= set(rs[0])
    code, ss = call(base, "/api/scenarios")
    assert any(s["sid"] == "CS01" for s in ss) and any(s["sid"] == "SP04" for s in ss)


def test_text_call_to_order(srv):
    base, _ = srv
    _, v = call(base, "/api/start", {"rid": "R003"})
    cid = v["call_id"]
    assert v["state"] != "closed" and v["brief"]["lines"] and v["transcript"][0]["speaker"] == "agent"
    for say in ["haan", "parachute 500 ml 4 bhej do", "bas", "nahi", "haan"]:
        code, v = call(base, "/api/turn", {"call_id": cid, "text": say})
        assert code == 200
    assert v["outcome"] == "order_placed" and v["order"] and v["cost_inr"] == 0
    assert any(c["sku"] == "P001" for c in v["cart"])


def test_voice_turn_returns_audio(srv):
    base, _ = srv
    _, v = call(base, "/api/start", {"rid": "R003"})
    code, v = call(base, f"/api/voice?call_id={v['call_id']}&filename=t.webm", raw=b"\x00" * 100)
    assert code == 200 and v["heard"].startswith("parachute") and v["audio"]
    assert {"stt_ms", "tts_ms", "e2e_ms"} <= set(v["latency"])


def test_replay_offline_passes(srv):
    base, _ = srv
    for sid in ("CS01", "SP04"):
        code, r = call(base, "/api/replay", {"sid": sid})
        assert code == 200 and r["pass"], (sid, r["steps"][-1]["transcript"])
        assert len(r["steps"]) > 1


def test_dnc_retailer_not_called(srv):
    base, app = srv
    rid = next(r.rid for r in app.store.retailers.values() if r.dnc)
    _, v = call(base, "/api/start", {"rid": rid})
    assert v["state"] == "closed" and not any(t["speaker"] == "agent" for t in v["transcript"])


def test_bad_requests(srv):
    base, _ = srv
    assert call(base, "/api/start", {"rid": "NOPE"})[0] == 400
    assert call(base, "/api/turn", {"call_id": "X", "text": "hi"})[0] == 400
    assert call(base, "/api/view?call_id=X")[0] == 404


def test_live_mode_survives_llm_outage():
    """NFR-07: with the LLM down (e.g. out of credits) the call continues on rule understanding."""
    from agent.llm import HybridNLU, LLMNLU

    class Down:
        provider, m = "down", None

        def chat(self, *a, **k):
            raise RuntimeError("sarvam HTTP 402: No credits available.")

    class DownNLU(LLMNLU):
        def __init__(self):
            self.c, self.m, self.system = Down(), None, ""

    app = DemoApp(voice=FakeVoice(), llm_nlu_factory=lambda m: HybridNLU(DownNLU(), app.cat, m))
    v = app.start("R003", "live")
    for say in ["haan", "parachute 500 ml 4 bhej do", "bas", "nahi", "haan"]:
        v = app.turn(v["call_id"], say)
    assert v["outcome"] == "order_placed" and "402" in v["llm_outage"]


def test_harness_endpoints_offline(tmp_path, monkeypatch):
    import json as _j
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer
    from agent import harness_api as H
    monkeypatch.setattr(H, "CUSTOM", tmp_path / "custom.json")
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("demo_srv", Path(__file__).resolve().parents[1] / "scripts" / "demo.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), mod.make_handler(DemoApp()) if hasattr(mod, "make_handler") else None)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def get(p):
        return urllib.request.urlopen(base + p).read()

    def post(p, b):
        r = urllib.request.Request(base + p, _j.dumps(b).encode(), {"Content-Type": "application/json"})
        return _j.loads(urllib.request.urlopen(r).read())
    try:
        assert b"Test harness" in get("/harness")
        rows = _j.loads(get("/api/h/scenarios"))
        assert len([r for r in rows if not r["custom"]]) == 23
        r = post("/api/h/run", {"sid": "CS01"})
        assert r["pass"] and r["turns"] and all(c["ok"] for c in r["checks"])
        c = post("/api/h/custom", {"retailer": "R003", "lines": "haan\nparachute 500 ml 10 bhej do\nbas\nnahi\nhaan",
                                   "expect": {"order_placed": True, "forbidden": "Nihar", "max_qty": 10}, "save": True,
                                   "name": "test"})
        assert c["pass"] and c["saved"] and c["sid"] == "CU01"
        assert any(r["sid"] == "CU01" for r in _j.loads(get("/api/h/scenarios")))
        assert post("/api/h/run", {"sid": "CU01"})["pass"]
        bad = post("/api/h/custom", {"retailer": "R003", "lines": "haan\nparachute 500 ml 10\nbas\nnahi\nhaan",
                                     "expect": {"order_placed": False}})
        assert not bad["pass"]                                # a wrong expectation is shown as a failure
    finally:
        srv.shutdown()
