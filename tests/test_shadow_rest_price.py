"""Gölge arena: akışta olmayan kripto USDT çiftlerinin fiyatı Binance REST'ten tazelenir (python tests/test_shadow_rest_price.py)"""
import os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

import requests
from services.market_feed.live_stream import LiveTradeManager, ActivePosition

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


class _Resp:
    status_code = 200

    def json(self):
        return [{"symbol": "KORUBUSDT", "price": "11.61"}, {"symbol": "BTCUSDT", "price": "80000.0"}]


calls = []
_orig_get = requests.get


def _fake_get(url, **kw):
    calls.append(url)
    return _Resp()


requests.get = _fake_get
try:
    m = LiveTradeManager.__new__(LiveTradeManager)
    m.market_prices = {}
    m.shadow_positions = {}

    def mk(sym, market="CRYPTO", status="SHADOW_OPEN (x)"):
        return ActivePosition(id=f"SHADOW-{sym}-1", symbol=sym, market=market, side="BUY", entry_price=11.77, current_price=11.77,
                              quantity=8.0, nominal_value=100.0, target_profit_price=12.6, stop_loss_price=11.3,
                              break_even_trigger_price=12.0, opened_at="2026-10-16 06:30 UTC", status=status, is_paper=True)

    m.shadow_positions["a"] = mk("KORUBUSDT")
    n_up = m._refresh_shadow_prices_rest()
    ok("akışta olmayan sembolün fiyatı REST'ten gelir", n_up == 1 and m.market_prices["KORUBUSDT"]["price"] == 11.61, m.market_prices)
    ok("kaynak işaretlenir", m.market_prices["KORUBUSDT"]["source"] == "BINANCE_REST_SHADOW")

    # 30 sn kısıtı: hemen tekrar çağrı ağa çıkmaz
    m.market_prices["KORUBUSDT"]["last_updated_ts"] = 0.0
    c0 = len(calls)
    ok("30 sn içinde tekrar çağrı yok", m._refresh_shadow_prices_rest() == 0 and len(calls) == c0)

    # taze fiyat varsa çağrı yok
    m._shadow_rest_ts = 0.0
    m.market_prices["KORUBUSDT"]["last_updated_ts"] = time.time()
    ok("taze fiyat varsa ağ çağrısı yok", m._refresh_shadow_prices_rest() == 0 and len(calls) == c0)

    # kripto olmayan ve kapanmış pozisyonlar atlanır
    m._shadow_rest_ts = 0.0
    m.shadow_positions = {"s": mk("AAPL", market="NASDAQ"), "c": mk("BTCUSDT", status="SHADOW_CLOSED")}
    m.market_prices = {}
    ok("hisse ve kapalı pozisyon için çağrı yok", m._refresh_shadow_prices_rest() == 0 and len(calls) == c0)

    # ağ hatası sessizce atlanır
    def _boom(url, **kw):
        raise RuntimeError("ağ yok")
    requests.get = _boom
    m._shadow_rest_ts = 0.0
    m.shadow_positions = {"a": mk("KORUBUSDT")}
    m.market_prices = {}
    ok("ağ hatası istisna fırlatmaz", m._refresh_shadow_prices_rest() == 0)
finally:
    requests.get = _orig_get

print(f"\n{n} kontrol geçti")
