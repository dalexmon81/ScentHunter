import sys, unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
sys.path.insert(0, "backend")
from app.history.price_history import (Observation, AlertRule,
    daily_best, history_summary, evaluate_alert)

T = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
def obs(price, days=0, total=None, stock=True, retailer="parfumzentrum-de"):
    return Observation("v1", retailer, Decimal(price),
        Decimal(total) if total else None, stock, T - timedelta(days=days))

class History(unittest.TestCase):
    def test_no_chart_without_real_data(self):
        self.assertFalse(history_summary([obs("30"), obs("29", 1)])["show_chart"])
    def test_daily_best_no_interpolation(self):
        pts = daily_best([obs("30", 5), obs("28", 5, retailer="sabina-es"),
                          obs("31", 1), obs("20", 3, stock=False)])
        self.assertEqual([str(p.comparable) for p in pts], ["28", "31"])
    def test_summary_uses_total_when_verified(self):
        s = history_summary([obs("30", 4, "39.99"), obs("29", 2, "38.99"),
                             obs("28", 0, "37.99")])
        self.assertTrue(s["show_chart"]); self.assertEqual(s["current"], "37.99")
        self.assertTrue(s["series"][-1]["total_includes_shipping"])
    def test_invalid_total_rejected(self):
        self.assertEqual(daily_best([obs("30", 0, "25")]), [])

class Alerts(unittest.TestCase):
    def rule(self, **kw): return AlertRule("v1", "a@b.c", **kw)
    def test_price_drop(self):
        self.assertEqual(evaluate_alert(self.rule(), obs("40", 1),
                         obs("36"), T), "price_drop")
    def test_small_drop_no_alert(self):
        self.assertIsNone(evaluate_alert(self.rule(), obs("40", 1),
                          obs("39.50"), T))
    def test_back_in_stock(self):
        self.assertEqual(evaluate_alert(self.rule(), obs("40", 1, stock=False),
                         obs("40"), T), "back_in_stock")
    def test_target_and_cooldown(self):
        r = self.rule(target_total=Decimal("35"))
        self.assertEqual(evaluate_alert(r, None, obs("34"), T), "target_reached")
        r2 = self.rule(target_total=Decimal("35"),
                       last_sent_at=T - timedelta(hours=2))
        self.assertIsNone(evaluate_alert(r2, None, obs("34"), T))
    def test_out_of_stock_never_alerts(self):
        self.assertIsNone(evaluate_alert(self.rule(), obs("40", 1),
                          obs("10", stock=False), T))

if __name__ == "__main__":
    unittest.main()
