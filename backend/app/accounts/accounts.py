"""Fase 9 account/GDPR/alert email — logica pura, nessun DB/invio.

Principi: minimizzazione (solo email+preferenze), double opt-in,
consensi separati (alert != marketing), token mai in chiaro a riposo,
disiscrizione un click senza login, export/cancellazione GDPR.
Attivazione reale solo dopo provider email transazionale + privacy policy.
"""
from __future__ import annotations
import hashlib, hmac, re, secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
TOKEN_TTL = timedelta(hours=48)
ALERT_COOLDOWN = timedelta(hours=24)
PURPOSES = ("account", "price_alerts", "marketing")

def normalize_email(email: str) -> str:
    e = (email or "").strip().lower()
    if not EMAIL_RE.match(e) or len(e) > 254:
        raise ValueError("invalid_email")
    return e

def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()

@dataclass
class Consent:
    purpose: str
    granted: bool
    at: datetime
    source: str = "web_form"  # mai pre-spuntato lato client

@dataclass
class Account:
    email: str
    created_at: datetime
    verified_at: datetime | None = None
    country: str = "LU"
    language: str = "it"
    consents: dict = field(default_factory=dict)
    verify_token_hash: str | None = None
    verify_expires_at: datetime | None = None
    unsubscribe_token_hash: str | None = None
    last_alert_at: datetime | None = None
    deleted_at: datetime | None = None

    def consent(self, purpose: str) -> bool:
        c = self.consents.get(purpose)
        return bool(c and c.granted)

def create_account(email, now, country="LU", language="it", alerts=True, marketing=False):
    """Ritorna (account, verify_token_chiaro, unsubscribe_token_chiaro).
    I token chiari vanno solo nell'email; a riposo solo hash."""
    if country not in {"LU","BE","FR","DE","IT","NL"}: raise ValueError("invalid_country")
    if language not in {"it","fr","de","en","nl"}: raise ValueError("invalid_language")
    acc = Account(normalize_email(email), now, country=country, language=language)
    acc.consents["account"] = Consent("account", True, now)
    acc.consents["price_alerts"] = Consent("price_alerts", bool(alerts), now)
    acc.consents["marketing"] = Consent("marketing", bool(marketing), now)  # default False
    vt, ut = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    acc.verify_token_hash, acc.verify_expires_at = _hash(vt), now + TOKEN_TTL
    acc.unsubscribe_token_hash = _hash(ut)
    return acc, vt, ut

def verify_email(acc: Account, token: str, now: datetime) -> bool:
    if acc.deleted_at or not acc.verify_token_hash: return False
    if acc.verify_expires_at is None or now > acc.verify_expires_at: return False
    if not hmac.compare_digest(acc.verify_token_hash, _hash(token or "")): return False
    acc.verified_at, acc.verify_token_hash, acc.verify_expires_at = now, None, None
    return True

def unsubscribe(acc: Account, token: str, now: datetime) -> bool:
    """Un click, senza login: spegne alert+marketing, account resta."""
    if not acc.unsubscribe_token_hash: return False
    if not hmac.compare_digest(acc.unsubscribe_token_hash, _hash(token or "")): return False
    for p in ("price_alerts", "marketing"):
        acc.consents[p] = Consent(p, False, now, source="unsubscribe_link")
    return True

def can_send_alert(acc: Account, now: datetime) -> bool:
    if acc.deleted_at or acc.verified_at is None: return False
    if not acc.consent("price_alerts"): return False
    if acc.last_alert_at and now - acc.last_alert_at < ALERT_COOLDOWN: return False
    return True

def export_account(acc: Account, subscriptions: list) -> dict:
    """Portabilità GDPR: niente hash token, niente dati di altri."""
    return {"email": acc.email, "created_at": acc.created_at.isoformat(),
            "verified": acc.verified_at is not None, "country": acc.country,
            "language": acc.language,
            "consents": {p: {"granted": c.granted, "at": c.at.isoformat(), "source": c.source}
                         for p, c in acc.consents.items()},
            "alert_subscriptions": list(subscriptions)}

def delete_account(acc: Account, now: datetime) -> dict:
    """Cancellazione: email anonimizzata, token/consensi azzerati.
    Resta solo prova minima anonima (data+azione) fuori da questo oggetto."""
    acc.email = "deleted+" + _hash(acc.email)[:16] + "@invalid"
    acc.consents, acc.verify_token_hash, acc.unsubscribe_token_hash = {}, None, None
    acc.deleted_at = now
    return {"deleted_at": now.isoformat(), "subscriptions_purged": True}

def render_alert_email(acc, *, product, retailer, price_eur, total_eur=None,
                       includes_shipping=False, product_url="", unsubscribe_url=""):
    if not can_send_alert(acc, datetime.now(timezone.utc)):
        raise ValueError("alert_not_allowed")
    total = (f"Totale con spedizione: {total_eur:.2f} EUR" if includes_shipping and total_eur
             else f"Prezzo prodotto: {price_eur:.2f} EUR (spedizione non inclusa/verificata)")
    subject = f"ScentHunter: calo prezzo {product}"
    body = (f"{product}\n{retailer}: {price_eur:.2f} EUR\n{total}\n{product_url}\n\n"
            "Link affiliato dichiarato: ScentHunter puo' ricevere una commissione; "
            "l'ordinamento non e' mai influenzato dalle commissioni.\n"
            f"Disiscrizione alert un click: {unsubscribe_url}")
    return subject, body
