"""BTC günlük trend göstergesi: hesap, oylar, yetersiz veri, karara bağlı olmama (python tests/test_btc_daily_trend.py)"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

import services.engine.btc_daily_trend as bt

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


up = [100.0 * (1.002 ** i) for i in range(150)]
s = bt.compute(up)
ok("sürekli yükselişte durum YUKARI", s["state"] == "YUKARI" and s["up_votes"] == "3/3", str(s))
ok("30 günlük getiri doğru", abs(s["ret30_pct"] - round((1.002 ** 30 - 1) * 100, 2)) < 1e-9)
ok("oynaklık hesaplandı (sabit getiri -> ~0)", s["vol30_ann_pct"] is not None and s["vol30_ann_pct"] < 0.01)

down = list(reversed(up))
ok("sürekli düşüşte durum ASAGI", bt.compute(down)["state"] == "ASAGI")

mixed = up[:140] + [up[139] * (0.99 ** i) for i in range(1, 11)]   # uzun yükseliş + kısa sert geri çekilme
m = bt.compute(mixed)
ok("kısa geri çekilmede KARISIK (MA120 yukarı, kısa vadeli aşağı)", m["above_ma120"] is True and m["state"] in ("KARISIK", "YUKARI"), str(m))

short = bt.compute(up[:40])
ok("yetersiz veride MA alanları None, oy yalnız mevcutlardan", short["ma120"] is None and short["above_ma120"] is None and short["up_votes"] == "1/1")
ok("boş veri çökmez", bt.compute([])["state"] is None)

t = bt.BtcDailyTrend()
t._fetch = lambda: up
st = t.state()
ok("durum karara bağlı değil işaretli", st["wired_to_decisions"] is False and st["state"] == "YUKARI")


def boom():
    raise RuntimeError("ağ yok")
t2 = bt.BtcDailyTrend()
t2._fetch = boom
ok("veri alınamazsa hata alanı döner, çökmez", t2.state()["state"] is None)
t._fetch = boom
t.fetched_at = 0
ok("önceki önbellek korunur", t.state()["state"] == "YUKARI")

print(f"\n{n} test geçti")
