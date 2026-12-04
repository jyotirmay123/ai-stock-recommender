"""Event-driven paper exchange. Each fill needs a later, fresh quote."""
import math
from datetime import datetime, timedelta
from core import Breakout, CLIP, DAILY, D, FX_FEE, SLIP, dec, decide, fill, mark, pnl
from services import NY


class Paper:
    def __init__(self):
        self.signal = Breakout()

    def tick(self, s, q, received):
        ts = q["ts"]
        if not (math.isfinite(ts) and 0 <= received-ts <= 2 and ts > s.get("ts", 0)):
            return
        bid, ask, fx = (dec(q[k]) for k in ("bid", "ask", "fx"))
        if not (0 < bid <= ask and fx > 0 and q["left"] > 0 and q["elapsed"] >= 0):
            return
        previous = s.get("ts")
        if previous is not None and ts-previous > 60:
            self.signal = Breakout()
        s["ts"] = ts
        if s["day"] != q["day"]:
            if s["pending"]:
                self.cancel(s, "Session expired")
            # Funding is virtual and occurs once per observed trading session.
            s["credits"] = str(dec(s.get("credits", 0)) + DAILY)
        mark(s, q["day"], bid / fx)
        row = s["days"][q["day"]]
        if "first_elapsed" not in row:
            row.update(first_elapsed=q["elapsed"], gap=False)
        elif previous is not None and ts - previous > 120:
            row["gap"] = True
        s["bid"], s["ask"] = str(bid), str(ask)
        s["quote_lag_ms"] = round((received-ts)*1000)
        pending = s["pending"]
        if pending:
            age = ts - pending["created"]
            buy = pending["side"] == "BUY"
            execution = ask * (1 + SLIP) if buy else bid * (1 - SLIP)
            acceptable = execution <= dec(pending["limit"]) if buy else execution >= dec(pending["limit"])
            if age > 15 or (buy and (not s["armed"] or s["flatten"])):
                self.cancel(s, "Order expired or entries paused")
            elif age >= 0.25 and acceptable:
                qty = dec(pending["qty"])
                net = qty * execution / fx * (1 + FX_FEE if buy else 1 - FX_FEE)
                available = dec(s["credits"]) + dec(s["cashflow"])
                if buy and net > min(CLIP, DAILY-dec(row["spent"]), available):
                    self.cancel(s, "Fill exceeded EUR budget")
                else:
                    fill(s, pending, pending["id"], qty, net, ts)
                    pending.update(status="Filled", eur=str(net))
                    s["orders"].append(pending)
                    s["pending"] = None
        signal = self.signal.observe(ts, bid, ask)
        if s.get("command_expires", 0) < received:
            s["command"] = None
        order = decide(s, q, signal)
        if order:
            buy = order["side"] == "BUY"
            if buy and dec(s["credits"]) + dec(s["cashflow"]) < CLIP:
                s["note"] = "Insufficient paper cash for clip"
            else:
                # Marketable limit with 10 bp tolerance, reevaluated on the next quote.
                limit = ask * D("1.001") if buy else bid * D("0.999")
                order.update(id=f'{q["day"]}-{len(s["orders"])+1}', day=q["day"], created=ts,
                             status="Working", limit=str(limit))
                s["pending"] = order
                if buy:
                    row["buys"] += 1
                s["note"] = order["reason"]
        net = pnl(s)
        row["net"] = str(net - dec(row["start"]))
        peak = max(dec(s.get("peak", 0)), net)
        s["peak"] = str(peak)
        s["max_drawdown"] = str(max(dec(s.get("max_drawdown", 0)), peak-net))
        row["last_ts"], row["close_ts"] = ts, ts + q["left"]

    @staticmethod
    def cancel(s, why):
        s["pending"].update(status="Cancelled", detail=why)
        s["orders"].append(s["pending"])
        s["pending"] = None


def example():
    """Deterministic scenario covering a breakout, reversal and no-signal day."""
    start = datetime(2026, 11, 16, 9, 30, tzinfo=NY)
    for i, amplitude in enumerate([0.032, -0.024, 0, 0.008, -0.013]):
        session = start + timedelta(days=i)
        for t in range(0, 390 * 60, 10):
            # One injected breakout per non-flat day, then a different path.
            step = 0 if not amplitude or t < 600 else 0.003 + amplitude * min((t-600)/400, 1)
            mid = D(str(round(200 * (1 + step), 4)))
            yield dict(day=session.date().isoformat(), ts=session.timestamp()+t, bid=mid-D("0.01"),
                       ask=mid+D("0.01"), fx=D("1.1"), left=23400-t, elapsed=t)
