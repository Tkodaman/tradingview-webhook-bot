"""Claude köprüsü: anahtar havuzu, sınır algısı + bekleme, yedek zincir, gizlilik (python tests/test_claude_bridge.py)"""
import json
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

# Ortam: gerçek anahtarlara dokunma; deterministik havuz
for k in ("CLAUDE_API_KEY", "CLAUDE_API_KEYS", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_FALLBACK"):
    os.environ.pop(k, None)
os.environ["CLAUDE_API_BASE"] = "https://a.example/v1"
os.environ["CLAUDE_API_KEY"] = "KEY-ONE-secret"
os.environ["CLAUDE_API_KEYS"] = "KEY-TWO-secret, https://b.example/v1|KEY-THREE-secret ; KEY-ONE-secret"
os.environ["CLAUDE_MODEL_NAME"] = "test-model"

import services.ai.claude_agent as ca

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


def fresh():
    from services.ai import token_economy as _te
    _te._cache.clear()                     # yanıt önbelleği senaryolar arasında taşınmasın (her senaryo gerçek çağrıyı sınar)
    a = ca.ClaudeAgentService()
    a._min_interval = 0.0
    return a


def reply(text="merhaba", tokens=7):
    return 200, {}, json.dumps({"choices": [{"message": {"content": text}}], "usage": {"total_tokens": tokens}})


# 1) havuz: 3 benzersiz anahtar, 'adres|jeton' biçimi, tekrar elenir
a = fresh()
ok("3 benzersiz anahtar (tekrar elendi)", len(a._slots) == 3, len(a._slots))
ok("'adres|jeton' ayrı adres alır", a._slots[2].base == "https://b.example/v1" and a._slots[0].base == "https://a.example/v1")

# 2) 429 hız sınırı: sıradaki anahtara geçer, ilk anahtar beklemeye alınır
calls = []
def post1(base, key, payload, timeout):
    calls.append(key)
    if key == "KEY-ONE-secret":
        return 429, {"Retry-After": "30"}, "rate limit"
    return reply("ikinciden")
a = fresh(); a._post = post1
out = a.chat("selam")
ok("429'da sıradaki anahtardan yanıt gelir", out == "ikinciden", out)
ok("429 alan anahtar bekleme durumunda (Retry-After=30)", not a._slots[0].available(__import__("time").time()) and 20 < a._slots[0].cooldown_until - __import__("time").time() <= 31)
ok("sağlayıcı kaydı claude:parmak izi", a.last_provider.startswith("claude:"), a.last_provider)

# 3) bekleyen anahtar atlanır
calls.clear()
a._rr = 0
a.chat("tekrar")
ok("bekleyen anahtara tekrar gidilmez", "KEY-ONE-secret" not in calls, calls)

# 4) kota/bakiye ifadesi: uzun bekleme (1 sa); 401: 6 sa; 5xx: kısa
def post2(base, key, payload, timeout):
    return {"KEY-ONE-secret": (429, {}, "weekly quota exceeded"), "KEY-TWO-secret": (401, {}, "bad token"), "KEY-THREE-secret": (503, {}, "down")}[key]
a = fresh(); a._post = post2; a._fallback = False
out = a.chat("x")
t = __import__("time").time()
ok("kota ifadesi ~1 saat bekleme", 3000 < a._slots[0].cooldown_until - t <= 3601)
ok("401 ~6 saat bekleme", 20000 < a._slots[1].cooldown_until - t <= 21601)
ok("5xx kısa bekleme", 0 < a._slots[2].cooldown_until - t <= 21)
ok("hepsi başarısız + yedek kapalı -> [CLAUDE_ERROR]", out.startswith("[CLAUDE_ERROR]"), out)

# 5) yedek zincir: tüm anahtarlar beklemedeyken llm_gateway devreye girer
import services.ai.llm_gateway as gw
gw_calls = []
def fake_gemini(messages, model=None, max_tokens=2000, timeout=60.0):
    gw_calls.append(messages)
    return "yedekten yanıt"
orig = gw.gemini_chat
gw.gemini_chat = fake_gemini
try:
    a._fallback = True
    out = a.chat("yedek lazım")
    ok("tüm anahtarlar beklemede -> yedek zincir yanıtlar", out == "yedekten yanıt" and a.last_provider == "yedek:gemini", (out, a.last_provider))
    ok("yedeğe kanıt kartı kuralı iletilir", "KANIT KARTI" in gw_calls[0][0]["content"])
finally:
    gw.gemini_chat = orig

# 6) 400 (model hatası) anahtarı bekletmez
def post3(base, key, payload, timeout):
    return 400, {}, "model not found"
a = fresh(); a._post = post3; a._fallback = False
a.chat("x")
ok("400 model hatası anahtarı bekletmez", all(s.available(__import__("time").time()) for s in a._slots))

# 7) ağ istisnası kısa beklemeye alır, sıradaki denenir
seq = []
def post4(base, key, payload, timeout):
    seq.append(key)
    if key == "KEY-ONE-secret":
        raise TimeoutError("zaman aşımı")
    return reply("ok", 5)
a = fresh(); a._post = post4
ok("zaman aşımında sıradaki anahtar yanıtlar", a.chat("x") == "ok" and seq[:2] == ["KEY-ONE-secret", "KEY-TWO-secret"], seq)

# 8) jeton sayacı + gizlilik: durum çıktısında anahtar metni yok
a = fresh(); a._post = lambda *x, **k: reply("y", 11)
a.chat("x")
st = json.dumps(a.status(), ensure_ascii=False)
a._post = lambda *x, **k: (_ for _ in ()).throw(AssertionError("önbellek isabetinde API çağrılmamalı"))
ok("aynı istem 10 dk içinde önbellekten (yeniden faturalanmaz)", a.chat("x") == "y")
ok("kullanılan jeton sayılır", sum(k["tokens"] for k in a.status()["keys"]) == 11)
ok("durum çıktısında anahtar metni YOK", not any(s in st for s in ("KEY-ONE", "KEY-TWO", "KEY-THREE", "secret")), st)

# 9) anahtar yok + yedek kapalı -> OFFLINE
for k in ("CLAUDE_API_KEY", "CLAUDE_API_KEYS"):
    os.environ.pop(k, None)
os.environ["CLAUDE_FALLBACK"] = "0"
b = ca.ClaudeAgentService()
ok("anahtar yok + yedek kapalı -> hazır değil ve OFFLINE", (not b.is_ready()) and b.chat("x") == "[CLAUDE_OFFLINE]")

# 10) analyze_signal JSON'u çözer, bozuk yanıtta WAIT'e döner
os.environ["CLAUDE_API_KEY"] = "K"; os.environ.pop("CLAUDE_FALLBACK", None)
a = fresh()
a._post = lambda *x, **k: reply('açıklama {"action":"BUY","confidence":71,"reasoning":"r","tp_suggestion":"3.0","sl_suggestion":"1.5","risk_level":"LOW"} son')
ok("analyze_signal JSON ayıklar", a.analyze_signal("X", {"rsi": 50})["action"] == "BUY")
a._post = lambda *x, **k: reply("json yok")
ok("analyze_signal bozuk yanıtta WAIT", a.analyze_signal("X", {})["action"] == "WAIT")

print(f"\n{n} kontrol geçti")
