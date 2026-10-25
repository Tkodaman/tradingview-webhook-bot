"""NASDAQ tahmini taker oranı (XR~): kotasyon kuralı, tick kuralı, pencere, yetersiz örnek, bellek tavanı (python tests/test_stock_flow.py)"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

import services.market_feed.stock_flow as sf

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


T = 1_792_000_000.0
f = sf.StockFlow()
f.on_quote("AAPL", 100.0, 100.2, T)
ok("ortanın üstü alıcı", f.on_trade("AAPL", 100.15, 10, T + 1) == 1)
ok("ortanın altı satıcı", f.on_trade("AAPL", 100.05, 10, T + 2) == -1)
ok("tam ortada tick kuralı (önceki 100.05'ten yukarı -> alıcı)", f.on_trade("AAPL", 100.10, 10, T + 3) == 1)
ok("bayat kotasyonda tick kuralı (aynı fiyat -> önceki yön)", f.on_trade("AAPL", 100.10, 10, T + 30) == 1)
ok("geçersiz kotasyon yok sayılır", (f.on_quote("AAPL", 101, 100, T + 31) or True) and f.s["AAPL"].ask == 100.2)

s = f.snapshot("AAPL", T + 40)
ok("örnek azken oran YOK (uydurma değer üretilmez)", s["ratio"] is None and "yetersiz" in s["reason"])

g = sf.StockFlow()
g.on_quote("MSFT", 10.0, 10.02, T)
for i in range(30):
    g.on_trade("MSFT", 10.019, 100, T + i)    # alıcı: 30 x 1001.9
for i in range(15):
    g.on_trade("MSFT", 10.001, 100, T + 30 + i)  # satıcı: 15 x 1000.1
snap = g.snapshot("MSFT", T + 50)
ok("oran = alıcı hacim / satıcı hacim", snap["ratio"] == round(30 * 1001.9 / (15 * 1000.1), 2), str(snap))
ok("veri yaşı son işlemden, negatif değil", snap["age_s"] == 50 - 44)
ok("yöntem işaretli (tahmini, IEX)", snap["method"] == "LEE_READY_IEX" and snap["window_min"] == sf.WINDOW_MIN)
later = g.snapshot("MSFT", T + 60 * (sf.WINDOW_MIN + 2))
ok("pencere dışı işlemler düşer", later["ratio"] is None and later["n_trades"] == 0)

h = sf.StockFlow()
old = sf.MAX_SYMBOLS
sf.MAX_SYMBOLS = 2
for sym in ("A", "B", "C"):
    h.on_quote(sym, 1, 1.01, T)
sf.MAX_SYMBOLS = old
ok("bellek tavanı: sembol sayısı sınırlı", len(h.s) == 2)
ok("bilinmeyen sembol None", f.snapshot("YOK") is None)

print(f"\n{n} test geçti")
