import json
import os
import time
from datetime import datetime
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
from core import dec, SYMBOL

NY = ZoneInfo("America/New_York")


def get(url, headers=None, method="GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = Request(url, method=method, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    with urlopen(r, timeout=6) as response:
        return json.load(response) if response.status != 204 else None


class Inputs:
    def __init__(self):
        self.key = os.environ["ALPACA_DATA_KEY"]
        self.secret = os.environ["ALPACA_DATA_SECRET"]
        self.cached = None

    def session(self):
        now = datetime.now(NY)
        day = now.date().isoformat()
        if self.cached and self.cached[0] == day:
            return self.cached[1]
        headers = {"APCA-API-KEY-ID": self.key, "APCA-API-SECRET-KEY": self.secret}
        cal = get(f"https://paper-api.alpaca.markets/v2/calendar?start={day}&end={day}", headers)
        if not cal:
            self.cached = (day, None)
            return None
        row, = cal
        if row["date"] != day:
            raise ValueError("Unexpected calendar date")
        start, end = [datetime.fromisoformat(day + "T" + row[k]).replace(tzinfo=NY).timestamp()
                      for k in ("open", "close")]
        fx = get("https://api.frankfurter.dev/v1/latest?base=EUR&symbols=USD")
        age = (now.date() - datetime.fromisoformat(fx["date"]).date()).days
        rate = dec(fx["rates"]["USD"])
        if not (fx["base"] == "EUR" and 0 <= age <= 5 and rate > 0):
            raise ValueError("Missing or stale FX reference")
        self.cached = (day, (day, start, end, rate))
        return self.cached[1]

    def stream(self, session):
        from websockets.sync.client import connect
        day, start, close, fx = session
        with connect("wss://stream.data.alpaca.markets/v2/iex", open_timeout=10, close_timeout=2) as ws:
            ws.send(json.dumps(dict(action="auth", key=self.key, secret=self.secret)))
            subscribed = False
            last = 0
            last_valid = time.monotonic()
            while time.time() < close:
                if time.monotonic() - last_valid > 30:
                    raise TimeoutError("Quote stream idle")
                try:
                    packets = json.loads(ws.recv(timeout=2))
                except TimeoutError:
                    continue
                for m in packets:
                    if m["T"] == "error":
                        raise RuntimeError("Data provider rejected stream")
                    if m["T"] == "success" and m.get("msg") == "authenticated" and not subscribed:
                        ws.send(json.dumps(dict(action="subscribe", quotes=[SYMBOL])))
                        subscribed = True
                    if m["T"] != "q" or m["S"] != SYMBOL:
                        continue
                    ts = datetime.fromisoformat(m["t"]).timestamp()
                    now = time.time()
                    if not (start <= ts < close and 0 <= now-ts <= 2 and ts-last >= 0.25):
                        continue
                    bid, ask = dec(m["bp"]), dec(m["ap"])
                    if 0 < bid <= ask and min(m["bs"], m["as"]) > 0:
                        last, last_valid = ts, time.monotonic()
                        yield dict(day=day, ts=ts, bid=bid, ask=ask, fx=fx, left=close-ts, elapsed=ts-start)

