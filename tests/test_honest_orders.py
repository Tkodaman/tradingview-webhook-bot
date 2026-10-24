"""Borsa emri sonucu dürüst: reddedilen emir 'başarılı' sayılmaz, defter değişmez (python tests/test_honest_orders.py)"""
import os, sys, time
from types import SimpleNamespace as NS
from unittest.mock import MagicMock
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
# CANLI VERİTABANI YALITIMI: yerel .env uzak Postgres'e bağlı; bu test botun modüllerini içe aktarır (yükleme/kayıt).
# Testler canlı DB'ye ASLA yazmamalı (2026-10-15: bu dosyanın eski sürümü canlı trade_history'ye sahte satır yazdı).
os.environ["USE_POSTGRES"] = "false"
import tempfile
_tmp = tempfile.mkdtemp()   # sahte kapanışlar gerçek kaynak defterine / ML eğitim setine yazılmaz (deploy ile VPS'e gidebiliyordu)
os.environ.setdefault("SOURCE_LEDGER_PATH", os.path.join(_tmp, "live_trade_closes.jsonl"))
os.environ.setdefault("ML_TRAINING_DATA_FILE", os.path.join(_tmp, "ml_training_data.json"))

import services.market_feed.live_stream as LS
import services.broker.factory as F
from services.broker.binance_bridge import BinanceTRClient

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


# ── 1) Binance TR istemcisi: borsa reddi = hata
c = BinanceTRClient.__new__(BinanceTRClient)
c._sign_and_request = lambda *a, **k: {"code": 3201, "msg": "Incorrect Order Type"}
try:
    c.create_order("NEAR_TRY", "SELL", "MARKET", "26.5")
    raised = False
except RuntimeError as e:
    raised = "3201" in str(e)
ok("borsa reddi (3201) hata fırlatır (eskiden uydurma orderId ile 'başarılı')", raised)
c._sign_and_request = lambda *a, **k: {"code": 0, "data": {}}
try:
    c.create_order("NEAR_TRY", "SELL", "MARKET", "26.5"); raised = False
except RuntimeError:
    raised = True
ok("yanıtta orderId yoksa da hata", raised)
c._sign_and_request = lambda *a, **k: {"code": 0, "data": {"orderId": 123}}
ok("gerçek orderId ile başarı", c.create_order("NEAR_TRY", "SELL", "MARKET", "26.5")["orderId"] == 123)


# ── 2) kısmi kâr: muhasebe yalnız emir gerçekleşirse
def fake_self(pos):
    s = NS(positions={pos.id: pos}, market_prices={pos.symbol: {"price": 256.0}}, realized_pnl=0.0, total_commissions_paid=0.0,
           daily_stats={}, trade_history=[], save_state=lambda: None,
           calculate_alpaca_commission=lambda *a, **k: {"total_commission": 1.0}, _pnl_to_usd=lambda p, v: v)
    return s


def mkpos(is_paper):
    return LS.ActivePosition(id="P1", symbol="NEAR_TRY", market="CRYPTO", side="BUY", entry_price=240.8, current_price=256.0,
                             quantity=50.0, nominal_value=12040.0, target_profit_price=256.45, stop_loss_price=248.0,
                             break_even_trigger_price=245.0, highest_price_seen=256.0, opened_at="2026-10-15T14:53:36+00:00",
                             status="OPEN", is_paper=is_paper)


import services.engine.ha_manager as HA
LS.db_manager.insert_trade_history = lambda *a, **k: None     # emniyet: test hiçbir DB'ye işlem yazmaz
HA.ha_manager.is_leader = True
orig_gb = F.get_broker
try:
    # gerçek pozisyon, borsa reddediyor
    broker = MagicMock(); broker.client = object()
    broker.place_market_order.return_value = {"status": "error", "message": "Incorrect Order Type"}
    F.get_broker = lambda *a, **k: broker
    p = mkpos(False); s = fake_self(p)
    LS.LiveTradeManager._take_partial_profit(s, "P1", ratio=0.5)
    ok("gerçek + borsa reddi: miktar DEĞİŞMEZ", p.quantity == 50.0)
    ok("gerçek + borsa reddi: kâr defterine YAZILMAZ", s.realized_pnl == 0.0 and not p.partial_profit_taken)
    ok("başarısızlık zamanı işaretlenir, kilit açılır", getattr(p, "partial_fail_ts", 0) > 0 and not p._is_partial_locked)
    broker.place_market_order.reset_mock()
    LS.LiveTradeManager._take_partial_profit(s, "P1", ratio=0.5)
    ok("10 dk içinde tekrar denenmez (log/emir seli yok)", not broker.place_market_order.called)

    # gerçek pozisyon, borsa kabul ediyor
    broker.place_market_order.return_value = {"status": "success", "order_id": 9}
    p = mkpos(False); s = fake_self(p)
    LS.LiveTradeManager._take_partial_profit(s, "P1", ratio=0.5)
    ok("gerçek + emir başarılı: miktar yarıya iner, kâr yazılır", p.quantity == 25.0 and s.realized_pnl > 0 and p.partial_profit_taken)

    # kâğıt kripto: broker'a HİÇ gidilmez
    broker.place_market_order.reset_mock()
    p = mkpos(True); s = fake_self(p)
    LS.LiveTradeManager._take_partial_profit(s, "P1", ratio=0.5)
    ok("kâğıt kripto: gerçek borsaya emir YOK", not broker.place_market_order.called)
    ok("kâğıt kripto: kâğıt defterinde kısmi kâr işlenir", p.quantity == 25.0 and p.partial_profit_taken)
finally:
    F.get_broker = orig_gb

# ── 3) TP1 kuralı: hedefte %55 sat, %45 koşsun (kullanıcı kararı); hedef yalnız satış gerçekleşirse uzağa taşınır
import inspect
src = inspect.getsource(LS.LiveTradeManager)
ok("TP1 oranı %55 (kalan %45 koşar)", LS.TP1_FRAC == 0.55)
ok("TP'de pozisyon başına tp1_frac / varsayılan TP1_FRAC kullanılır",
   'ratio=float(getattr(pos, "tp1_frac", None) or TP1_FRAC)' in src)
ok("kalan %45 in hedefi yalnız kısmi satış gerçekleştiyse uzağa taşınır",
   "if pos.partial_profit_taken:\n                                pos.target_profit_price" in src)

print(f"\nTAMAM: {n} kontrol geçti")
