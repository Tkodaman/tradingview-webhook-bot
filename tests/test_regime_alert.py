"""BOĞA/MEGA BOĞA rejim bildirimi: teyit süresi, bekleme süresi, sessiz başlangıç, yalnız boğa rejimleri (python tests/test_regime_alert.py)"""
import os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"
import services.engine.regime_alert as ra

n = 0
def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)

class Clock:
    t = 1_000_000.0
    def __call__(self): return self.t
clk = Clock()
sent = []
a = ra.RegimeAlerter(sender=sent.append, clock=clk)
STATS = {"CRYPTO": {"n": 90, "avg_rsi": 62.4, "avg_cmf": 0.07, "avg_vol": 1.3, "avg_chg": 1.1}}

def feed(regimes, dt=0.0):
    clk.t += dt
    return a.on_update(regimes, STATS)

# başlangıç: SIDEWAYS teyit edilir (sessiz)
feed({"CRYPTO": "SIDEWAYS"}); feed({"CRYPTO": "SIDEWAYS"}, ra.CONFIRM_S + 1)
ok("başlangıç rejimi teyidi mesaj üretmez", sent == [] and a.confirmed["CRYPTO"] == "SIDEWAYS")

# BULL'a geçiş: teyitten önce mesaj YOK
feed({"CRYPTO": "BULL"}, 10)
ok("geçişte hemen mesaj yok (teyit bekler)", feed({"CRYPTO": "BULL"}, 120) == [])
m = feed({"CRYPTO": "BULL"}, ra.CONFIRM_S)
time.sleep(0.05)
ok("5 dk teyitten sonra BOĞA mesajı", len(m) == 1 and "BOĞA / YUKARI" in m[0] and "KRİPTO" in m[0] and len(sent) == 1)
ok("mesaj: önceki rejim ve piyasa ortalaması var", "YATAY / TESTERE" in m[0] and "RSI 62.4" in m[0] and "al sinyali değildir" in m[0])
ok("aynı rejimde tekrar mesaj yok", feed({"CRYPTO": "BULL"}, 600) == [])

# titreme: BULL -> SIDEWAYS 1 dk -> BULL: teyit sayacı sıfırlanır, mesaj yok
feed({"CRYPTO": "SIDEWAYS"}, 100); feed({"CRYPTO": "BULL"}, 60)
ok("anlık titreme mesaj üretmez", feed({"CRYPTO": "BULL"}, 100) == [])

# MEGA_BOĞA'ya yükselme: ayrı mesaj
feed({"CRYPTO": "MEGA_BULL"}, 50)
m2 = feed({"CRYPTO": "MEGA_BULL"}, ra.CONFIRM_S + 1)
time.sleep(0.05)
ok("MEGA BOĞA ayrı mesaj", len(m2) == 1 and "MEGA BOĞA" in m2[0] and "BOĞA / YUKARI" in m2[0] and len(sent) == 2)

# bekleme süresi: MEGA -> BULL -> MEGA hızlıca: ikinci MEGA mesajı bekleme süresi dolmadan gitmez
feed({"CRYPTO": "BULL"}, 10); feed({"CRYPTO": "BULL"}, ra.CONFIRM_S + 1)
feed({"CRYPTO": "MEGA_BULL"}, 10)
ok("2 saat dolmadan aynı (piyasa,rejim) tekrar gitmez", feed({"CRYPTO": "MEGA_BULL"}, ra.CONFIRM_S + 1) == [])
feed({"CRYPTO": "SIDEWAYS"}, 10); feed({"CRYPTO": "SIDEWAYS"}, ra.CONFIRM_S + 1)
feed({"CRYPTO": "MEGA_BULL"}, ra.COOLDOWN_S)
m3 = feed({"CRYPTO": "MEGA_BULL"}, ra.CONFIRM_S + 1)
ok("bekleme süresi dolunca tekrar gider", len(m3) == 1)

# boğa olmayan geçişler sessiz
n_before = a.sent_count
feed({"CRYPTO": "CRASH"}, 10); feed({"CRYPTO": "CRASH"}, ra.CONFIRM_S + 1)
ok("ÇÖKÜŞ/AYI geçişi bu kanalda mesaj üretmez", a.sent_count == n_before)

# piyasalar bağımsız
b = ra.RegimeAlerter(sender=lambda s: None, clock=clk)
b.on_update({"NASDAQ": "SIDEWAYS", "BIST": "SIDEWAYS"}); clk.t += ra.CONFIRM_S + 1; b.on_update({"NASDAQ": "SIDEWAYS", "BIST": "SIDEWAYS"})
b.on_update({"NASDAQ": "BULL", "BIST": "SIDEWAYS"}); clk.t += ra.CONFIRM_S + 1
mm = b.on_update({"NASDAQ": "BULL", "BIST": "SIDEWAYS"})
ok("piyasalar bağımsız: yalnız NASDAQ boğa mesajı", len(mm) == 1 and "NASDAQ" in mm[0])

# gönderici hatası döngüyü bozmaz
c = ra.RegimeAlerter(sender=lambda s: (_ for _ in ()).throw(RuntimeError("ağ yok")), clock=clk)
c.on_update({"CRYPTO": "SIDEWAYS"}); clk.t += ra.CONFIRM_S + 1; c.on_update({"CRYPTO": "SIDEWAYS"})
c.on_update({"CRYPTO": "BULL"}); clk.t += ra.CONFIRM_S + 1
ok("gönderici hatası yutulur", len(c.on_update({"CRYPTO": "BULL"})) == 1)
time.sleep(0.05)
print(f"\n{n} test geçti")
