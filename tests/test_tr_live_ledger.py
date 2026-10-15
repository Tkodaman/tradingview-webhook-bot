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
G.try_balance = lambda: 1e9                     # bol serbest TRY (tavan belirler); gerçek borsaya gidilmez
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

# 3) kâğıt defter 8'e kadar dolar; gerçek giriş buna TAKILMAZ
for s in ("BBBUSDT", "CCCUSDT", "DDDUSDT", "EEEUSDT", "FFFUSDT", "GGGUSDT", "HHHUSDT"):
    assert open_(s, 100.0) is not None, s
paper_n = sum(1 for p in m.positions.values() if p.is_paper)
ok("kâğıt defterde 8 pozisyon", paper_n == 8, paper_n)
ok("9. kâğıt pozisyon reddedilir (8 sınırı)", open_("IIIUSDT", 100.0) is None)
r2 = open_("NEARUSDT", 60.0, live=True)
ok("kâğıt defter doluyken gerçek giriş açılabilir", r2 is not None and r2.tr_live, r2)

# 4) gerçek defter 5 varlıkta dolar (sert üst sınır); kâğıt bundan etkilenmez
r3 = open_("LINKUSDT", 15.0, live=True)
ok("3. gerçek pozisyon açılır", r3 is not None)
ok("4. gerçek pozisyon açılır", open_("AVAXUSDT", 15.0, live=True) is not None)
ok("5. gerçek pozisyon açılır", open_("DOTUSDT", 15.0, live=True) is not None)
ok("6. gerçek pozisyon reddedilir (5 sert üst sınır)", open_("XRPUSDT", 5.0, live=True) is None)
cap = G.capacity(m.positions.values(), 50.0, 1e9)
ok("gerçek kapasite 5/5", cap["count"] == 5 and cap["slots_left"] == 0, cap)

# 5) bütçe tavanı: 10.000 TL (=200$) aşan gerçek giriş reddedilir
m.positions.clear()
ok("200$ üstü (10.000 TL) gerçek giriş reddedilir", open_("UNIUSDT", 210.0, live=True) is None)
ok("200$ gerçek giriş açılır", open_("UNIUSDT", 190.0, live=True) is not None)
ok("kalan 10$: ikinci gerçek giriş (50$) bütçeyi aşar -> reddedilir", open_("NEARUSDT", 50.0, live=True) is None)

# 5b) BOT BÜTÇEYİ YÖNETİR: gerçek serbest TRY bakiyesi tavandan azsa bütçe ona göre dinamik
m.positions.clear()
G.try_balance = lambda: 3000.0                  # serbest 3.000 TL -> harcanabilir 2.940 TL (~58.8$)
ok("bakiye 3.000 TL: 60$ giriş reddedilir", open_("UNIUSDT", 60.0, live=True) is None)
ok("bakiye 3.000 TL: 50$ giriş açılır", open_("UNIUSDT", 50.0, live=True) is not None)
G.try_balance = lambda: 0.0
m.positions.clear()
ok("bakiye 0/okunamıyor: gerçek giriş yok", open_("UNIUSDT", 30.0, live=True) is None)
ok("bakiye 0: kâğıt giriş çalışır", open_("AAAUSDT", 100.0) is not None)
G.try_balance = lambda: 1e9

# 6) kur yoksa gerçek giriş yapılmaz (kâğıt etkilenmez)
m.positions.clear()
G.usdt_try_rate = lambda: 0.0
ok("USDT/TRY yokken gerçek giriş reddedilir", open_("UNIUSDT", 60.0, live=True) is None)
ok("USDT/TRY yokken kâğıt giriş çalışır", open_("AAAUSDT", 100.0) is not None)

m.positions.clear()
print(f"\n{n} kontrol geçti.")
