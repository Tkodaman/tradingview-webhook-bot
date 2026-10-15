"""Gerçek TR girişi ile kâğıt defteri birbirinin kotasını/bütçesini etkilemez; is_paper oluşturulurken tek yerde belirlenir
(python tests/test_tr_live_ledger.py)"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"   # yerel .env canlı Postgres'e bağlı; test canlı DB'ye dokunmaz

import services.market_feed.live_stream as LS
from services.engine import tr_live_gate as G
from core.config import settings

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


m = LS.live_trade_manager
m.save_state = lambda: None                     # test hiçbir DB'ye yazmaz
LS.db_manager.insert_trade_history = lambda *a, **k: None
m.positions.clear()
m.is_macro_standby = False
m.cooldown_list.clear()
G.usdt_try_rate = lambda: 50.0                  # sabit kur; gerçek borsaya gidilmez
settings.trading_mode = "PAPER"
assert settings.is_paper


def open_(sym, cap, live=False, price=10.0):
    return m.open_position(symbol=sym, capital=cap, side="BUY", tp_pct=6.0, sl_pct=3.0, entry_price_override=price,
                           atr_value=0.2, qty_override=cap / price, status="OPEN", live_tr=live)


# 1) PAPER modda kripto kâğıt doğar (eskiden TR override yüzünden is_paper=False 'gerçek' hayalet doğuyordu)
p1 = open_("AAAUSDT", 100.0)
ok("PAPER kripto: is_paper=True, tr_live=False", p1 is not None and p1.is_paper is True and p1.tr_live is False, p1)

# 2) gerçek TR girişi
r1 = open_("UNIUSDT", 60.0, live=True)
ok("gerçek TR girişi: is_paper=False, tr_live=True", r1 is not None and r1.is_paper is False and r1.tr_live is True, r1)

# 3) kâğıt defter 6'ya kadar dolar; gerçek giriş buna TAKILMAZ
for s in ("BBBUSDT", "CCCUSDT", "DDDUSDT", "EEEUSDT", "FFFUSDT"):
    assert open_(s, 100.0) is not None, s
paper_n = sum(1 for p in m.positions.values() if p.is_paper)
ok("kâğıt defterde 6 pozisyon", paper_n == 6, paper_n)
ok("7. kâğıt pozisyon reddedilir (6 sınırı)", open_("GGGUSDT", 100.0) is None)
r2 = open_("NEARUSDT", 60.0, live=True)
ok("kâğıt defter doluyken gerçek giriş açılabilir", r2 is not None and r2.tr_live, r2)

# 4) gerçek defter 3'te dolar; kâğıt bundan etkilenmez
r3 = open_("LINKUSDT", 60.0, live=True)
ok("3. gerçek pozisyon açılır", r3 is not None)
ok("4. gerçek pozisyon reddedilir (3 sınırı)", open_("XRPUSDT", 60.0, live=True) is None)
cap = G.capacity(m.positions.values(), 50.0)
ok("gerçek kapasite 3/3, kullanılan ~9000 TL (giriş kayması %0.08 dahil)", cap["count"] == 3 and abs(cap["used_try"] - 9000.0) < 20.0, cap)

# 5) bütçe tavanı: 10.000 TL (=200$) aşan gerçek giriş reddedilir
m.positions.clear()
ok("200$ üstü (10.000 TL) gerçek giriş reddedilir", open_("UNIUSDT", 210.0, live=True) is None)
ok("200$ gerçek giriş açılır", open_("UNIUSDT", 190.0, live=True) is not None)
ok("kalan 10$: ikinci gerçek giriş (50$) bütçeyi aşar -> reddedilir", open_("NEARUSDT", 50.0, live=True) is None)

# 6) kur yoksa gerçek giriş yapılmaz (kâğıt etkilenmez)
m.positions.clear()
G.usdt_try_rate = lambda: 0.0
ok("USDT/TRY yokken gerçek giriş reddedilir", open_("UNIUSDT", 60.0, live=True) is None)
ok("USDT/TRY yokken kâğıt giriş çalışır", open_("AAAUSDT", 100.0) is not None)

m.positions.clear()
print(f"\n{n} kontrol geçti.")
