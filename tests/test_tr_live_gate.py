"""Binance TR gerçek giriş kapısı: dinamik bütçe/bölüşüm, karar mantığı, kâğıt/gerçek ayrımı (python tests/test_tr_live_gate.py)"""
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
RICH = 50000.0                                     # serbest TRY bakiyesi bol
EMPTY = G.capacity([], RATE, RICH)
BASE = dict(enabled=True, listed=True, mem_safe=True, darwin_ok=True, regime="BULL", score=7.0, required_score=6.0,
            tp_pct=6.2, cost_pct=0.4, caps=EMPTY, usdtry=RATE, min_net_tp=4.0)

# ── politika sabitleri (kullanıcı kararı)
ok("tavan 10.000 TL, sert üst sınır 5 varlık, tek varlık en çok %50",
   settings.tr_live_budget_try == 10000.0 and settings.tr_live_max_positions == 5 and settings.tr_live_max_single_pct == 50.0)
ok("net hedef tabanı %4, komisyon payı %2", settings.tr_live_min_net_tp_pct == 4.0 and settings.tr_live_reserve_pct == 2.0)
ok("PAPER modda kripto kâğıt kotası 8 (kullanıcı kararı)", settings.is_paper and settings.max_positions_for("CRYPTO") == 8, settings.max_positions_for("CRYPTO"))
ok("toplam portföy kotası 8 kâğıt + 5 gerçek TR + NASDAQ 4 + BIST 2 = 19", settings.quota_total == 19 and settings.max_positions_for("CRYPTO") + settings.tr_live_max_positions + 4 + 2 == settings.quota_total)
ok("gölge arena sınırı 40", settings.shadow_total_max == 40)

# ── bölüşüm planı (saf): bot karar verir
pa = G.plan_allocation
ok("10.000 TL, 5 yuva, orta kalite: ~3333 TL", abs(pa(10000, 5, 0.5) - 3333.33) < 0.01, pa(10000, 5, 0.5))
ok("yüksek kalite daha çok (x1.3), zayıf daha az (x0.7)", pa(10000, 5, 1.0) > pa(10000, 5, 0.5) > pa(10000, 5, 0.0))
ok("kalite 1.0: 4333 TL, kalite 0: 2333 TL", abs(pa(10000, 5, 1.0) - 4333.33) < 0.01 and abs(pa(10000, 5, 0.0) - 2333.33) < 0.01)
ok("kalan bütçenin üçte biri: 6667 TL kaldıysa ~2222 TL", abs(pa(6666.67, 4, 0.5) - 2222.22) < 0.01)
ok("tek varlık bütçenin %50'sini (5.000 TL) aşmaz", pa(10000, 1, 1.0) == 5000.0, pa(10000, 1, 1.0))
ok("küçük bütçe dinamik: 500 TL -> 166,67 TL", abs(pa(500, 3, 0.5) - 166.67) < 0.01, pa(500, 3, 0.5))
ok("asgari 150 TL: 300 TL kalan -> 150", pa(300, 3, 0.5) == 150.0, pa(300, 3, 0.5))
ok("artık kullanılamayacak kadar küçükse hepsi katılır: 250 TL -> 250", pa(250, 3, 0.5) == 250.0, pa(250, 3, 0.5))
ok("asgari altı bütçe: giriş yok", pa(120, 3, 0.5) == 0.0)
ok("yuva yoksa giriş yok", pa(10000, 0, 0.5) == 0.0)
ok("kalite hesabı: baraj +%25 = tam kalite", G.quality_from_score(7.5, 6.0) == 1.0 and G.quality_from_score(6.0, 6.0) == 0.0
   and abs(G.quality_from_score(6.75, 6.0) - 0.5) < 1e-9)

# ── kapasite: gerçek bakiye
ok("bol bakiye: tavan 10.000 TL, 5 yuva", EMPTY["remaining_try"] == 10000.0 and EMPTY["slots_left"] == 5, EMPTY)
c_low = G.capacity([], RATE, 3000.0)
ok("serbest bakiye 3.000 TL: bütçe bakiyeye göre dinamik (%2 pay düşülür)", c_low["remaining_try"] == 2940.0, c_low)
ok("serbest bakiye 0: bütçe 0, giriş yok", G.capacity([], RATE, 0.0)["alloc_try"] == 0.0)
c1 = G.capacity([pos("UNIUSDT", 60.0)], RATE, RICH)               # 60$ x 50 = 3000 TL kullanılmış
ok("1 pozisyon: 4 yuva, kalan 7000 TL", c1["slots_left"] == 4 and c1["remaining_try"] == 7000.0, c1)
c5 = G.capacity([pos(s, 20.0) for s in "ABCDE"], RATE, RICH)
ok("5 pozisyon: kota dolu", c5["slots_left"] == 0 and c5["alloc_try"] == 0.0, c5)
ok("kâğıt pozisyonlar gerçek bütçeyi TÜKETMEZ", G.capacity([pos("X", 500, tr_live=False, paper=True)] * 6, RATE, RICH)["count"] == 0)
ok("kullanıcının elle aldığı/senkronlu (tr_live=False) bakiye sayılmaz", G.capacity([pos("NEAR_TRY", 800, tr_live=False)], RATE, RICH)["count"] == 0)
ok("kapanmış pozisyon sayılmaz", G.capacity([pos("A", 60, status="CLOSED_SL")], RATE, RICH)["count"] == 0)
ok("NASDAQ pozisyonu sayılmaz", G.capacity([pos("AAPL", 60, market="NASDAQ")], RATE, RICH)["count"] == 0)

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
ok("yatay rejimde baraj +0.5", G.decide(**{**BASE, "regime": "SIDEWAYS", "score": 6.5})[0] is True
   and G.decide(**{**BASE, "regime": "SIDEWAYS", "score": 6.2})[0] is False)
ok("net hedef %4 altı red / tam %4 geçer", G.decide(**{**BASE, "tp_pct": 4.3})[0] is False and G.decide(**{**BASE, "tp_pct": 4.4})[0] is True)
ok("kota dolu red", "KOTA_DOLU" in G.decide(**{**BASE, "caps": c5})[1])
ok("bakiye yokken red (BUTCE_YETERSIZ)", "BUTCE_YETERSIZ" in G.decide(**{**BASE, "caps": G.capacity([], RATE, 0.0)})[1])
ok("kalan 100 TL (asgari 150 altı) red", G.decide(**{**BASE, "caps": G.capacity([pos("A", 198)], RATE, RICH)})[0] is False)   # 9900 TL kullanıldı
ok("kalan 200 TL geçer (hepsi katılır)", G.decide(**{**BASE, "caps": G.capacity([pos("A", 196)], RATE, RICH)})[0] is True)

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

# ── TRY bakiyesi: hata = 0 (fail-closed)
G._bal_cache.update(bal=0.0, ts=0.0)
import services.broker.factory as F
orig = F.get_broker
F.get_broker = lambda *a, **k: NS(client=NS(get_asset_balance=lambda a: {"asset": "TRY", "free": "4321.5"}))
ok("TRY bakiyesi okunur", G.try_balance() == 4321.5)
G._bal_cache.update(bal=0.0, ts=0.0)
F.get_broker = lambda *a, **k: NS(client=NS(get_asset_balance=lambda a: (_ for _ in ()).throw(RuntimeError("ağ"))))
ok("bakiye okunamazsa 0 (giriş yapılmaz)", G.try_balance() == 0.0)
F.get_broker = orig
G._bal_cache.update(bal=0.0, ts=0.0)

print(f"\n{n} kontrol geçti.")
