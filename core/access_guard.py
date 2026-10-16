"""
PANEL / API ERİŞİM KORUMASI (HTTP Basic, saf ASGI: HTTP + WebSocket)
=====================================================================
Neden (2026-10-16): 8000 portu internete açık ve kimlik doğrulamasızdı; /api/positions/close, /close_all, /reset-account gibi
uçlar adresi bilen herkese açıktı. Dinamik IP kullanıldığı için IP beyaz listesi yerine KİMLİK ile korunur.

* DASHBOARD_PASSWORD tanımlı DEĞİLSE koruma KAPALI (eski davranış; kilitlenme riski yok). Tanımlıysa her istek şifre ister.
* Muaf: localhost (Telegram botu, VPS araçları, iç çağrılar) ve /webhook (TradingView; kendi passphrase+token korumasıyla).
* Tarayıcı Basic kimliğini aynı kökene giden tüm fetch/WebSocket isteklerine kendiliğinden ekler: panel kodu değişmez.
* Kaba kuvvet: aynı adresten 10 başarısız deneme -> 10 dk 429. Karşılaştırma sabit zamanlıdır.
"""
from __future__ import annotations

import base64
import hmac
import json
import time
from typing import Dict, List, Optional

EXEMPT_PREFIXES = ("/webhook",)
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
MAX_FAILS, WINDOW_S, LOCK_S = 10, 600.0, 600.0


class AccessGuard:
    def __init__(self, app, user: Optional[str] = None, password: Optional[str] = None):
        self.app = app
        self._user, self._password = user, password
        self.fails: Dict[str, List[float]] = {}
        self.locked: Dict[str, float] = {}

    def _creds(self):
        if self._password is not None:
            return self._user or "admin", self._password
        from core.config import settings
        return (getattr(settings, "dashboard_user", "") or "admin"), (getattr(settings, "dashboard_password", "") or "")

    def check(self, header: str, ip: str, now: Optional[float] = None) -> str:
        """'ok' | 'denied' | 'locked'."""
        now = time.time() if now is None else now
        if self.locked.get(ip, 0.0) > now:
            return "locked"
        user, pw = self._creds()
        good = False
        if header.lower().startswith("basic "):
            try:
                raw = base64.b64decode(header[6:].strip()).decode("utf-8")
                u, _, p = raw.partition(":")
                good = hmac.compare_digest(u, user) & hmac.compare_digest(p, pw)
            except Exception:
                good = False
        if good:
            self.fails.pop(ip, None)
            return "ok"
        recent = [t for t in self.fails.get(ip, []) if now - t < WINDOW_S] + [now]
        self.fails[ip] = recent
        if len(recent) >= MAX_FAILS:
            self.locked[ip] = now + LOCK_S
            self.fails.pop(ip, None)
            return "locked"
        if len(self.fails) > 5000:                      # bellek sınırı
            self.fails.pop(next(iter(self.fails)), None)
        return "denied"

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        _user, pw = self._creds()
        path = scope.get("path", "")
        ip = (scope.get("client") or ("", 0))[0]
        if not pw or ip in LOOPBACK or any(path.startswith(p) for p in EXEMPT_PREFIXES):
            return await self.app(scope, receive, send)
        header = ""
        for k, v in scope.get("headers", []):
            if k == b"authorization":
                header = v.decode("latin-1")
                break
        verdict = self.check(header, ip)
        if verdict == "ok":
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            await receive()                              # connect olayı
            return await send({"type": "websocket.close", "code": 4401})
        if verdict == "locked":
            body, status, extra = b'{"detail":"Too many attempts"}', 429, [(b"retry-after", b"600")]
        else:
            body, status, extra = b'{"detail":"Authentication required"}', 401, [(b"www-authenticate", b'Basic realm="Karargah", charset="UTF-8"')]
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())] + extra})
        await send({"type": "http.response.body", "body": body})
