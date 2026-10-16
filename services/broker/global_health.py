"""
GLOBAL Binance SALT OKUNUR sağlık kontrolü (aşama 1). Emir göndermez, bakiye değiştirmez.
Kontrol: anahtar var mı, hesap okunuyor mu, işlem izni, ÇEKİM izni (açıksa KIRMIZI: bot anahtarında çekim kapalı olmalı),
IP kısıtı (yoksa uyarı), vadeli/marjin izni (gereksiz izin uyarısı), serbest USDT. Sonuç 5 dk önbelleklenir.
Karar mantığı saf fonksiyondadır (assess): test edilebilir.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

_cache: Dict[str, Any] = {"ts": 0.0, "res": None}
TTL_S = 300.0


def assess(account: Optional[Dict[str, Any]], restrictions: Optional[Dict[str, Any]], has_key: bool, enabled: bool) -> Dict[str, Any]:
    """SAF: hazırlık durumu. ready=True yalnız: anahtar + hesap okunuyor + işlem izni + çekim KAPALI."""
    issues: List[str] = []
    warns: List[str] = []
    if not has_key:
        return {"ready": False, "state": "ANAHTAR_YOK", "issues": ["global anahtar tanımlı değil (VPS .env: BINANCE_GLOBAL_API_KEY/SECRET)"],
                "warnings": [], "usdt_free": None, "enabled": enabled}
    if not account:
        return {"ready": False, "state": "HESAP_OKUNAMADI", "issues": ["hesap okunamadı (anahtar/imza/IP kısıtı/ağ)"], "warnings": [],
                "usdt_free": None, "enabled": enabled}
    if not account.get("canTrade", False):
        issues.append("hesapta işlem izni yok (canTrade=false)")
    r = restrictions or {}
    if r.get("enableWithdrawals") or (not r and account.get("canWithdraw")):
        issues.append("ÇEKİM İZNİ AÇIK: bot anahtarında çekim kapatılmalı")
    if r and not r.get("ipRestrict", False):
        warns.append("IP kısıtı yok: anahtar yalnız VPS IP'sine kısıtlanmalı")
    if r.get("enableFutures") or r.get("enableMargin"):
        warns.append("vadeli/marjin izni açık: bot yalnız spot kullanır, kapatılmalı")
    if r and not r.get("enableSpotAndMarginTrading", True):
        issues.append("spot işlem izni kapalı")
    usdt = None
    for b in account.get("balances", []) or []:
        if str(b.get("asset", "")).upper() == "USDT":
            usdt = float(b.get("free") or 0.0)
    state = "HAZIR" if not issues else "SORUNLU"
    return {"ready": not issues, "state": state, "issues": issues, "warnings": warns, "usdt_free": usdt, "enabled": enabled,
            "routing": "aşama 1: emir global'e YÖNLENDİRİLMEZ (salt okunur)"}


def check(force: bool = False) -> Dict[str, Any]:
    """Üretim: global broker örneğiyle salt okunur kontrol (önbellekli; hata = HESAP_OKUNAMADI)."""
    if not force and _cache["res"] is not None and time.time() - _cache["ts"] < TTL_S:
        return _cache["res"]
    from core.config import settings
    has_key = bool(getattr(settings, "binance_global_api_key", "") and getattr(settings, "binance_global_secret_key", ""))
    enabled = bool(getattr(settings, "binance_global_enabled", False))
    account = restrictions = None
    if has_key:
        try:
            from services.broker.factory import get_broker
            c = getattr(get_broker("BINANCE_GLOBAL"), "client", None)
            if c is not None:
                account = c.get_account()
                try:
                    restrictions = c.get_account_api_permissions()
                except Exception:
                    restrictions = None
        except Exception:
            account = None
    res = assess(account, restrictions, has_key, enabled)
    _cache.update(ts=time.time(), res=res)
    return res
