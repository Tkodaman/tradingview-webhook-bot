"""Panel erişim koruması: kapalıyken etkisiz, açıkken 401, muafiyetler, WebSocket, kaba kuvvet (python tests/test_access_guard.py)"""
import asyncio
import base64
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

from core.access_guard import AccessGuard, MAX_FAILS

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


async def inner(scope, receive, send):
    if scope["type"] == "websocket":
        await receive()
        await send({"type": "websocket.accept"})
        return
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ICERIK"})


def call(guard, path="/api/positions/active", ip="8.8.8.8", auth=None, kind="http"):
    sent = []
    headers = [(b"authorization", auth.encode())] if auth else []
    scope = {"type": kind, "path": path, "client": (ip, 5555), "headers": headers}

    async def receive():
        return {"type": "websocket.connect"} if kind == "websocket" else {"type": "http.request"}

    async def send(m):
        sent.append(m)
    asyncio.run(guard(scope, receive, send))
    return sent


def basic(u, p):
    return "Basic " + base64.b64encode(f"{u}:{p}".encode()).decode()


off = AccessGuard(inner, user="admin", password="")
ok("şifre tanımsız: koruma KAPALI (eski davranış)", call(off)[0]["status"] == 200)

g = AccessGuard(inner, user="admin", password="Guclu-Sifre-123")
r = call(g)
ok("kimliksiz dış istek: 401 + Basic başlığı", r[0]["status"] == 401 and any(k == b"www-authenticate" for k, _ in r[0]["headers"]))
ok("kapatma ucu da korunur", call(g, "/api/positions/close/POS-X")[0]["status"] == 401)
ok("yanlış şifre: 401", call(g, auth=basic("admin", "yanlis"))[0]["status"] == 401)
ok("doğru kimlik: geçer", call(g, auth=basic("admin", "Guclu-Sifre-123"))[0]["status"] == 200)
ok("yanlış kullanıcı: 401", call(g, auth=basic("root", "Guclu-Sifre-123"))[0]["status"] == 401)
ok("localhost muaf (Telegram botu / VPS araçları)", call(g, ip="127.0.0.1")[0]["status"] == 200)
ok("IPv6 localhost muaf", call(g, ip="::1")[0]["status"] == 200)
ok("/webhook muaf (TradingView; kendi passphrase'i var)", call(g, "/webhook")[0]["status"] == 200)
ok("/webhookx gibi benzer yol da muaf DEĞİL olmamalı: sahte önek kabul edilir mi?", call(g, "/api/webhook")[0]["status"] == 401)

ws = call(g, "/ws/live", kind="websocket")
ok("kimliksiz WebSocket kapatılır (4401)", ws[0]["type"] == "websocket.close" and ws[0]["code"] == 4401)
ws = call(g, "/ws/live", kind="websocket", auth=basic("admin", "Guclu-Sifre-123"))
ok("kimlikli WebSocket kabul edilir", ws[0]["type"] == "websocket.accept")

b = AccessGuard(inner, user="admin", password="Guclu-Sifre-123")
for _ in range(MAX_FAILS):
    last = call(b, ip="6.6.6.6", auth=basic("admin", "x"))
ok(f"{MAX_FAILS} başarısız denemeden sonra 429", last[0]["status"] == 429, last[0]["status"])
ok("kilitliyken DOĞRU şifre bile 10 dk geçmez", call(b, ip="6.6.6.6", auth=basic("admin", "Guclu-Sifre-123"))[0]["status"] == 429)
ok("başka adres etkilenmez", call(b, ip="7.7.7.7", auth=basic("admin", "Guclu-Sifre-123"))[0]["status"] == 200)
print(f"\n{n} kontrol geçti.")
