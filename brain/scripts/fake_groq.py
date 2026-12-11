"""A fake Groq that fails the ways a key or the service can fail, to watch the Brain switch to its scripted team and back without a restart.

    python3 scripts/fake_groq.py MODE PORT COUNTFILE       MODE: 401 (key rejected) | tpd (day's quota spent) | tpm (minute's limit) | 500 (service down) | hang
    GROQ_API_KEY=fake GROQ_API_BASE=http://127.0.0.1:PORT uv run --extra llm brain scenario t14 --inproc --speed 0 --llm --quiet --deterministic

It never returns a real answer, so every model call fails; COUNTFILE holds how many calls it got (a Brain that has switched stops calling).
Checked 6 December: 401, tpd, tpm and 500 each trip the health at the first or second call and the scenario keeps all 6 decisions; `hang` trips it
when the deliberation budget runs out.
"""
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

mode, port, countfile = sys.argv[1], int(sys.argv[2]), sys.argv[3]
n = 0; lock = threading.Lock()
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        global n
        self.rfile.read(int(self.headers.get("content-length", 0)))
        with lock:
            n += 1; open(countfile, "w").write(str(n))
        def send(code, msg, headers=None):
            body = json.dumps({"error": {"message": msg, "type": "x", "code": "x"}}).encode()
            self.send_response(code); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(body)))
            for k, v in (headers or {}).items(): self.send_header(k, v)
            self.end_headers(); self.wfile.write(body)
        if mode == "401": return send(401, "Invalid API Key")
        if mode == "tpd": return send(429, "Rate limit reached for model `openai/gpt-oss-120b` in organization `org_x` service tier `on_demand` on tokens per day (TPD): Limit 200000, Used 200000, Requested 5000.", {"retry-after": "1800"})
        if mode == "tpm": return send(429, "Rate limit reached for model `openai/gpt-oss-120b` on tokens per minute (TPM): Limit 8000, Used 8000, Requested 3000.", {"retry-after": "12"})
        if mode == "500": return send(503, "Service unavailable")
        if mode == "hang": time.sleep(90); return send(500, "late")
ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
