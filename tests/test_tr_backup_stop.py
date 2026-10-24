"""Binance TR yedek borsa stopu: kur/taşı/doldu/iptal; bot satarken ikinci satış yok (python tests/test_tr_backup_stop.py)"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"   # yerel .env canlı Postgres'e bağlı; test canlı DB'ye dokunmaz
import tempfile
_tmp = tempfile.mkdtemp()   # sahte kapanışlar gerçek kaynak defterine / ML eğitim setine yazılmaz (deploy ile VPS'e gidebiliyordu)
os.environ.setdefault("SOURCE_LEDGER_PATH", os.path.join(_tmp, "live_trade_closes.jsonl"))
os.environ.setdefault("ML_TRAINING_DATA_FILE", os.path.join(_tmp, "ml_training_data.json"))

from services.broker import tr_backup_stop as B
import services.market_feed.live_stream as LS
from core.config import settings

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


class FakeTR:
    """Binance TR istemcisi taklidi: emirler bellekte; stop tetiklenmesi elle (trigger)."""
    def __init__(self, price=6.88, free=1152.3906):
        self.price, self.free, self.locked = price, free, 0.0
        self.orders, self.next_id, self.calls = {}, 100, []

    def get_symbol_info(self, sym):
        return {"filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.01"},
                            {"filterType": "LOT_SIZE", "stepSize": "0.01", "minQty": "0.01"},
                            {"filterType": "NOTIONAL", "minNotional": "10"}]}

    def get_symbol_ticker(self, sym):
        return {"price": str(self.price)}

    def get_asset_balance(self, asset):
        return {"asset": asset, "free": str(self.free), "locked": str(self.locked)}

    def create_order(self, symbol, side, type, quantity=None, stopPrice=None, **k):
        self.calls.append(("create", symbol, side, type, quantity, stopPrice))
        q = float(quantity)
        assert q <= self.free + 1e-9, "serbest bakiyeden fazla stop konamaz"
        self.free -= q; self.locked += q
        oid = self.next_id; self.next_id += 1
        self.orders[oid] = {"status": 0, "qty": q, "stop": float(stopPrice), "executedQty": "0", "executedQuoteQty": "0"}
        return {"orderId": oid}

    def get_order(self, oid):
        return dict(self.orders[oid])

    def cancel_order(self, sym, oid):
        self.calls.append(("cancel", sym, oid))
        o = self.orders[oid]
        if o["status"] == 0:
            o["status"] = 3
            rest = o["qty"] - float(o["executedQty"])
            self.locked -= o["qty"]; self.free += rest
        return {"code": 0}

    def trigger(self, oid, px, part=None):
        o = self.orders[oid]
        q = o["qty"] if part is None else part
        o["executedQty"], o["executedQuoteQty"] = str(q), str(q * px)
        if part is None:
            o["status"] = 2; self.locked -= q


def mkpos(**kw):
    d = dict(id="binance_tr_1_OP_TRY", symbol="OP_TRY", market="CRYPTO", side="BUY", entry_price=6.815, current_price=6.88,
             quantity=1152.3906, nominal_value=180.0, target_profit_price=7.292, stop_loss_price=6.5765,
             break_even_trigger_price=7.0, opened_at="2026-10-16T09:06:19+00:00", is_binance_tr=True, currency="TRY",
             broker="BinanceTR", is_paper=False, source="BINANCE_TR_SYNC")
    d.update(kw)
    return LS.ActivePosition(**d)


print("SAF FONKSİYONLAR")
ok("adım aşağı yuvarlama 6.5567->6.55", B.floor_to(6.5567, 0.01) == 6.55)
ok("biçim 0.1 adım", B.fmt(1109.3, 0.1) == "1109.3" and B.fmt(12.0, 1) == "12")
w = B.desired_stop(6.5765, 1.0, 6.88, 0.01, 0.3)
ok("stop = SL x (1-%0.3) adıma aşağı: 6.55", w["ok"] and w["stop"] == 6.55, w)
ok("stop piyasanın üstündeyse konmaz", not B.desired_stop(7.0, 1.0, 6.88, 0.01, 0.3)["ok"])
ok("stop fiyatın %70 altındaysa konmaz", not B.desired_stop(4.0, 1.0, 6.88, 0.01, 0.3)["ok"])
ok("kâğıt pozisyon uygun değil", not B.eligible(mkpos(is_paper=True)))
ok("gölge pozisyon uygun değil", not B.eligible(mkpos(id="SHADOW_x")))
ok("Alpaca/NASDAQ uygun değil", not B.eligible(mkpos(market="NASDAQ", is_binance_tr=False)))
ok("PENDING_CLOSE uygun değil (satış sürüyor)", not B.eligible(mkpos(status="PENDING_CLOSE")))
ok("gerçek TR pozisyonu uygun", B.eligible(mkpos()))
ok("USDT ölçekli tr_live: ölçek canlı TRY/kayıt fiyatı",
   abs(B.try_scale(mkpos(currency="USD", tr_live=True, is_binance_tr=False, current_price=0.16), 6.88) - 43.0) < 1e-9)
ok("ölçek bilinmiyorsa None", B.try_scale(mkpos(currency="USD", current_price=0.0), 6.88) is None)
ok("plan: emir yoksa kur", B.plan(have_order=False, cur_stop=0, cur_qty=0, new_stop=6.55, new_qty=1, tick=0.01, step=0.01,
                                  last_change_ts=0, now=1000) == "place")
ok("plan: %0.2'den az oynama -> koru", B.plan(have_order=True, cur_stop=6.55, cur_qty=1, new_stop=6.56, new_qty=1, tick=0.01,
                                            step=0.01, last_change_ts=0, now=1000) == "keep")
ok("plan: büyük oynama -> yenile", B.plan(have_order=True, cur_stop=6.55, cur_qty=1, new_stop=6.80, new_qty=1, tick=0.01,
                                         step=0.01, last_change_ts=0, now=1000) == "replace")
ok("plan: soğuma süresinde -> koru", B.plan(have_order=True, cur_stop=6.55, cur_qty=1, new_stop=6.80, new_qty=1, tick=0.01,
                                           step=0.01, last_change_ts=990, now=1000) == "keep")
ok("plan: miktar 1 lot değişti -> yenile", B.plan(have_order=True, cur_stop=6.55, cur_qty=10, new_stop=6.55, new_qty=5, tick=0.01,
                                                 step=0.01, last_change_ts=0, now=1000) == "replace")

print("KUR / TAŞI / DOLDU")
c, p = FakeTR(), mkpos()
r = B.sync_one(c, p, 0.3, now=1000)
ok("ilk senkron emir kurar", r["action"] == "placed" and p.backup_stop_order_id == 100, r)
ok("STOP_LOSS SELL, 1152.39 adet, tetik 6.55", c.calls[-1] == ("create", "OP_TRY", "SELL", "STOP_LOSS", "1152.39", "6.55"), c.calls[-1])
ok("ikinci senkron dokunmaz", B.sync_one(c, p, 0.3, now=1100)["action"] == "kept")
p.stop_loss_price = 6.83            # bot başa-baş/iz sürücüyle SL'yi yükseltti
r = B.sync_one(c, p, 0.3, now=1200)
ok("SL yükselince emir taşınır", r["action"] == "replaced" and p.backup_stop_order_id == 101 and p.backup_stop_price == 6.80, r)
ok("eski emir iptal edildi", ("cancel", "OP_TRY", 100) in c.calls)
ok("kilitli miktar = yalnız yeni emir", abs(c.locked - 1152.39) < 1e-6, c.locked)
c.trigger(101, 6.79)
ok("borsada doldu -> filled", B.sync_one(c, p, 0.3, now=1300)["action"] == "filled")

print("BİLİNMEYEN İPTAL / KULLANICI KİLİDİ")
c, p = FakeTR(), mkpos()
B.sync_one(c, p, 0.3, now=1000)
c.cancel_order("OP_TRY", 100)       # kullanıcı borsa uygulamasından iptal etti
r = B.sync_one(c, p, 0.3, now=1010)
ok("dışarıdan iptal edilen emir yeniden kurulur", r["action"] == "placed" and p.backup_stop_order_id == 101, r)
c2, p2 = FakeTR(free=500.0), mkpos()   # kullanıcının başka emri bakiyenin bir kısmını kilitlemiş
r = B.sync_one(c2, p2, 0.3, now=1000)
ok("yalnız serbest bakiye kadar stop konur", r["action"] == "placed" and p2.backup_stop_qty == 500.0, r)

print("BOT SATIŞI (live_stream kancası)")
m = LS.live_trade_manager
m.save_state = lambda: None
LS.db_manager.insert_trade_history = lambda *a, **k: None
# YAN ETKİ YOK: test kapanışları kayıp sigortasına/risk moduna/ML'e YAZILMAZ (eskiden kök dizindeki consecutive_loss_state.json
# ve risk_mode_state.json kirleniyor, deploy ile VPS'e gidip canlı girişleri sahte '5 zarar' ile 2 saat durduruyordu)
from services.risk_engine.consecutive_loss_breaker import consecutive_loss_breaker as _clb
_clb.record_trade_result = lambda *a, **k: None
_clb._save_state = lambda *a, **k: None
type(settings)._persist_risk_mode = lambda self, *a, **k: None   # pydantic örneğine alan dışı atama yapılamaz: sınıfta sustur
m.positions.clear()


class FakeBroker:
    is_tr = True

    def __init__(self, client):
        self.client, self.sold = client, []

    def close_position(self, symbol, qty=None):
        bal = self.client.free
        if bal + 1e-9 < float(qty) * 0.999:
            return {"status": "error", "message": f"Bakiye açık emirde kilitli (serbest {bal})"}
        self.client.free -= float(qty); self.sold.append(float(qty))
        return {"status": "success", "executed_qty": float(qty)}

    def place_market_order(self, symbol, side, qty, limit_price=None):
        self.client.free -= float(qty); self.sold.append(float(qty))
        return {"status": "success", "executed_qty": float(qty)}


import services.broker.factory as F
orig_get = F.get_broker
settings.trading_mode = "PAPER"
settings.tr_backup_stop_enabled = True
settings.binance_is_tr = True


def run_close(trigger=None, part=None):
    c = FakeTR(); fb = FakeBroker(c)
    F.get_broker = lambda name="ALPACA", paper=None: fb
    p = mkpos(id=f"binance_tr_{len(m.positions)}_OP_TRY")
    m.positions[p.id] = p
    B.sync_one(c, p, 0.3, now=1000)
    if trigger:
        c.trigger(p.backup_stop_order_id, trigger, part)
    m.close_position(p.id, "CLOSED_SL")
    return c, fb, p


c, fb, p = run_close()
ok("bot SL çıkışı: önce yedek iptal, sonra satış", ("cancel", "OP_TRY", 100) in c.calls and fb.sold == [1152.3906], fb.sold)
ok("pozisyon kapandı", str(p.status).startswith("CLOSED"), p.status)
c, fb, p = run_close(trigger=6.54)
ok("borsada zaten dolduysa bot İKİNCİ KEZ SATMAZ", fb.sold == [], fb.sold)
_rec = next((t for t in m.trade_history if t.get("pos_id") == p.id), {})
ok("kapanış kaydı gerçek dolum fiyatıyla (6.54)", abs(float(_rec.get("exit_price", 0)) - 6.54) < 1e-9, _rec.get("exit_price"))
c, fb, p = run_close(trigger=6.54, part=100.0)
ok("kısmen dolmuşsa yalnız kalan satılır", fb.sold and abs(fb.sold[0] - 1052.3906) < 1e-6, fb.sold)

# senkron işi: borsada dolanı CLOSED_SL_BORSA ile kapatır
m.positions.clear()
c = FakeTR(); fb = FakeBroker(c)
F.get_broker = lambda name="ALPACA", paper=None: fb
p = mkpos(); m.positions[p.id] = p
import services.engine.ha_manager as H
H.ha_manager.is_leader = True
m.sync_backup_stops()
ok("dakikalık iş emri kurar", p.backup_stop_order_id == 100)
c.trigger(100, 6.53)
m.sync_backup_stops()
ok("dakikalık iş dolumu görür: CLOSED_SL_BORSA, satış yok", p.status == "CLOSED_SL_BORSA" and fb.sold == [], (p.status, fb.sold))
settings.tr_backup_stop_enabled = False
p2 = mkpos(id="binance_tr_9_OP_TRY"); m.positions[p2.id] = p2
m.sync_backup_stops()
ok("ayar kapalıyken emir konmaz", p2.backup_stop_order_id is None)

print("KİLİT GECİKMESİ (2026-10-16 OP_TRY hayalet kapanışları)")
settings.tr_backup_stop_enabled = True


class LagTR(FakeTR):
    """İptal 'CANCELED' döner ama bakiye `lag` sorgu boyunca kilitli görünür (Binance TR gecikmesi)."""
    def __init__(self, lag, **k):
        super().__init__(**k)
        self.lag = lag

    def cancel_order(self, sym, oid):
        self.calls.append(("cancel", sym, oid))
        o = self.orders[oid]
        if o["status"] == 0:
            o["status"] = 3
            self.pending_unlock = o["qty"]
        return {"code": 0}

    def get_asset_balance(self, asset):
        if getattr(self, "pending_unlock", 0) and self.lag <= 0:
            self.locked -= self.pending_unlock; self.free += self.pending_unlock; self.pending_unlock = 0
        elif getattr(self, "pending_unlock", 0):
            self.lag -= 1
        return {"asset": asset, "free": str(self.free), "locked": str(self.locked)}


B_sleep = []
_orig_wait = B.wait_unlocked
B.wait_unlocked = lambda c, s, q, **k: _orig_wait(c, s, q, sleep=lambda x: B_sleep.append(x))
m.positions.clear()
c = LagTR(lag=2); fb = FakeBroker(c)
F.get_broker = lambda name="ALPACA", paper=None: fb
p = mkpos(id="binance_tr_lag1_OP_TRY"); m.positions[p.id] = p
B.sync_one(c, p, 0.3, now=1000)
m.close_position(p.id, "MANUAL_CLOSE")
ok("kısa gecikme: bakiye açılınca satılır (bekleme ile)", fb.sold == [1152.3906] and p.status not in ("OPEN", "PENDING_CLOSE"), (fb.sold, p.status))
m.positions.clear()
c = LagTR(lag=99); fb = FakeBroker(c)
F.get_broker = lambda name="ALPACA", paper=None: fb
p = mkpos(id="binance_tr_lag2_OP_TRY"); m.positions[p.id] = p
B.sync_one(c, p, 0.3, now=1000)
m.close_position(p.id, "MANUAL_CLOSE")
ok("uzun gecikme: satış YOK ve 'kapandı' YAZILMAZ (PENDING_CLOSE, yeniden denenir)", fb.sold == [] and p.status == "PENDING_CLOSE", (fb.sold, p.status))
ok("hayalet kapanış kaydı oluşmadı", not any(t.get("pos_id") == p.id for t in m.trade_history[:50]))
B.wait_unlocked = _orig_wait

# köprü: serbest kısım toz + asıl miktar kilitli -> 'ignored' DEĞİL hata
import services.broker.binance_bridge as BB


class DustClient:
    def get_asset_balance(self, asset):
        return {"asset": asset, "free": "0.0006", "locked": "1152.39"}

    def get_symbol_info(self, sym):
        return {"filters": [{"filterType": "LOT_SIZE", "stepSize": "0.01", "minQty": "0.01"}]}


br = BB.BinanceBroker.__new__(BB.BinanceBroker)
br.client, br.is_tr, br.venue, br.is_paper = DustClient(), True, "TR", False
r = br.close_position("OP_TRY", qty=1152.3906)
ok("köprü: toz serbest + kilitli bakiye = hata (eskiden 'lot altında' ignored)", r["status"] == "error" and "kilitli" in r["message"], r)

F.get_broker = orig_get
m.positions.clear()
print(f"\n{n} kontrol geçti.")
