"""Binance TR gerçek giriş kapısı: karar mantığı, kapasite, kâğıt/gerçek kota ayrımı (python tests/test_tr_live_gate.py)"""
import os, sys
from types import SimpleNamespace as NS
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"   # yerel .env canlı Postgres'e bağlı; test canlı DB'ye dokunmaz

from core.config import settings
from services.engine import tr_live_gate as G

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


def pos(sym, nominal, tr_live=True, paper=False, status="OPEN", market="CRYPTO"):
    return NS(symbol=sym, nominal_value=nominal, tr_live=tr_live, is_paper=paper, status=status, market=market)


RATE = 50.0
EMPTY = G.capacity([], RATE)
BASE = dict(enabled=True, listed=True, mem_safe=True, darwin_ok=True, regime="BULL", score=7.0, required_score=6.0,
            tp_pct=6.2, cost_pct=0.4, caps=EMPTY, usdtry=RATE, min_net_tp=4.0)

# ── politika sabitleri (kullanıcı kararı)
ok("toplam bütçe 10.000 TL, en çok 3 varlık", settings.tr_live_budget_try == 10000.0 and settings.tr_live_max_positions == 3)
ok("net hedef tabanı %4", settings.tr_live_min_net_tp_pct == 4.0)
ok("PAPER modda kripto kâğıt kotası 6 (kullanıcı kararı)", settings.is_paper and settings.max_positions_for("CRYPTO") == 6, settings.max_positions_for("CRYPTO"))

# ── kapasite
ok("boş defter: 3 yuva, varlık başına ~3333 TL", EMPTY["slots_left"] == 3 and abs(EMPTY["alloc_try"] - 3333.33) < 0.01, EMPTY)
c1 = G.capacity([pos("UNIUSDT", 60.0)], RATE)                 # 60$ x 50 = 3000 TL kullanılmış
ok("1 pozisyon: 2 yuva, kalan 7000 TL", c1["slots_left"] == 2 and c1["remaining_try"] == 7000.0, c1)
c3 = G.capacity([pos("A", 60), pos("B", 60), pos("C", 60)], RATE)
ok("3 pozisyon: kota dolu, ayrılacak tutar 0", c3["slots_left"] == 0 and c3["alloc_try"] == 0.0, c3)
cb = G.capacity([pos("A", 120), pos("B", 70)], RATE)          # 9500 TL kullanılmış
ok("bütçe sınırı: kalan 500 TL ile ayrılan 500", cb["slots_left"] == 1 and cb["alloc_try"] == 500.0, cb)
ok("kâğıt pozisyonlar gerçek kotayı TÜKETMEZ", G.capacity([pos("X", 500, tr_live=False, paper=True)] * 6, RATE)["count"] == 0)
ok("kullanıcının elle aldığı/senkronlu (tr_live=False) bakiye sayılmaz", G.capacity([pos("NEAR_TRY", 800, tr_live=False)], RATE)["count"] == 0)
ok("kapanmış pozisyon sayılmaz", G.capacity([pos("A", 60, status="CLOSED_SL")], RATE)["count"] == 0)
ok("NASDAQ pozisyonu sayılmaz", G.capacity([pos("AAPL", 60, market="NASDAQ")], RATE)["count"] == 0)

# ── karar
ok("tüm koşullar sağlanınca izin", G.decide(**BASE)[0] is True, G.decide(**BASE))
ok("özellik kapalıysa red", G.decide(**{**BASE, "enabled": False}) == (False, "TR_LIVE_KAPALI"))
ok("Binance TR'de çifti yoksa red (global varlık kâğıtta kalır)", G.decide(**{**BASE, "listed": False}) == (False, "BINANCE_TR_DE_YOK"))
ok("USDT/TRY yoksa red (sabit kur uydurulmaz)", G.decide(**{**BASE, "usdtry": 0.0}) == (False, "USDTRY_YOK"))
ok("çöküş rejimi red", G.decide(**{**BASE, "regime": "CRASH"}) == (False, "COKUS_REJIMI"))
ok("Darwin PANIC_CRASH red", G.decide(**{**BASE, "darwin_regime": "PANIC_CRASH"}) == (False, "COKUS_REJIMI"))
ok("hafıza karantinası red", G.decide(**{**BASE, "mem_safe": False}) == (False, "HAFIZA_KARANTINASI"))
ok("Darwin defansı red", G.decide(**{**BASE, "darwin_ok": False}) == (False, "DARWIN_DEFANS"))
ok("skor baraj altında red (şeridin -2 gevşetmesi YOK)", G.decide(**{**BASE, "score": 5.0})[0] is False)
ok("yatay rejimde baraj +0.5: 6.2 geçer, 6.0 reddedilir",
   G.decide(**{**BASE, "regime": "SIDEWAYS", "score": 6.5})[0] is True and G.decide(**{**BASE, "regime": "SIDEWAYS", "score": 6.2})[0] is False)
ok("net hedef %4 altı red", G.decide(**{**BASE, "tp_pct": 4.3})[0] is False)       # 4.3 - 0.4 = 3.9
ok("net hedef tam %4 geçer", G.decide(**{**BASE, "tp_pct": 4.4})[0] is True)       # 4.4 - 0.4 = 4.0
ok("kota dolu red", G.decide(**{**BASE, "caps": c3})[0] is False and "KOTA_DOLU" in G.decide(**{**BASE, "caps": c3})[1])
ok("kalan 100 TL (asgari 150 altı) red", G.decide(**{**BASE, "caps": G.capacity([pos("A", 198)], RATE)})[0] is False)    # 9900 TL kullanıldı
ok("kalan 200 TL (asgari üstü) geçer", G.decide(**{**BASE, "caps": G.capacity([pos("A", 196)], RATE)})[0] is True)        # 9800 TL kullanıldı

# ── sembol / liste
ok("taban varlık", G.base_asset("UNIUSDT") == "UNI" and G.base_asset("NEAR_TRY") == "NEAR" and G.base_asset("BINANCE:BTCUSDT") == "BTC")


class FakeClient:
    def __init__(self, known): self.known = known
    def get_symbol_info(self, s): return {"symbol": s, "quoteAsset": "TRY"} if s in self.known else {}


G._listed_cache.clear()
b = NS(client=FakeClient({"UNI_TRY", "NEAR_TRY"}))
ok("TR'de listeli varlık", G.is_listed_on_tr("UNIUSDT", b) is True)
ok("TR'de olmayan varlık (SNDKB)", G.is_listed_on_tr("SNDKBUSDT", b) is False)
ok("stabil/TRY listeli sayılmaz", G.is_listed_on_tr("USDTTRY", b) is False)
G._listed_cache.clear()
ok("borsa hatası = False (fail-closed)", G.is_listed_on_tr("UNIUSDT", NS(client=NS(get_symbol_info=lambda s: (_ for _ in ()).throw(RuntimeError("x"))))) is False)

print(f"\n{n} kontrol geçti.")
