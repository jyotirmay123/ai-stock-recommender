"""One EUR pilot ledger. All money and share arithmetic uses Decimal."""
from datetime import date
from decimal import Decimal, ROUND_DOWN

D = Decimal
DAILY = D("10")
CLIP = D("5")
DAY_LOSS = D("0.20")
WEEK_LOSS = D("0.50")
FX_FEE = D("0.0015")
SLIP = D("0.0005")
SYMBOL = "AAPL"


def dec(value):
    x = D(str(value))
    if not x.is_finite():
        raise ValueError("Non-finite number")
    return x


def initial():
    return dict(days={}, fills=[], orders=[], qty="0", cashflow="0", mark="0",
                cost="0", day="", pending=None, armed=False,
                flatten=False, command=None, note="Waiting for market data")


def week(day):
    y, w, _ = date.fromisoformat(day).isocalendar()
    return f"{y}-W{w:02}"


def pnl(s):
    return dec(s["cashflow"]) + dec(s["qty"]) * dec(s["mark"])


def mark(s, day, bid_eur):
    if s["day"] and day < s["day"]:
        raise ValueError("Session moved backwards")
    if day != s["day"]:
        s["days"][day] = dict(start=str(pnl(s)), net="0", spent="0", buys=0,
                              day_stop=False, week_stop=False, observed_close=False)
        s["day"] = day
    s["mark"] = str(bid_eur * (1 - FX_FEE - SLIP))
    update(s)


def update(s):
    row = s["days"][s["day"]]
    row["net"] = str(pnl(s) - dec(row["start"]))
    wn = week(s["day"])
    weekly = sum(dec(d["net"]) for k, d in s["days"].items() if week(k) == wn)
    if dec(row["net"]) <= -DAY_LOSS:
        row["day_stop"] = True
    if weekly <= -WEEK_LOSS:
        row["week_stop"] = True


def stopped(s):
    wn = week(s["day"])
    return s["days"][s["day"]]["day_stop"] or any(
        d["week_stop"] for k, d in s["days"].items() if week(k) == wn)


def decide(s, q, signal=False):
    """Quote already checked for age, session, positive sizes and ordering."""
    day = q["day"]
    bid, ask, fx = (dec(q[k]) for k in ("bid", "ask", "fx"))
    if not 0 < bid <= ask or fx <= 0:
        raise ValueError("Invalid book or FX rate")
    mark(s, day, bid / fx)
    row = s["days"][day]
    qty = dec(s["qty"])
    cmd, s["command"] = s["command"], None
    if q["left"] <= 60:
        row["observed_close"] = True
    if s["pending"]:
        return None
    if qty:
        liquidation = qty * dec(s["mark"])
        cost = dec(s["cost"])
        reason = None
        if s["flatten"] or cmd == "sell":
            reason = "Operator exit"
        elif stopped(s):
            reason = "Loss threshold"
        elif q["left"] <= 600 or s["entry_day"] != day:
            reason = "Session exit"
        elif liquidation <= cost * D("0.99"):
            reason = "Position loss threshold"
        elif liquidation >= cost * D("1.015"):
            reason = "Profit target"
        if reason:
            return dict(side="SELL", qty=str(qty), limit=str(bid.quantize(D("0.01"), rounding=ROUND_DOWN)), reason=reason)
        s["note"] = "Monitoring open position"
        return None
    s["flatten"] = False
    if not s["armed"] or stopped(s) or q["left"] <= 1200 or q["elapsed"] < 300:
        s["note"] = "Entries paused, risk limit reached, or outside entry window"
        return None
    if (ask - bid) / bid > D("0.001") or row["buys"] >= 2:
        s["note"] = "Spread or daily entry limit"
        return None
    if not signal and cmd != "buy":
        s["note"] = "Waiting for a five-minute breakout"
        return None
    budget = min(CLIP, DAILY - dec(row["spent"]))
    # FX reference can differ from execution FX. Leave headroom and round down.
    price = ask.quantize(D("0.01"), rounding="ROUND_CEILING")
    quantity = (budget * fx / (price * D("1.025"))).quantize(D("0.001"), rounding=ROUND_DOWN)
    if quantity <= 0 or quantity * price / fx < 1:
        s["note"] = "Budget below minimum clip"
        return None
    return dict(side="BUY", qty=str(quantity), limit=str(price),
                reason="Operator entry" if cmd == "buy" else "Five-minute breakout")


def fill(s, order, fill_id, qty, net_eur, stamp):
    """Book one paper fill and its cost-adjusted EUR cash impact."""
    if any(f["id"] == fill_id for f in s["fills"]):
        return
    qty, net_eur = dec(qty), dec(net_eur)
    if qty <= 0 or net_eur <= 0:
        raise ValueError("Invalid fill")
    buy = order["side"] == "BUY"
    old = dec(s["qty"])
    if not buy and qty > old:
        raise ValueError("Sale exceeds owned inventory")
    if buy:
        row = s["days"][order["day"]]
        row["spent"] = str(dec(row["spent"]) + net_eur)
        s["entry_day"] = order["day"]
        s["cost"] = str(dec(s["cost"]) + net_eur)
    else:
        s["cost"] = str(dec(s["cost"]) * (old - qty) / old)
    s["qty"] = str(old + (qty if buy else -qty))
    s["cashflow"] = str(dec(s["cashflow"]) + (-net_eur if buy else net_eur))
    s["fills"].append(dict(id=fill_id, day=order["day"], time=stamp, side=order["side"],
                           qty=str(qty), eur=str(net_eur), reason=order["reason"]))
    update(s)


class Breakout:
    """Five completed, contiguous one-minute midprice highs."""
    def __init__(self):
        self.bars = []
        self.last = None

    def observe(self, ts, bid, ask):
        minute = int(ts // 60)
        mid = (bid + ask) / 2
        if not self.bars or minute != self.bars[-1][0]:
            if self.bars and minute != self.bars[-1][0] + 1:
                self.bars.clear()
                self.last = None
            self.bars.append([minute, mid])
            self.bars = self.bars[-6:]
        self.bars[-1][1] = max(mid, self.bars[-1][1])
        fired = False
        if len(self.bars) == 6:
            threshold = max(bar[1] for bar in self.bars[:-1]) * D("1.001")
            fired = self.last is not None and self.last < threshold <= mid
        self.last = mid
        return fired


def report(s):
    daily = s["days"]
    # A missing closing mark must never count as a completed win.
    completed = [v for k, v in daily.items() if v["observed_close"] and v.get("first_elapsed", 999) <= 120 and not v.get("gap", True) and v.get("close_ts", float("inf")) <= s["report_time"]]
    weekly = {}
    for k, r in sorted(daily.items()):
        bucket = week(k)
        weekly[bucket] = weekly.get(bucket, D(0)) + dec(r["net"])
    wins = sum(dec(r["net"]) > 0 for r in completed)
    return dict(net=str(pnl(s)), weeks={k: str(v) for k, v in weekly.items()},
                completed=len(completed), wins=wins, flat=sum(dec(r["net"]) == 0 for r in completed),
                worst=str(min((dec(r["net"]) for r in completed), default=D(0))))
