"""Veri dürüstlüğü: TradingView istemcisi eksik alanı UYDURMAZ (None), XR penceresi dürüst, çifte sayım yok.
python tests/test_data_honesty.py"""
import os, sys, time, json, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
n = 0
def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1; print("  ✓", name)

from services.data_ingestion import tradingview_live_client as T
cli = T.TradingViewLiveClient()

def row(sym, **over):
    v = [None] * 49
    v[0] = sym; v[1] = 100.0; v[2] = 0.4; v[3] = 101; v[4] = 99; v[5] = 5_000_000.0
    v[6] = 47.0; v[7] = 0.1; v[9] = 99; v[10] = 98; v[11] = 90; v[12] = 1.2; v[13] = 99.5; v[14] = 40; v[15] = 22
    v[17] = 6_000_000.0; v[18] = 0.07; v[19] = 99.8
    v[24] = 101; v[25] = 99; v[26] = 1e6; v[27] = 49.0; v[33] = 1.3
    for k, x in over.items():
        v[int(k[1:])] = x
    return {"s": f"BINANCE:{sym}", "d": v}

class Resp:
    status_code = 200
    def __init__(self, rows): self._r = rows
    def json(self): return {"data": self._r}

rows = [row("GOODUSDT"),
        row("NORSIUSDT", i6=None, i27=None),         # RSI hiç yok
        row("NOCMFUSDT", i18=None),                  # CMF yok
        row("NOAVGUSDT", i17=None),                  # ortalama hacim yok -> hacim oranı ölçülemez
        row("NOATRUSDT", i12=None),                  # ATR yok
        row("ONLY15USDT", i27=None)]                 # yalnız 15m RSI var
class FakeHTTP:
    def post(self, url, json=None, headers=None):
        return Resp(rows if "crypto" in url else [])
cli.http_client = FakeHTTP()
cli.last_fetch_time = 0
T.asset_universe_manager.get_active_tickers = lambda: {"CRYPTO": [], "BIST": [], "NASDAQ": []}
import services.data_ingestion.xray_feed as XF
XF.get_xray = lambda s, *a, **k: None
data = cli.fetch_live_market_data()

g = data["GOODUSDT"]
ok("tam veri: değerler gerçek", g["rsi"] == round(47 * .4 + 49 * .6, 2) and g["cmf"] == 0.07 and g["volume_ratio"] is not None and g["atr_pct"] == 1.2, str(g))
ok("RSI yoksa 50 uydurulmaz", data["NORSIUSDT"]["rsi"] is None and "rsi" in data["NORSIUSDT"]["missing_fields"])
ok("CMF yoksa 0 uydurulmaz", data["NOCMFUSDT"]["cmf"] is None and "cmf" in data["NOCMFUSDT"]["missing_fields"])
ok("ortalama hacim yoksa hacim oranı None (hacmin kendisiyle bölünmez)", data["NOAVGUSDT"]["volume_ratio"] is None)
ok("ATR yoksa atr_pct 1.5/0 uydurulmaz", data["NOATRUSDT"]["atr_pct"] is None)
ok("yalnız 15m RSI varsa onunla hesaplanır (50 ile karıştırılmaz)", data["ONLY15USDT"]["rsi"] == 47.0)
ok("sahte bid/ask vekili kaldırıldı", all(d["bid_ask_ratio"] is None for d in data.values()))
ok("XR yoksa None (1.0 yok)", all(d["xray_ratio"] is None for d in data.values()))

# 'muazzam fırsat' koşulu tam sağlanınca tanımsız değişken yüzünden tüm kripto çekimi ÇÖKMEMELİ
XF.get_xray = lambda s, *a, **k: {"ratio": 1.4, "buy": 9e6, "sell": 6e6, "age_s": 1.0, "window_min": 40, "source": "BINANCE_TAKER", "capped": False, "imbalance": 0.2}
import services.engine.telegram_notifier as TN
TN.send_telegram_alert_throttled = lambda *a, **k: True
rows[:] = [row("BIGUSDT", i5=900_000_000.0, i17=1_000_000.0, i2=3.0), row("AFTERUSDT")]
cli.last_fetch_time = 0
data = cli.fetch_live_market_data()
ok("muazzam fırsat tetiklense bile kripto çekimi sürer (NameError yok)", "AFTERUSDT" in data and "BIGUSDT" in data, str(list(data)))
ok("XR imbalance kutuya taşınır", data["BIGUSDT"].get("xray_imbalance") == 0.2)

# XR daemon penceresi: bitişik olmayan eski mumlar toplanmaz, pencere dürüst
from services.data_ingestion import wss_xray_daemon as D
tmp = tempfile.mkdtemp(); D.CACHE_FILE = os.path.join(tmp, "c.json")
now = time.time(); now_ms = now * 1000
cur = int(now_ms // 900_000 * 900_000)
D.xray_data.clear()
d = D.xray_data["AAAUSDT"]
d.update(taker_buy=60.0, total=100.0, last_update=now, current_kline_t=cur,
         kline_history=[{"taker_buy": 999.0, "total": 1000.0, "t": cur - 5 * 900_000},     # kopuk, eski -> dışlanmalı
                        {"taker_buy": 30.0, "total": 100.0, "t": cur - 900_000}])
D._dump_to_cache()
out = json.load(open(D.CACHE_FILE))["AAAUSDT"]
ok("kopuk eski mum havuza girmez", abs(out["taker_buy"] - 90.0) < 1e-6 and abs(out["taker_sell"] - 110.0) < 1e-6, str(out))
ok("window_min gerçek (15 + geçen süre), sabit 45 değil", 15 <= out["window_min"] <= 30, str(out["window_min"]))
ok("simetrik dengesizlik alanı", abs(out["xray_imbalance"] - (90 - 110) / 200) < 1e-3)
D.xray_data["BBBUSDT"].update(taker_buy=5.0, total=10.0, last_update=now, current_kline_t=int(now_ms) - 60_000, kline_history=[])
D._dump_to_cache()
ok("çok kısa veri (<5 dk) için oran üretilmez", "BBBUSDT" not in json.load(open(D.CACHE_FILE)))
D.xray_data["CCCUSDT"].update(taker_buy=5.0, total=10.0, last_update=now, current_kline_t=int(now_ms) - 40 * 60_000, kline_history=[])
D._dump_to_cache()
ok("bayat canlı mum için oran üretilmez", "CCCUSDT" not in json.load(open(D.CACHE_FILE)))

# auto_runner: çifte sayım kaldırıldı
src = open("services/engine/auto_runner.py", encoding="utf-8").read()
ok("+15 sabit 'süpürme' bonusu kaldırıldı", "score += 15.0\n                        logger.info(f\"🚀 [TAKER KURUMSAL" not in src.replace("\r\n", "\n"))
ok("vektör sınırı simetrik ±15", "max(-15.0, min(15.0, vector_impact))" in src)
ok("eksik çekirdek veri ile skorlama yok", "_missing_core" in src)
print(f"\nTAMAM: {n} kontrol geçti")
