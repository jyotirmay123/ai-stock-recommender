"""Private operator dashboard and real-time paper worker."""
import base64
import csv
import hmac
import io
import json
import os
import secrets
import threading
import time
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from core import dec, initial, report
from paper import Paper, example
from services import Inputs
from store import Store

BASE = Path(__file__).parent
status = {"message": "Starting"}
store = None
csrf = secrets.token_urlsafe(32)


def worker():
    if not os.getenv("ALPACA_DATA_KEY") or not os.getenv("ALPACA_DATA_SECRET"):
        status["message"] = "Live feed needs Alpaca paper data credentials"
        return
    inputs = Inputs()
    delay = 1
    while True:
        try:
            session = inputs.session()
            now = time.time()
            if session is None or not session[1] <= now < session[2]:
                status["message"] = "Market closed"
                time.sleep(20)
                continue
            status["message"] = "Connecting to IEX"
            engine = Paper()
            for q in inputs.stream(session):
                store.change(lambda s: engine.tick(s, q, time.time()))
                status["message"] = "Receiving IEX quotes"
                delay = 1
        except Exception as e:
            status["message"] = "Reconnecting · " + type(e).__name__
            time.sleep(delay)
            delay = min(delay*2, 60)


@lru_cache(maxsize=1)
def scenario():
    s = initial()
    s["armed"] = True
    engine = Paper()
    for q in example():
        engine.tick(s, q, q["ts"] + 0.1)
    return s


def view(s, mode, now):
    s = dict(s, report_time=now)
    summary = report(s)
    daily = s["days"]
    week_pnl = list(summary["weeks"].values())
    cash = dec(s.get("credits", 0)) + dec(s["cashflow"])
    return dict(mode=mode, **summary, current_week=week_pnl[-1] if week_pnl else None,
                deposits=s.get("credits", "0"), cash=str(cash), drawdown=s.get("max_drawdown", "0"), qty=s["qty"], bid=s.get("bid"),
                ask=s.get("ask"), ts=s.get("ts"), armed=s["armed"], pending=s["pending"],
                note=s["note"], status="Synthetic scenario complete" if mode == "example" else status["message"],
                day=s["day"], days=daily, fills=s["fills"][-100:][::-1], orders=s["orders"][-15:][::-1],
                quote_lag_ms=s.get("quote_lag_ms"), token=csrf)


def control(s, action, now):
    if action == "pause":
        s.update(armed=False, command=None)
        if s["pending"] and s["pending"]["side"] == "BUY":
            Paper.cancel(s, "Paused by operator")
    elif action == "start":
        s["armed"] = True
    elif action == "sell":
        if dec(s["qty"]) <= 0:
            raise ValueError("There is no paper position to close")
        s.update(armed=False, flatten=True, command=None)
    elif action == "buy":
        if not s["armed"] or s["pending"] or dec(s["qty"]) or not 0 <= now-s.get("ts", 0) <= 2:
            raise ValueError("A fresh quote, enabled entries and a flat position are required")
        s.update(command="buy", command_expires=now+3)
    else:
        raise ValueError("Unknown action")


class Handler(BaseHTTPRequestHandler):
    def authorized(self):
        password = os.getenv("PILOT_PASSWORD")
        if not password:
            if self.headers.get("Host", "").split(":")[0] not in ("localhost", "127.0.0.1"):
                return False
            return self.client_address[0] in ("127.0.0.1", "::1") and not os.getenv("DYNO")
        token = base64.b64encode(("pilot:"+password).encode()).decode()
        return hmac.compare_digest(self.headers.get("Authorization", ""), "Basic "+token)

    def send(self, code, payload, kind="application/json"):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(code)
        if code == 401:
            self.send_header("WWW-Authenticate", 'Basic realm="Private trading pilot"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        if os.getenv("DYNO") and self.headers.get("X-Forwarded-Proto") != "https":
            self.send(403, {"error":"HTTPS required"})
            return False
        if not self.authorized():
            self.send(401, {"error":"Sign in"})
            return False
        return True

    def do_GET(self):
        if not self.allowed():
            return
        path = urlparse(self.path).path
        files = {"/":("index.html","text/html; charset=utf-8"), "/ui.js":("ui.js","text/javascript"),
                 "/ui.css":("ui.css","text/css")}
        if path in files:
            name, mime = files[path]
            return self.send(200, (BASE/"assets"/name).read_bytes(), mime)
        if path in ("/api/state", "/api/example"):
            sample = path.endswith("example")
            s = scenario() if sample else store.read()
            return self.send(200, view(s, "example" if sample else "paper", time.time()))
        if path == "/fills.csv":
            out = io.StringIO()
            w = csv.DictWriter(out, ["id","day","time","side","qty","eur","reason"])
            w.writeheader()
            w.writerows(store.read()["fills"])
            return self.send(200, out.getvalue().encode(), "text/csv")
        self.send(404, {})

    def do_POST(self):
        if not self.allowed():
            return
        if self.path != "/api/control" or not hmac.compare_digest(self.headers.get("X-Pilot-Token", ""), csrf):
            return self.send(403, {})
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 256:
                return self.send(400, {})
            action = json.loads(self.rfile.read(size))["action"]
            store.change(lambda s: control(s, action, time.time()))
            self.send(200, {"ok":True})
        except (ValueError, KeyError, TypeError) as e:
            self.send(409, {"error":str(e)})

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    if os.getenv("DYNO") and len(os.getenv("PILOT_PASSWORD", "")) < 20:
        raise RuntimeError("Set a strong PILOT_PASSWORD before deployment")
    if os.getenv("PILOT_MODE", "paper") != "paper":
        raise RuntimeError("This service supports independent paper execution only")
    store = Store("iex-paper-v1")
    server = ThreadingHTTPServer(("0.0.0.0" if os.getenv("DYNO") else "127.0.0.1", int(os.getenv("PORT", "8080"))), Handler)
    threading.Thread(target=worker, daemon=True).start()
    server.serve_forever()
