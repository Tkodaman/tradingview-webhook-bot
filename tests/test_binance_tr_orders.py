"""Binance TR emir yolu senaryoları — sahte istemci, GERÇEK EMİR YOK (python tests/test_binance_tr_orders.py)

Gerçek olay (2026-10-15): bot SELL/MARKET metni gönderdi -> 'Incorrect Order Type' (3201); köprü hatayı yutup 'başarılı' dedi;
stop her sıkılaştığında semboldeki TÜM açık emirler (kullanıcınınkiler dahil) iptal edildi; kapatma TÜM serbest bakiyeyi satmaya çalıştı.
"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)

from services.broker import binance_bridge as BB

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


class FakeTR(BB.BinanceTRClient):
    """Gerçek BinanceTRClient.create_order/get_order mantığı + sahte HTTP katmanı."""
    def __init__(self, free=79.76542796, fill_status=2, fill_ratio=1.0, reject=False):
        self.sent, self.cancelled, self.free = [], [], free
        self.fill_status, self.fill_ratio, self.reject = fill_status, fill_ratio, reject
        self._symbols_cache, self._symbols_cache_time = {}, 0

    def _sign_and_request(self, method, path, params=None):
        params = dict(params or {})
        if path == "/open/v1/orders" and method == "POST":
            self.sent.append(params)
            if self.reject:
                return {"code": 3201, "msg": "Incorrect Order Type"}
            return {"code": 0, "data": {"orderId": "777", "createTime": 1}}
        if path == "/open/v1/orders/detail":
            q = float(self.sent[-1].get("quantity", 0)) if self.sent else 0.0
            return {"code": 0, "data": {"orderId": "777", "status": self.fill_status, "executedQty": str(q * self.fill_ratio),
                                        "executedQuoteQty": "0"}}
        return {"code": 0, "data": {}}

    def get_symbol_info(self, symbol):
        return {"filters": [{"filterType": "LOT_SIZE", "stepSize": "0.01", "minQty": "0.01"}]}

    def get_asset_balance(self, asset):
        return {"asset": asset, "free": str(self.free), "locked": "0"}

    def get_open_orders(self, symbol):
        return [{"orderId": 1, "type": "LIMIT"}]           # kullanıcının borsadan verdiği emir

    def cancel_order(self, symbol, orderId):
        self.cancelled.append(orderId)
        return {"code": 0}


def broker(client):
    b = BB.BinanceBroker.__new__(BB.BinanceBroker)
    b.client, b.public_client, b.is_tr, b.is_paper = client, client, True, False
    return b


# ── 1) emir formatı (belge: side 0/1, type 1..7 SAYISAL)
c = FakeTR()
c.create_order("NEAR_TRY", "SELL", "MARKET", quantity="42.54")
p = c.sent[-1]
ok("MARKET SELL: side=1, type=2, quantity (metin değil)", p["side"] == 1 and p["type"] == 2 and p["quantity"] == "42.54", str(p))
c.create_order("NEAR_TRY", "SELL", "LIMIT", quantity="1", price="260")
ok("LIMIT: type=1, fiyat + timeInForce=1 (GTC)", c.sent[-1]["type"] == 1 and c.sent[-1]["price"] == "260" and c.sent[-1]["timeInForce"] == 1)
try:
    c.create_order("NEAR_TRY", "BUY", "MARKET", quantity="1"); bad = False
except ValueError:
    bad = True
ok("MARKET BUY adetle reddedilir (belge quoteOrderQty ister; yanlışlıkla alım yok)", bad)
c.create_order("NEAR_TRY", "BUY", "MARKET", quoteOrderQty="500")
ok("MARKET BUY quoteOrderQty ile", c.sent[-1]["side"] == 0 and c.sent[-1]["quoteOrderQty"] == "500" and "quantity" not in c.sent[-1])
ok("sembol biçimi NEAR_TRY", c.sent[-1]["symbol"] == "NEAR_TRY" and BB.BinanceTRClient._tr_symbol("NEARTRY") == "NEAR_TRY")

# ── 2) dolum teyidi
b = broker(FakeTR(fill_status=2))
r = b.place_market_order("NEAR_TRY", "SELL", 10.0)
ok("FILLED teyidi -> başarı + gerçek dolum miktarı", r["status"] == "success" and r["executed_qty"] == 10.0, str(r))
b = broker(FakeTR(fill_status=5))
ok("REJECTED -> hata (başarı sayılmaz)", b.place_market_order("NEAR_TRY", "SELL", 10.0)["status"] == "error")
b = broker(FakeTR(reject=True))
ok("borsa reddi (3201) -> hata", b.place_market_order("NEAR_TRY", "SELL", 10.0)["status"] == "error")
b = broker(FakeTR(fill_status=1, fill_ratio=0.5))
r = b.place_market_order("NEAR_TRY", "SELL", 10.0)
ok("PARTIALLY_FILLED -> gerçek dolum (5) döner", r["status"] == "success" and r["executed_qty"] == 5.0, str(r))

# ── 3) kapatma: yalnız pozisyon miktarı, kullanıcının emirlerine dokunmadan
c = FakeTR(free=79.76542796); b = broker(c)
r = b.close_position("NEAR_TRY", qty=53.1769)
ok("pozisyon 53.18 / bakiye 79.77 -> yalnız 53.17 satılır (kullanıcının fazlası korunur)",
   r["status"] == "success" and c.sent[-1]["quantity"] == "53.17", str((r, c.sent[-1])))
ok("kapatma kullanıcının açık emirlerini İPTAL ETMEZ", c.cancelled == [])
c = FakeTR(free=79.76542796); b = broker(c)
ok("Binance TR'de miktarsız kapatma reddedilir (tüm bakiye satılmaz)", b.close_position("NEAR_TRY")["status"] == "error" and c.sent == [])
c = FakeTR(free=30.0); b = broker(c)
r = b.close_position("NEAR_TRY", qty=53.1769)
ok("serbest bakiye pozisyondan az -> 'partial' + satılan miktar", r["status"] == "partial" and r["executed_qty"] == 30.0, str(r))
c = FakeTR(free=0.0); b = broker(c)
ok("bakiye yok (kullanıcı borsadan satmış) -> 'ignored', emir yok", b.close_position("NEAR_TRY", qty=53.0)["status"] == "ignored" and c.sent == [])
c = FakeTR(free=79.0, reject=True); b = broker(c)
ok("borsa reddi -> kapatma 'error' (yerel defter 'kapandı' yazmaz)", b.close_position("NEAR_TRY", qty=10.0)["status"] == "error")

# ── 4) bracket güncellemesi: Binance TR'de hiçbir emir iptal edilmez
c = FakeTR(); b = broker(c)
r = b.update_bracket_orders("NEAR_TRY", take_profit_price=260.0, stop_loss_price=253.0)
ok("SL sıkılaşması kullanıcının emirlerini İPTAL ETMEZ, OCO denenmez", r["status"] == "skipped" and c.cancelled == [] and c.sent == [], str(r))

print(f"\nTAMAM: {n} kontrol geçti")
