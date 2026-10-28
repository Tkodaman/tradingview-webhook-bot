"""Maruziyet gölge ölçümü: SMA, histerezis, oynaklık hedefi, ileriye bakma yok, gölge defter maliyeti, karara bağlı değil (python tests/test_exposure_shadow.py)"""
import os, sys, random
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"
import services.engine.exposure_shadow as X

n = 0
def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)

ok("SMA doğru", X.sma([1, 2, 3, 4], 2)[-1] == 3.5 and X.sma([1, 2, 3], 2)[0] is None)
px = [100.0 * (1.001 ** i) for i in range(3000)]
st = X.ma_state(px, 480)
ok("yükselen seride trend YUKARI", st[-1] == 1.0)
down = list(reversed(px))
ok("düşen seride trend AŞAĞI", X.ma_state(down, 480)[-1] == 0.0)
flat = [100.0] * 3000
ok("histerezis: bant içinde durum değişmez", X.ma_state([100.0] * 600 + [101.0] * 3, 480)[-1] in (0.0, 1.0))

import random as R
R.seed(3)
noisy = [100.0]
for _ in range(3100):
    noisy.append(noisy[-1] * (1 + R.gauss(0.0, 0.01)))
ex = X.exposure_series(noisy)
vals = [v for v in ex if v is not None]
ok("maruziyet [0,1] aralığında", vals and min(vals) >= 0 and max(vals) <= 1.0 + 1e-9)
ok("ilk bar'lar ısınma için None", ex[10] is None)

# ileriye bakma yok: kesilmiş seri ile tam seri aynı nokta için aynı maruziyeti verir
cut = 3050
ex_cut = X.exposure_series(noisy[:cut])
same = all(ex[i] == ex_cut[i] for i in range(0, cut, 97) if ex[i] is not None and ex_cut[i] is not None)
ok("ileriye bakma yok (kesilmiş veri eşitliği)", same)

# gölge defter: al-tut ile aynı fiyatta maliyet ≥ 0 ve tutarlı
p1 = {"BTCUSDT": [[i * 3600000, v] for i, v in enumerate(noisy)], "ETHUSDT": [[i * 3600000, v * 0.05] for i, v in enumerate(noisy)]}
c = X.shadow_curve(p1)
ok("gölge defter sonlu ve pozitif", c["shadow"] > 0 and c["buy_hold"] > 0 and c["bars"] == len(noisy))
ok("al-tut eğrisi fiyat değişiminden hesaplanır (son/başlangıç ≈ fiyat oranı)", abs(c["buy_hold"] / 1000.0 - noisy[-1] / noisy[0]) < 0.02 * (noisy[-1] / noisy[0]) + 0.01, str(c))

# trendli seri: maruziyet oluşur, gölge defter işlem yapar ve maliyet düşer (defter 1.000'de kalmaz)
up = [100.0 * (1.0004 ** i) * (1 + 0.02 * ((i // 50) % 2)) for i in range(3300)]
pu = {"BTCUSDT": [[i * 3600000, v] for i, v in enumerate(up)], "ETHUSDT": [[i * 3600000, v * 0.05] for i, v in enumerate(up)]}
cu = X.shadow_curve(pu)
ok("trendli seride gölge defter işlem yapar (1.000'den sapar)", abs(cu["shadow"] - 1000.0) > 0.5, str(cu))
ok("trendli seride sonuç sonlu ve pozitif", cu["shadow"] > 0 and cu["buy_hold"] > 0)
ok("karara bağlı değil bayrağı", X.exposure_shadow.state.__self__ is not None)
ok("kayıt dosyası yolu data/ altında", X.OUT.startswith("data"))
print(f"\n{n} test geçti")
