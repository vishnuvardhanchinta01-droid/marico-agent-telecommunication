"""P6 demo screen. Start:  .venv/bin/python scripts/demo.py   then open http://localhost:8765

Offline mode (default) = rule-based understanding, no API calls, no cost.
Live mode = Sarvam understanding; the mic button adds Sarvam speech-to-text and text-to-speech.
"""
import argparse
import json
import sys
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent.demo_app import DemoApp  # noqa: E402
from agent import harness_api as HAPI  # noqa: E402

PAGE = ROOT / "static" / "demo.html"
HARNESS = ROOT / "static" / "harness.html"
LOCK = threading.Lock()


def make_handler(app: DemoApp):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):          # keep the console quiet
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            u = urlparse(self.path)
            if u.path in ("/", "/index.html"):
                return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if u.path in ("/harness", "/harness.html"):
                return self._send(200, HARNESS.read_bytes(), "text/html; charset=utf-8")
            if u.path == "/api/h/scenarios":
                return self._send(200, HAPI.scenario_list(app.store))
            if u.path == "/api/h/metrics":
                return self._send(200, HAPI.metrics())
            if u.path == "/api/retailers":
                return self._send(200, app.retailers())
            if u.path == "/api/scenarios":
                return self._send(200, app.scenario_list())
            if u.path == "/api/view":
                cid = parse_qs(u.query).get("call_id", [""])[0]
                return self._send(200, app.view(cid)) if cid in app.calls else self._send(404, {"error": "no call"})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            u = urlparse(self.path)
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            try:
                with LOCK:                   # one engine; calls are short, keep it simple
                    if u.path == "/api/voice":
                        q = parse_qs(u.query)
                        return self._send(200, app.voice_turn(q["call_id"][0], raw,
                                                              q.get("filename", ["turn.webm"])[0]))
                    body = json.loads(raw or b"{}")
                    if u.path == "/api/start":
                        return self._send(200, app.start(body["rid"], body.get("mode", "offline")))
                    if u.path == "/api/turn":
                        return self._send(200, app.turn(body["call_id"], body["text"]))
                    if u.path == "/api/replay":
                        return self._send(200, app.replay(body["sid"]))
                    if u.path == "/api/silence":
                        return self._send(200, app.silence(body["call_id"], float(body.get("seconds", 15))))
                    if u.path == "/api/hangup":
                        return self._send(200, app.hangup(body["call_id"]))
                    if u.path == "/api/reset_stock":
                        return self._send(200, app.reset_stock())
                    if u.path == "/api/h/run":
                        return self._send(200, HAPI.run_sid(app.store, body["sid"]))
                    if u.path == "/api/h/custom":
                        r = HAPI.run_custom(app.store, body["retailer"], body["lines"], body.get("expect") or {},
                                         body.get("name") or "Custom scenario")
                        if body.get("save"):
                            sid = HAPI.new_sid()
                            HAPI.save_custom({"sid": sid, "name": body.get("name") or f"Custom {sid}",
                                           "retailer": body["retailer"], "lines": r and
                                           [l.strip() for l in (body["lines"].splitlines() if isinstance(body["lines"], str) else body["lines"]) if l.strip()],
                                           "expect": body.get("expect") or {}})
                            r["sid"], r["saved"] = sid, True
                        return self._send(200, r)
                    if u.path == "/api/speak":
                        return self._send(200, app.speak(body["call_id"], body["text"]))
                self._send(404, {"error": "not found"})
            except KeyError as e:
                self._send(400, {"error": f"missing or unknown: {e}"})
            except Exception as e:           # noqa: BLE001  shown on the page, not a crash
                traceback.print_exc()
                self._send(500, {"error": str(e)[:300]})
    return H


def serve(port=8765, open_browser=True, app=None):
    app = app or DemoApp()
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    url = f"http://localhost:{port}"
    print(f"Demo running at {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return srv


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    serve(a.port, not a.no_browser)
