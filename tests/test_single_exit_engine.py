"""Tek çıkış motoru: sabit yüzdeli iz sürücüler R-birimli canlı politikayı ezmez (python tests/test_single_exit_engine.py)"""
import asyncio, inspect, os, sys
from types import SimpleNamespace as NS
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
# CANLI VERİTABANI YALITIMI: yerel .env uzak Postgres'e bağlı; bu test botun modüllerini içe aktarır (yükleme/kayıt).
# Testler canlı DB'ye ASLA yazmamalı (2026-10-15: test_honest_orders canlı trade_history'ye sahte satır yazmıştı).
os.environ["USE_POSTGRES"] = "false"

import services.market_feed.live_stream as LS
from services.engine import learned_params as LP
from services.risk_engine import dynamic_exit as DX
from services.risk_engine import dynamic_sl_tp as DST

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


_get, _en = LP.get, DX.ENABLED
try:
    for pol, want in (("DYN_PLUS", False), ("DYN_HALF", False), ("DYN", False), ("TRAIL", True), ("FIXED", True)):
        LP.get = lambda k, d=None, _p=pol: _p if k == "live_policy" else d
        ok(f"politika {pol}: eski iz sürücü {'açık' if want else 'kapalı'}", LS.LiveTradeManager._legacy_trailing_active() is want)
    LP.get = lambda k, d=None: "DYN_PLUS" if k == "live_policy" else d
    DX.ENABLED = False
    ok("dinamik çıkış kapalıysa eski yol çalışır (güvenli geri düşüş)", LS.LiveTradeManager._legacy_trailing_active() is True)
finally:
    LP.get, DX.ENABLED = _get, _en


class FakeLTM:
    def __init__(self, positions):
        self.positions = positions
        self.calls = []

    def _dynamic_exit_step(self, pos, price, sym):
        self.calls.append((pos.symbol, price, sym))
        pos.stop_loss_price += 1.0          # sıkılaştırma simülasyonu


async def _ui(*a, **k):
    return None


real_ltm = LS.live_trade_manager
try:
    mk = lambda sym, market, side="BUY": NS(symbol=sym, market=market, side=side, status="OPEN", stop_loss_price=90.0,
                                            target_profit_price=110.0, highest_price_seen=100.0)
    fake = FakeLTM({"a": mk("AAPL", "NASDAQ"), "b": mk("BTCUSDT", "CRYPTO"), "c": mk("TSLA", "NASDAQ", "SELL")})
    LS.live_trade_manager = fake
    drm = DST.DynamicRiskManager()
    drm._notify_ui = _ui
    asyncio.run(drm.on_price_update("AAPL", 105.0))
    asyncio.run(drm.on_price_update("BTCUSDT", 105.0))
    asyncio.run(drm.on_price_update("TSLA", 95.0))
    ok("NASDAQ long tick -> R-birimli canlı adıma devredilir", fake.calls == [("AAPL", 105.0, "AAPL")], str(fake.calls))
    ok("kripto tick işlenmez (Alpaca kripto fiyatı Binance'ten farklı)", all(c[0] != "BTCUSDT" for c in fake.calls))
    ok("short pozisyon devredilmez (dinamik çıkış yalnız long)", all(c[0] != "TSLA" for c in fake.calls))
    ok("tick zirveyi günceller", fake.positions["a"].highest_price_seen == 105.0)
finally:
    LS.live_trade_manager = real_ltm

src = inspect.getsource(DST.DynamicRiskManager)
ok("tick yöneticisinde broker çağrısı YOK (kâğıt kripto gerçek emre dokunamaz)", "get_broker" not in src and "update_bracket_orders" not in src)
ok("sabit yüzdeli basamaklar kaldırıldı", "0.028" not in src and "0.022" not in src and "0.018" not in src)
ok("abonelik pozisyonun piyasasından (NEAR_TRY hisse akışına yazılmaz)",
   'mk == "NASDAQ"' in open("services/broker/alpaca_data_stream.py", encoding="utf-8").read())

# ── başa-baş tabanı: "+%2 kâr görmeden başa-baş alınmaz" (eski kalkanın kuralı, R-birimli politikada)
kw = dict(entry=100.0, sl=98.8, tp=102.16, init_tp=102.16, init_sl=98.8, elapsed_min=10.0, max_hold_min=240.0,
          atr_pct_now=0.5, atr_pct_entry=0.5, cost_pct=0.4, giveback=0.4)
r0 = DX.manage(price=101.5, peak=101.5, **kw)
ok("tabansız: küçük bant TP'sinde +%1.5'te SL girişe çıkıyordu (kural ihlali)", r0["sl"] >= 100.0, str(r0))
r1 = DX.manage(price=101.5, peak=101.5, be_min_pct=2.0, **kw)
ok("taban %2: +%1.5 zirvede SL girişin altında kalır", r1["sl"] < 100.0, str(r1))
r2 = DX.manage(price=102.1, peak=102.1, be_min_pct=2.0, **kw)
ok("taban %2: +%2.1 zirvede başa-baş+ serbest", r2["sl"] >= 100.0, str(r2))
r3 = DX.manage(price=100.1, peak=100.3, be_min_pct=2.0, elapsed_min=200.0,
               **{k: v for k, v in kw.items() if k != "elapsed_min"})
ok("taban, girişin ALTINDAKİ zarar azaltıcı sıkılaştırmayı engellemez (zaman çürümesi)", 98.8 < r3["sl"] < 100.0, str(r3))

from services.risk_engine import exit_policies as XP
race = XP.PolicyRace(100.0, 2.16, 1.2, 0.5, 2, "NEUTRAL", 240.0, 0.4, be_min_pct=2.0)
ok("politika yarışı tabanı saklar ve geri yükler", XP.PolicyRace.from_dict(race.to_dict()).be_min == 2.0)
ok("eski kayıt (be_min yok) yüklenir, taban 0", XP.PolicyRace.from_dict({**race.to_dict(), "be_min": None}).be_min == 0.0
   and XP.PolicyRace.from_dict({k: v for k, v in race.to_dict().items() if k != "be_min"}).be_min == 0.0)
ok("kripto tabanı profilden >= %2", DX.be_floor("SOLUSDT", "CRYPTO", 150.0) >= 2.0)

print(f"\nTAMAM: {n} kontrol geçti")
