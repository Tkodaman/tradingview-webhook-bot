"""Binance TR maker giriş: LIMIT_MAKER en iyi alıştan, dolmayan kısım iptal + kalan piyasa, teyitsizse ikinci alış YOK
(python tests/test_tr_maker_entry.py)"""
import os
import sys
import tempfile
from unittest.mock import MagicMock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

from core.config import settings
from services.broker import binance_bridge as BB
from services.broker.binance_bridge import BinanceBroker, BinanceTRClient

INFO = {"filters": [
    {"filterType": "PRICE_FILTER", "tickSize": "0.01000000"},
    {"filterType": "LOT_SIZE", "minQty": "0.1", "stepSize": "0.1"},
    {"filterType": "NOTIONAL", "minNotional": "100.0"},
]}
n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


def mk(orders, book=(10.003, 10.05)):
    """orders: liste = maker (101) emrinin durum yanıtları sırasıyla; sözlük = {emir no: yanıt listesi}. Son yanıt tekrarlanır."""
    b = BinanceBroker.__new__(BinanceBroker)
    b.is_tr, b.is_paper = True, False
    c = MagicMock(spec=BinanceTRClient)
    c.get_symbol_info.return_value = INFO
    c.get_symbol_ticker.return_value = {"price": "10.02"}
    c.get_book.return_value = book
    ids = iter([101, 202, 303])
    c.create_order.side_effect = lambda **kw: {"orderId": next(ids)}
    seqs = {k: list(v) for k, v in (orders.items() if isinstance(orders, dict) else [(101, orders)])}
    c.get_order.side_effect = lambda oid: (seqs[oid].pop(0) if len(seqs[oid]) > 1 else seqs[oid][0]) if oid in seqs else {"status": 2,
                                          "executedQty": "99.0", "executedQuoteQty": "1000"}
    b.client = c
    return b, c


settings.tr_maker_wait_s = 0.6
_tmp = tempfile.mkdtemp()
_orig_log = BB.append_fill_log
logged = []
BB.append_fill_log = lambda sym, side, fill, path=None: logged.append(fill.get("liquidity"))

# 1) tam maker dolumu: tek emir, LIMIT_MAKER, fiyat en iyi alış (tick'e aşağı yuvarlı), piyasa emri yok
settings.tr_maker_entry = True
b, c = mk([{"status": 2, "executedQty": "100.0", "executedQuoteQty": "1000.0"}])
r = b.place_bracket_order("NEARUSDT", "BUY", 100.0, 11, 9, limit_price=10)
kw = c.create_order.call_args_list[0].kwargs
ok("maker başarılı", r["status"] == "success" and r["maker_qty"] == 100.0, r)
ok("LIMIT_MAKER + en iyi alış fiyatı (10.003 -> 10.00)", kw["type"] == "LIMIT_MAKER" and kw["price"] == "10.00", kw)
ok("tek emir (piyasa yok)", c.create_order.call_count == 1)
ok("dolum günlüğü maker etiketli", logged[-1] == "maker", logged)

# 2) kısmi maker + iptal + kalan piyasa: toplam miktar iki dolumun toplamı
logged.clear()
b, c = mk({101: [{"status": 1, "executedQty": "40.0", "executedQuoteQty": "400.0"}, {"status": 1, "executedQty": "40.0", "executedQuoteQty": "400.0"},
                 {"status": 3, "executedQty": "40.0", "executedQuoteQty": "400.0"}],
           202: [{"status": 2, "executedQty": "59.8", "executedQuoteQty": "600.0"}]})
r = b.place_bracket_order("NEARUSDT", "BUY", 100.0, 11, 9, limit_price=10)
types = [x.kwargs["type"] for x in c.create_order.call_args_list]
ok("iptal çağrıldı", c.cancel_order.called)
ok("kalan için piyasa emri", types == ["LIMIT_MAKER", "MARKET"], types)
mkw = c.create_order.call_args_list[1].kwargs
ok("kalan tutar quoteOrderQty", float(mkw["quoteOrderQty"]) > 0 and float(mkw["quoteOrderQty"]) < 1002.0, mkw)
ok("toplam miktar = maker + piyasa", abs(r["executed_qty"] - 99.8) < 1e-9, r)
ok("günlük: maker sonra taker", logged == ["maker", "taker"], logged)

# 3) post-only reddi (fiyat karşıya geçerdi) -> borsaya tek piyasa emri, eski yol
b, c = mk([{"status": 2, "executedQty": "99.0", "executedQuoteQty": "1000"}])
first = {"n": 0}


def reject_then_ok(**kw):
    first["n"] += 1
    if kw["type"] == "LIMIT_MAKER":
        raise RuntimeError("Binance TR emri reddedildi: code=-2010")
    return {"orderId": 9}


c.create_order.side_effect = reject_then_ok
r = b.place_bracket_order("NEARUSDT", "BUY", 100.0, 11, 9, limit_price=10)
ok("ret sonrası piyasa ile alındı", r["status"] == "success" and c.create_order.call_args.kwargs["type"] == "MARKET", r)

# 4) emir gitti ama durum teyit edilemiyor -> ikinci (piyasa) alış YOK, hata
b, c = mk([{"error": "timeout"}])
c.get_order.side_effect = RuntimeError("ağ")
r = b.place_bracket_order("NEARUSDT", "BUY", 100.0, 11, 9, limit_price=10)
ok("teyitsiz maker = hata", r["status"] == "error", r)
ok("ikinci alış yapılmadı", c.create_order.call_count == 1)

# 5) ayar kapalı -> eski piyasa yolu; tahta bozuk -> eski piyasa yolu
settings.tr_maker_entry = False
b, c = mk([{"status": 2, "executedQty": "99.0", "executedQuoteQty": "1000"}])
r = b.place_bracket_order("NEARUSDT", "BUY", 100.0, 11, 9, limit_price=10)
ok("kapalıyken MARKET", c.create_order.call_args.kwargs["type"] == "MARKET" and not c.get_book.called)
settings.tr_maker_entry = True
b, c = mk([{"status": 2, "executedQty": "99.0", "executedQuoteQty": "1000"}], book=(10.1, 10.0))
r = b.place_bracket_order("NEARUSDT", "BUY", 100.0, 11, 9, limit_price=10)
ok("çapraz tahta (alış>=satış) -> MARKET", c.create_order.call_args.kwargs["type"] == "MARKET", r)

# 6) satış (çıkış) maker'a HİÇ girmez
b, c = mk([{"status": 2, "executedQty": "5", "executedQuoteQty": "50"}])
c.get_asset_balance = MagicMock(return_value={"free": "1000"})
r = b.place_market_order("NEARUSDT", "SELL", 5.0)
ok("satış piyasa emri", c.create_order.call_args.kwargs["type"] == "MARKET" and not c.get_book.called, r)

# 7) istemci: LIMIT_MAKER = tip 7, fiyat var, timeInForce YOK; LIMIT'te timeInForce var
cl = BinanceTRClient.__new__(BinanceTRClient)
sent = []
cl._sign_and_request = lambda m, path, params=None: (sent.append(params) or {"code": 0, "data": {"orderId": 5}})
cl.create_order(symbol="NEAR_TRY", side="BUY", type="LIMIT_MAKER", quantity="1.0", price="10.00")
ok("LIMIT_MAKER parametreleri", sent[-1]["type"] == 7 and sent[-1]["price"] == "10.00" and "timeInForce" not in sent[-1], sent[-1])
cl.create_order(symbol="NEAR_TRY", side="BUY", type="LIMIT", quantity="1.0", price="10.00")
ok("LIMIT'te timeInForce", sent[-1]["timeInForce"] == 1, sent[-1])

BB.append_fill_log = _orig_log
print(f"\nTAMAM: {n} kontrol geçti")
