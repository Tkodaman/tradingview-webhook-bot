"""Binance TR giriş yolu: MARKET BUY quoteOrderQty ile gider, dolum teyit edilir, OCO atlanır (python tests/test_binance_tr_entry.py)"""
import os, sys
from unittest.mock import MagicMock
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"   # yerel .env canlı Postgres'e bağlı; test canlı DB'ye dokunmaz

from services.broker.binance_bridge import BinanceBroker, BinanceTRClient
import services.broker.binance_bridge as _BB
_BB.append_fill_log = lambda *a, **k: None   # sahte dolumlar gerçek ölçüm dosyasına (data/tr_fill_log.jsonl) yazılmasın

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


INFO = {"filters": [
    {"filterType": "PRICE_FILTER", "tickSize": "0.10000000"},
    {"filterType": "LOT_SIZE", "minQty": "0.001", "stepSize": "0.001"},
    {"filterType": "NOTIONAL", "minNotional": "100.0"},
]}


def mkbroker(ticker="262.0", order_status=2, executed="0.399"):
    b = BinanceBroker.__new__(BinanceBroker)
    b.is_tr = True; b.is_paper = False
    c = MagicMock(spec=BinanceTRClient)
    c.get_symbol_info.return_value = INFO
    c.get_symbol_ticker.return_value = {"price": ticker}
    c.create_order.return_value = {"orderId": 77}
    c.get_order.return_value = {"status": order_status, "executedQty": executed, "executedQuoteQty": "104.5"}
    b.client = c
    return b, c


# 1) bracket girişi: BUY -> quoteOrderQty (adet DEĞİL), OCO çağrılmaz, gerçek dolum miktarı döner
b, c = mkbroker()
r = b.place_bracket_order("NEARUSDT", "BUY", 0.4, 5.6, 5.1, limit_price=5.3)
ok("bracket BUY başarılı", r["status"] == "success", r)
kw = c.create_order.call_args.kwargs
ok("MARKET BUY quoteOrderQty gönderir", kw.get("quoteOrderQty") == "104.80" and "quantity" not in kw, kw)
ok("sembol TRY çifti", kw["symbol"] == "NEAR_TRY", kw)
ok("OCO çağrılmaz (TR'de yok)", not hasattr(c, "create_oco_order") or not c.create_oco_order.called)
ok("dönen miktar GERÇEK dolum", abs(r["executed_qty"] - 0.399) < 1e-9, r)
ok("korumalı değil bayrağı", r.get("protected") is False)

# 2) dolmayan emir başarı sayılmaz
b, c = mkbroker(order_status=5, executed="0")
r = b.place_bracket_order("NEARUSDT", "BUY", 0.4, 5.6, 5.1, limit_price=5.3)
ok("reddedilen emir = error", r["status"] == "error", r)

# 3) asgari tutarın altı: borsaya GİTMEZ
b, c = mkbroker()
r = b.place_bracket_order("NEARUSDT", "BUY", 0.1, 5.6, 5.1, limit_price=5.3)
ok("asgari tutar altı error", r["status"] == "error" and not c.create_order.called, r)

# 4) TRY fiyatı alınamazsa (0.0) alış yapılmaz
b, c = mkbroker(ticker="0.0")
r = b.place_bracket_order("NEARUSDT", "BUY", 0.4, 5.6, 5.1, limit_price=5.3)
ok("fiyat yoksa alış yapılmaz", r["status"] == "error" and not c.create_order.called, r)

# 5) place_market_order BUY de quoteOrderQty kullanır
b, c = mkbroker()
r = b.place_market_order("NEAR_TRY", "BUY", 0.4)
ok("market BUY başarılı", r["status"] == "success", r)
ok("market BUY quoteOrderQty", "quoteOrderQty" in c.create_order.call_args.kwargs)

# 6) SELL hâlâ quantity ile (adım 0.001'e aşağı yuvarlanır) ve teyit edilir
b, c = mkbroker(executed="39.882")
r = b.place_market_order("NEAR_TRY", "SELL", 39.88242796)
kw = c.create_order.call_args.kwargs
ok("SELL quantity 39.882", kw.get("quantity") == "39.882" and "quoteOrderQty" not in kw, kw)
ok("SELL gerçek dolum", r["status"] == "success" and abs(r["executed_qty"] - 39.882) < 1e-9, r)

# 7) USDT/TRY kuru alınamazsa sabit 35.0 ile fiyat UYDURULMAZ
b, c = mkbroker()
b.public_client = c
c.get_symbol_ticker.side_effect = lambda symbol: {"price": "0.0"} if symbol == "USDT_TRY" else {"price": "262.0"}
import services.broker.binance_bridge as BB
orig_get = BB.requests.get
BB.requests.get = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("ağ yok"))
try:
    res = b.get_realtime_prices(["NEARUSDT"])
finally:
    BB.requests.get = orig_get
ok("kur yoksa USDT fiyatı hesaplanmaz", "NEARUSDT" not in res, res)

# 8) bakiye açık emirde KİLİTLİYSE kapatma 'ignored' (=zaten kapanmış) DEĞİL, bekletilen hata olur
b, c = mkbroker()
c.get_asset_balance.return_value = {"asset": "NEAR", "free": "0", "locked": "39.88242796"}
r = b.close_position("NEAR_TRY", qty=39.88242796)
ok("kilitli bakiye: error (PENDING_CLOSE'a düşer)", r["status"] == "error" and not c.create_order.called, r)
c.get_asset_balance.return_value = {"asset": "NEAR", "free": "0", "locked": "0"}
r = b.close_position("NEAR_TRY", qty=39.88242796)
ok("bakiye gerçekten yok: ignored (hayalet temizliği korunur)", r["status"] == "ignored", r)
c.get_asset_balance.return_value = {"asset": "NEAR", "free": "39.88242796", "locked": "0"}
c.get_order.return_value = {"status": 2, "executedQty": "39.882", "executedQuoteQty": "10400"}
r = b.close_position("NEAR_TRY", qty=39.88242796)
ok("serbest bakiye: satış başarılı", r["status"] == "success" and abs(r["executed_qty"] - 39.882) < 1e-9, r)

print(f"\n{n} kontrol geçti.")
