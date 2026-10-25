"""Akış kaydedici: çeyrek saat kovası, açılış penceresi, tasfiye yönü, bellek tavanı, ayrıştırma (python tests/test_flow_recorder.py)"""
import json
import os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

import services.engine.flow_recorder as fr

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


T0 = 1_792_000_800  # 900'ün katı (çeyrek başı)
ok("çeyrek başı hizalı", fr.quarter_start(T0 + 899.9) == T0 and fr.quarter_start(T0 + 900) == T0 + 900)
ok("açılış penceresi ilk 10 sn", fr.in_open_window(T0 + 9.99) and not fr.in_open_window(T0 + 10.0))

a = fr.QuarterAggregator()
ok("ilk olay satır döndürmez", a.add_trade(T0 + 1, "BTCUSDT", 1000.0, False) is None)
a.add_trade(T0 + 2, "BTCUSDT", 500.0, True)
a.add_trade(T0 + 30, "BTCUSDT", 99999.0, False)  # pencere dışı: sayılmaz
a.add_liquidation(T0 + 40, "XRPUSDT", "SELL", 2000.0)
a.add_liquidation(T0 + 41, "XRPUSDT", "BUY", 300.0)
row = a.add_trade(T0 + 900.5, "BTCUSDT", 10.0, False)
ok("kova değişince kapanan satır döner", row is not None and row["t"] == T0)
ok("dengesizlik (1000-500)/1500", abs(row["open"]["BTCUSDT"][0] - round(500 / 1500, 4)) < 1e-9 and row["open"]["BTCUSDT"][1] == 1500.0)
ok("pencere dışı işlem sayılmadı", row["open"]["BTCUSDT"][2] == 2)
ok("SELL=uzun tasfiye, BUY=kısa tasfiye", row["liq"]["XRPUSDT"] == [2000.0, 300.0, 2])
ok("yeni kova sıfırdan başladı", a.t == T0 + 900 and a.liq == {} and a.open["BTCUSDT"][2] == 1)

b = fr.QuarterAggregator()
old = fr.MAX_LIQ_SYMBOLS
fr.MAX_LIQ_SYMBOLS = 3
for i in range(10):
    b.add_liquidation(T0 + 1 + i, f"S{i}USDT", "SELL", 1.0)
fr.MAX_LIQ_SYMBOLS = old
ok("bellek tavanı: sembol sayısı sınırlı", len(b.liq) == 3)

liq_msg = {"stream": "!forceOrder@arr", "data": {"e": "forceOrder", "E": 1, "o": {"s": "ethusdt", "S": "SELL", "q": "2", "z": "2", "p": "100", "ap": "101", "T": 1792000801000}}}
p = fr.parse(liq_msg)
ok("tasfiye ayrıştırma (dolan miktar × ort. fiyat)", p == ("liq", 1792000801.0, "ETHUSDT", "SELL", 202.0), str(p))
tr_msg = {"stream": "btcusdt@aggTrade", "data": {"e": "aggTrade", "s": "BTCUSDT", "p": "100", "q": "0.5", "T": 1792000801000, "m": True}}
ok("işlem ayrıştırma", fr.parse(tr_msg) == ("trade", 1792000801.0, "BTCUSDT", 50.0, True))
ok("bilinmeyen mesaj yok sayılır", fr.parse({"data": {"e": "x"}}) is None and fr.parse({}) is None)

with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "flow.jsonl")
    rec = fr.FlowRecorder(path)
    rec.handle(liq_msg)
    rec.handle({"data": dict(tr_msg["data"], T=(T0 + 1800) * 1000)})
    rows = [json.loads(x) for x in open(path, encoding="utf-8")]
    ok("kaydedici kapanan çeyreği diske yazar", len(rows) == 1 and rows[0]["liq"]["ETHUSDT"][0] == 202.0 and rec.rows_written == 1)
    ok("durum raporu", rec.status()["rows_written"] == 1)

with tempfile.TemporaryDirectory() as d:
    rec = fr.FlowRecorder(os.path.join(d, "f.jsonl"))
    calls = []

    def fake_get(url, params):
        calls.append(dict(params))
        if params.get("symbol") != "BTCUSDT":
            return []
        if "fromId" not in params:   # 1. sayfa dolu (1000) -> sayfalama
            return [{"a": i, "p": "10", "q": "1", "T": (T0 + 1) * 1000, "m": i % 2 == 1} for i in range(1000)]
        return [{"a": 1000, "p": "10", "q": "3", "T": (T0 + 2) * 1000, "m": False},
                {"a": 1001, "p": "10", "q": "9", "T": (T0 + 11) * 1000, "m": False}]   # pencere dışı
    added = rec.fetch_open(T0, http_get=fake_get)
    btc_calls = [c for c in calls if c["symbol"] == "BTCUSDT"]
    ok("açılış çekimi sayfalar (fromId)", len(btc_calls) == 2 and btc_calls[1]["fromId"] == 1000)
    ok("her sembol için çağrı", len({c["symbol"] for c in calls}) == len(fr.OPEN_SYMBOLS))
    ok("pencere dışı REST işlemi atlandı", added == 1001)
    v = rec.agg.open["BTCUSDT"]
    ok("REST işlemleri dengesizliğe girdi", v[0] == 500 * 10 + 30 and v[1] == 500 * 10 and v[2] == 1001)

print(f"\n{n} test geçti")
