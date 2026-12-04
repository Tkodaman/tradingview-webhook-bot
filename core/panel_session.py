"""
PANEL OTURUM KORUMASI (saf ASGI: HTTP + WebSocket)  — 2026-12-04
=================================================================
Neden: HTML sayfaları auth_token çerezini kontrol ediyordu ama /api/* uçları (pozisyon kapatma, reset, mod değiştirme...)
çerezsiz de çağrılabiliyordu (AccessGuard yalnız DASHBOARD_PASSWORD tanımlıysa devreye giriyor).

Roller (çerez = passphrase'ten türetilmiş HMAC; çerezde sır yok):
  * admin  : PANEL_USER / PANEL_PASSWORD  -> her şey.
  * guest  : PANEL_GUEST_USER / PANEL_GUEST_PASSWORD (.env; tanımlı değilse misafir girişi KAPALI)
             -> yalnız okuma: GET/HEAD/OPTIONS + WebSocket yayını. IDE / ajan / LLM sohbet uçları tamamen kapalı.
  * yok    : /api ve /ws için 401; yazma (POST/PUT/PATCH/DELETE) her yolda 401.
Muaf: localhost (Telegram botu, konsey raporu, iç çağrılar), /webhook (kendi passphrase+token koruması), /login, /static, /health.
Betikler için: admin panel kimliğiyle HTTP Basic de kabul edilir.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
from typing import Optional

LOOPBACK = {"127.0.0.1", "::1", "localhost"}
EXEMPT_PREFIXES = ("/webhook", "/login", "/logout", "/static", "/health", "/favicon")
READ_METHODS = {"GET", "HEAD", "OPTIONS"}
GUEST_DENY_PREFIXES = ("/api/ide", "/api/agent", "/api/chat", "/api/copilot", "/api/llm-intelligence")
PROTECTED_PREFIXES = ("/api", "/ws")


def _secret() -> bytes:
    from core.config import settings
    return str(settings.passphrase).encode("utf-8")


def admin_token() -> str:
    return hmac.new(_secret(), b"panel-session-v1", hashlib.sha256).hexdigest()   # eski çerezlerle uyumlu


def guest_token() -> str:
    return hmac.new(_secret(), b"panel-guest-readonly-v1", hashlib.sha256).hexdigest()


def guest_enabled() -> bool:
    return bool((os.getenv("PANEL_GUEST_USER") or "").strip() and (os.getenv("PANEL_GUEST_PASSWORD") or "").strip())


def role_of_token(token: Optional[str]) -> Optional[str]:
    if not token:
        return None
    t = str(token).encode("utf-8")
    if hmac.compare_digest(t, admin_token().encode("utf-8")):
        return "admin"
    if guest_enabled() and hmac.compare_digest(t, guest_token().encode("utf-8")):
        return "guest"
    return None


def check_login(username: str, password: str) -> Optional[str]:
    """Giriş formu: 'admin' | 'guest' | None. Sabit zamanlı karşılaştırma."""
    from core.config import settings
    u_in = (username or "").strip().lower().encode("utf-8")
    p_in = (password or "").strip().encode("utf-8")
    a_user = (os.getenv("PANEL_USER", "kodaman") or "kodaman").strip().lower().encode("utf-8")
    a_pw = (os.getenv("PANEL_PASSWORD") or settings.passphrase or "").strip().encode("utf-8")
    if hmac.compare_digest(u_in, a_user) & hmac.compare_digest(p_in, a_pw):
        return "admin"
    if guest_enabled():
        g_user = os.getenv("PANEL_GUEST_USER", "").strip().lower().encode("utf-8")
        g_pw = os.getenv("PANEL_GUEST_PASSWORD", "").strip().encode("utf-8")
        if hmac.compare_digest(u_in, g_user) & hmac.compare_digest(p_in, g_pw):
            return "guest"
    return None


def _cookie(headers, name: str) -> Optional[str]:
    for k, v in headers:
        if k == b"cookie":
            for part in v.decode("latin-1").split(";"):
                key, _, val = part.strip().partition("=")
                if key == name:
                    return val
    return None


def _basic_role(headers) -> Optional[str]:
    for k, v in headers:
        if k == b"authorization":
            h = v.decode("latin-1")
            if h.lower().startswith("basic "):
                try:
                    u, _, p = base64.b64decode(h[6:].strip()).decode("utf-8").partition(":")
                    return check_login(u, p)
                except Exception:
                    return None
    return None


class PanelSessionGuard:
    def __init__(self, app):
        self.app = app

    async def _deny(self, scope, receive, send, status: int, msg: str):
        if scope["type"] == "websocket":
            await receive()
            return await send({"type": "websocket.close", "code": 4401 if status == 401 else 4403})
        body = ('{"detail":"%s"}' % msg).encode("utf-8")
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json; charset=utf-8"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        path = scope.get("path", "") or "/"
        ip = (scope.get("client") or ("", 0))[0]
        if ip in LOOPBACK or any(path.startswith(p) for p in EXEMPT_PREFIXES):
            return await self.app(scope, receive, send)
        method = scope.get("method", "GET").upper() if scope["type"] == "http" else "GET"
        headers = scope.get("headers", [])
        role = role_of_token(_cookie(headers, "auth_token")) or _basic_role(headers)
        if role == "admin":
            return await self.app(scope, receive, send)
        if role == "guest":
            if any(path.startswith(p) for p in GUEST_DENY_PREFIXES):
                return await self._deny(scope, receive, send, 403, "Misafir hesabi bu bolume erisemez")
            if method not in READ_METHODS:
                return await self._deny(scope, receive, send, 403, "Misafir hesabi salt-okumadir: degisiklik yapilamaz")
            return await self.app(scope, receive, send)
        # kimliksiz: sayfalar kendi /login yönlendirmesini yapar; API / WS / yazma kapalı
        if method not in READ_METHODS or any(path.startswith(p) for p in PROTECTED_PREFIXES):
            return await self._deny(scope, receive, send, 401, "Authentication required")
        return await self.app(scope, receive, send)
