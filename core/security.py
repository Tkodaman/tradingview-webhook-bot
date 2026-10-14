import hmac
from fastapi import Request, HTTPException
from core.config import settings
import logging

logger = logging.getLogger("security")

_WEAK_PASSPHRASES = {"", "guclu_bir_sifre_belirleyin", "changeme", "password", "123456", "x"}


def warn_if_weak_secrets():
    """Uygulama açılışında çağrılır: zayıf/varsayılan sırlar sessiz kalmasın."""
    if str(settings.passphrase).strip().lower() in _WEAK_PASSPHRASES or len(str(settings.passphrase)) < 12:
        logger.warning("⚠️ [GÜVENLİK] PASSPHRASE zayıf/varsayılan görünüyor (en az 12 karakter, rastgele olmalı).")
    if not settings.webhook_security_token:
        logger.warning("⚠️ [GÜVENLİK] WEBHOOK_SECURITY_TOKEN tanımlı değil; yalnızca passphrase ile korunuyor.")
    if not settings.enforce_ip_allowlist:
        logger.warning("⚠️ [GÜVENLİK] IP beyaz listesi kapalı (ENFORCE_IP_ALLOWLIST=false).")


async def verify_ip(request: Request):
    client_ip = request.client.host if request.client else "127.0.0.1"
    # Forwarded headers are trusted only from explicitly configured proxies.
    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for and client_ip in settings.get_trusted_proxy_ips_list:
        client_ip = forwarded_for.split(",")[0].strip()

    # Beyaz liste artık YORUM SATIRI DEĞİL, bayrakla açılıp kapanır (proxy arkasında kapalı tutulur).
    if settings.enforce_ip_allowlist:
        allowed = settings.get_allowed_ips_list
        if "*" not in allowed and client_ip not in allowed:
            logger.warning(f"Blocked request from unauthorized IP: {client_ip}")
            raise HTTPException(status_code=403, detail="Forbidden: IP not allowed")
    return True


def verify_passphrase(passphrase: str):
    # Sabit zamanlı karşılaştırma (zamanlama saldırılarına karşı)
    if not hmac.compare_digest(str(passphrase or ""), str(settings.passphrase)):
        logger.warning("Blocked request with invalid passphrase")
        raise HTTPException(status_code=401, detail="Unauthorized: Invalid passphrase")
    return True
