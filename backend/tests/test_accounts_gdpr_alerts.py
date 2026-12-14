import sys, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.accounts.accounts import *

NOW = datetime(2026,12,12,tzinfo=timezone.utc)
class T(unittest.TestCase):
    def mk(self, **kw): return create_account(" A@Example.COM ", NOW, **kw)
    def test_normalize_and_invalid(self):
        acc,_,_=self.mk(); self.assertEqual(acc.email,"a@example.com")
        with self.assertRaises(ValueError): create_account("nope",NOW)
    def test_marketing_default_off_alerts_on(self):
        acc,_,_=self.mk(); self.assertTrue(acc.consent("price_alerts")); self.assertFalse(acc.consent("marketing"))
    def test_tokens_hashed_not_clear(self):
        acc,vt,ut=self.mk(); self.assertNotIn(vt,acc.verify_token_hash); self.assertNotEqual(vt,ut)
    def test_verify_single_use_and_expiry(self):
        acc,vt,_=self.mk(); self.assertFalse(verify_email(acc,"wrong",NOW))
        self.assertTrue(verify_email(acc,vt,NOW)); self.assertFalse(verify_email(acc,vt,NOW))
        acc2,vt2,_=self.mk(); self.assertFalse(verify_email(acc2,vt2,NOW+timedelta(hours=49)))
    def test_no_alert_before_verify_or_cooldown(self):
        acc,vt,_=self.mk(); self.assertFalse(can_send_alert(acc,NOW))
        verify_email(acc,vt,NOW); self.assertTrue(can_send_alert(acc,NOW))
        acc.last_alert_at=NOW; self.assertFalse(can_send_alert(acc,NOW+timedelta(hours=1)))
        self.assertTrue(can_send_alert(acc,NOW+timedelta(hours=25)))
    def test_unsubscribe_one_click(self):
        acc,vt,ut=self.mk(); verify_email(acc,vt,NOW)
        self.assertFalse(unsubscribe(acc,"wrong",NOW)); self.assertTrue(unsubscribe(acc,ut,NOW))
        self.assertFalse(can_send_alert(acc,NOW+timedelta(days=2)))
    def test_export_no_hashes(self):
        acc,vt,_=self.mk(); e=export_account(acc,[{"variant":"x"}])
        self.assertNotIn(vt,str(e)); self.assertEqual(e["alert_subscriptions"],[{"variant":"x"}])
    def test_delete_anonymizes(self):
        acc,vt,ut=self.mk(); delete_account(acc,NOW)
        self.assertTrue(acc.email.endswith("@invalid")); self.assertFalse(verify_email(acc,vt,NOW))
        self.assertFalse(can_send_alert(acc,NOW))
    def test_email_total_only_verified_shipping(self):
        acc,vt,_=self.mk(); verify_email(acc,vt,NOW)
        _,b=render_alert_email(acc,product="Liquid Brun 100ml",retailer="Parfumzentrum",
            price_eur=34.47,total_eur=44.46,includes_shipping=True,unsubscribe_url="https://x/u")
        self.assertIn("44.46",b); self.assertIn("Disiscrizione",b); self.assertIn("affiliato",b)
        _,b2=render_alert_email(acc,product="X",retailer="Y",price_eur=10.0,total_eur=99.0,includes_shipping=False)
        self.assertNotIn("99.00",b2); self.assertIn("non inclusa",b2)
    def test_invalid_country_language(self):
        with self.assertRaises(ValueError): self.mk(country="XX")
        with self.assertRaises(ValueError): self.mk(language="xx")
if __name__=="__main__": unittest.main()
