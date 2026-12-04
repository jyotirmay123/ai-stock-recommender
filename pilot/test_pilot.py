import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from app import control, scenario, view
from core import Breakout, D, dec, initial, mark, pnl, stopped
from paper import Paper
from store import Store


def quote(t, bid="100", ask="100.02", day="2026-11-16", left=18000):
    return dict(day=day, ts=t, bid=D(bid), ask=D(ask), fx=D("1"), left=left, elapsed=600)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.s = initial()
        self.engine = Paper()
        self.s["armed"] = True

    def tick(self, ts, **kwargs):
        self.engine.tick(self.s, quote(ts, **kwargs), ts + .1)

    def buy(self, t):
        self.tick(t)
        control(self.s, "buy", t+.1)
        self.tick(t+1)
        self.assertIsNotNone(self.s["pending"])
        self.assertFalse(self.s["fills"])
        self.tick(t+2)
        self.assertGreater(dec(self.s["qty"]), 0)

    def test_round_trip_costs_and_daily_credit(self):
        self.buy(100)
        control(self.s, "sell", 102.2)
        self.tick(103)
        self.tick(104)
        self.assertEqual(dec(self.s["qty"]), 0)
        self.assertLess(pnl(self.s), 0)
        self.assertEqual(len(self.s["fills"]), 2)
        self.assertEqual(self.s["credits"], "10")
        before = pnl(self.s)
        self.tick(90000, day="2026-11-17")
        self.assertEqual(self.s["credits"], "20")
        self.assertEqual(pnl(self.s), before)

    def test_old_future_and_duplicate_ticks(self):
        q = quote(100)
        for t in (103,99):
            self.engine.tick(self.s, q, t)
        self.assertNotIn("credits",self.s)
        self.buy(100)
        self.tick(102)
        self.assertEqual(len(self.s["fills"]),1)

    def test_stale_pending_is_cancelled(self):
        self.tick(100)
        control(self.s,"buy",100.1)
        self.tick(101)
        self.tick(120)
        self.assertEqual(self.s["orders"][0]["status"],"Cancelled")
        self.assertFalse(self.s["fills"])

    def test_pause_cancels_pending_entry(self):
        self.tick(100)
        control(self.s,"buy",100.1)
        self.tick(101)
        control(self.s,"pause",101.1)
        self.tick(102)
        self.assertFalse(self.s["fills"])

    def test_fx_jump_cannot_exceed_budget(self):
        self.tick(100)
        control(self.s,"buy",100.1)
        self.tick(101)
        q=quote(102)
        q["fx"]=D("0.5")
        self.engine.tick(self.s,q,102.1)
        self.assertFalse(self.s["fills"])

    def test_new_day_expires_working_buy(self):
        self.tick(100)
        control(self.s,"buy",100.1)
        self.tick(101)
        self.tick(90000,day="2026-11-17")
        self.assertFalse(self.s["fills"])
        self.assertIsNone(self.s["pending"])

    def test_gap_can_exceed_loss_threshold_and_latches(self):
        self.buy(100)
        self.tick(103,bid="80",ask="80.02")
        self.assertTrue(stopped(self.s))
        self.assertEqual(self.s["pending"]["side"],"SELL")
        self.tick(104,bid="80",ask="80.02")
        self.tick(90000,day="2026-11-17")
        self.assertTrue(stopped(self.s))
        self.tick(700000,day="2026-11-23")
        self.assertFalse(stopped(self.s))

    def test_after_hours_and_invalid_books(self):
        self.tick(100,left=0)
        self.tick(101,bid="101")
        self.assertNotIn("credits",self.s)

    def test_breakout_needs_contiguous_minutes(self):
        b=Breakout()
        for minute in range(5):
            self.assertFalse(b.observe(60*minute,D(100),D(100)))
        self.assertTrue(b.observe(300,D(101),D(101)))
        self.assertFalse(b.observe(600,D(105),D(105)))

    def test_synthetic_week_balances_and_counts_flats(self):
        s=scenario()
        v=view(s,"example",2_000_000_000)
        self.assertEqual(v["completed"],5)
        self.assertGreater(v["flat"],0)
        self.assertEqual(dec(v["deposits"]),50)
        self.assertEqual(dec(v["cash"]),50+dec(v["net"]))
        for day in s["days"].values():
            self.assertLessEqual(dec(day["spent"]),10)
            self.assertLessEqual(day["buys"],2)
        self.assertEqual(dec(s["qty"]),0)

    def test_partial_session_excluded(self):
        self.tick(100,left=60)
        v=view(self.s,"paper",1000)
        self.assertEqual(v["completed"],0)

    def test_restart_and_concurrent_duplicate_quote(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"PILOT_DB": d+"/book.db", "DATABASE_URL":""}):
            db=Store("paper")
            def write(_):
                db.change(lambda s: Paper().tick(s, quote(100),100))
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(write,range(10)))
            self.assertEqual(Store("paper").read()["credits"],"10")


if __name__ == "__main__":
    unittest.main()
