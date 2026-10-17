"""XR koruma: stop sıkılaştırır, ASLA kapatmaz (python tests/test_xr_protect.py)."""
import os, sys, time
from types import SimpleNamespace as NS
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
n = 0
def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1; print("  ✓", name)
from services.engine import xr_protect as X
now = 1_000_000.0

def pos(side, entry, sl, status="OPEN", sym="AAAUSDT"):
    return NS(symbol=sym, side=side, entry_price=entry, stop_loss_price=sl, status=status, trailing_stop_activated=False)

def run(p, price, xr, win=30, t=now, sym="AAAUSDT"):
    X._last.clear()
    return X.protect({"1": p}, sym, price, xr, win, now=t)

# kârdaki long: stop başa-başa çekilir, fiyatın ALTINDA kalır
p = pos("BUY", 100.0, 95.0); r = run(p, 103.0, 0.6)
ok("kârdaki BUY: stop en az başa-baş (kâr kilidi) ve fiyatın ALTINDA", 100.0 <= p.stop_loss_price < 103.0 and len(r) == 1, str(p.stop_loss_price))
ok("pozisyon durumu değişmez (KAPATILMAZ)", p.status == "OPEN")
# zarardaki long: stop giriş üstüne çekilmez; fiyatın %0.5 altı (anında stop-out YOK)
p = pos("BUY", 100.0, 90.0); run(p, 96.0, 0.6)
ok("zarardaki BUY: stop güncel fiyatın %0.5 altı (< fiyat)", abs(p.stop_loss_price - 96.0 * 0.995) < 1e-6 and p.stop_loss_price < 96.0, str(p.stop_loss_price))
ok("eski hata: giriş*0.995 (=99.5 > fiyat 96) KULLANILMAZ", p.stop_loss_price != 99.5)
# gevşetmez
p = pos("BUY", 100.0, 102.9); r = run(p, 103.0, 0.6)
ok("mevcut stop daha sıkıysa değişmez", p.stop_loss_price == 102.9 and r == [])
# SELL aynası
p = pos("SELL", 100.0, 105.0); run(p, 97.0, 0.6)
ok("kârdaki SELL: stop en fazla başa-baş ve fiyatın ÜSTÜNDE", 97.0 < p.stop_loss_price <= 100.0)
p = pos("SELL", 100.0, 110.0); run(p, 104.0, 0.6)
ok("zarardaki SELL: fiyatın %0.5 üstü", abs(p.stop_loss_price - 104.0 * 1.005) < 1e-6 and p.stop_loss_price > 104.0)
# koşullar
p = pos("BUY", 100.0, 95.0)
ok("XR >= 0.75: işlem yok", run(p, 103.0, 0.80) == [] and p.stop_loss_price == 95.0)
ok("XR yok (None): işlem yok", run(p, 103.0, None) == [])
ok("pencere < 15 dk: işlem yok (güvenilmez veri)", run(p, 103.0, 0.5, win=7) == [] and p.stop_loss_price == 95.0)
ok("başka sembol / SHADOW dokunulmaz", run(pos("BUY", 100, 95, sym="BBBUSDT"), 103.0, 0.5) == [] and run(pos("BUY", 100, 95, status="SHADOW_OPEN"), 103.0, 0.5) == [])
# kısma
X._last.clear(); p = pos("BUY", 100.0, 90.0)
a = X.protect({"1": p}, "AAAUSDT", 103.0, 0.5, 30, now=now); p.stop_loss_price = 90.0
b = X.protect({"1": p}, "AAAUSDT", 103.0, 0.5, 30, now=now + 60)
c = X.protect({"1": p}, "AAAUSDT", 103.0, 0.5, 30, now=now + 400)
ok("5 dk kısma", len(a) == 1 and b == [] and len(c) == 1)
# kaynak: kapatma çağrısı kalmadı, blok artık XR>=1.20 içinde değil
src = open("services/data_ingestion/tradingview_live_client.py", encoding="utf-8").read()
ok("istemcide close_position çağrısı yok", "close_position" not in src)
ok("koruma bloğu muazzam-fırsat koşulunun DIŞINDA", src.index("xr_protect import protect") < src.index("is_massive_opportunity = ("))
# canlı taban + maliyet (doktrin: '+%2 görmeden başa-baş yok'; kilit net zarara dönmesin)
s1 = X.new_stop("BUY", 100.0, 101.0, 95.0, 0.0, be_min_pct=2.0, cost_pct=0.4)
ok("taban görülmeden (+%1): stop girişin ALTINDA kalır", s1 is not None and s1 < 100.0, str(s1))
s2 = X.new_stop("BUY", 100.0, 102.5, 95.0, 0.0, be_min_pct=2.0, cost_pct=0.4)
ok("taban görülünce (+%2.5): stop >= giriş + maliyet + %0.1", s2 is not None and s2 >= 100.5 and s2 < 102.5, str(s2))
s3 = X.new_stop("SELL", 100.0, 99.0, 105.0, 0.0, be_min_pct=2.0, cost_pct=0.4)
ok("SELL aynası: taban görülmeden stop girişin ÜSTÜNDE", s3 is not None and s3 > 100.0, str(s3))
print(f"\nTAMAM: {n} kontrol geçti")
