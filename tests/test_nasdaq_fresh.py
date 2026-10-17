"""NASDAQ taze gösterge (Alpaca IEX mumları) testleri (düz assert): python tests/test_nasdaq_fresh.py"""
import math
import os
import random
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"

from services.data_ingestion import nasdaq_fresh as NF

UTC = timezone.utc


def ts(y, mo, d, h, mi):
    return int(datetime(y, mo, d, h, mi, tzinfo=UTC).timestamp())


def regular_15m_history(last_day=(2026, 10, 16), days=16, seed=7):
    """Hafta içi günlerde 13:30-20:00 UTC (= 09:30-16:00 EDT) 15 dk mumları; rastgele yürüyüş."""
    rnd = random.Random(seed)
    end = datetime(*last_day, tzinfo=UTC)
    out, day, px = [], end, 100.0
    seen = 0
    while seen < days:
        if day.weekday() < 5:
            for k in range(26):
                t = int((day.replace(hour=13, minute=30) + timedelta(minutes=15 * k)).timestamp())
                o = px
                px = max(1.0, px * (1 + rnd.gauss(0, 0.002)))
                out.append({"t": t, "o": o, "h": max(o, px) * 1.001, "l": min(o, px) * 0.999, "c": px, "v": 1000})
            seen += 1
        day -= timedelta(days=1)
    out.sort(key=lambda b: b["t"])
    return out


def test_indicator_math():
    up = [float(i) for i in range(1, 60)]
    assert NF.rsi_wilder(up) == 100.0, "yalnız yükselen seri"
    assert NF.rsi_wilder([5.0] * 40) == 50.0, "düz seri: gücü yok"
    assert NF.rsi_wilder(up[:10]) is None, "yetersiz mum"
    flat = NF.macd_lines([10.0] * 60)
    assert flat is not None and abs(flat[0]) < 1e-9 and abs(flat[1]) < 1e-9
    assert NF.macd_lines(up[:20]) is None
    e = NF.ema([1, 2, 3, 4], 3)
    assert abs(e[-1] - 3.125) < 1e-9, e          # k=0.5: 1, 1.5, 2.25, 3.125


def test_resample_aligns_to_session_open():
    t0 = ts(2026, 10, 16, 13, 30)                 # 09:30 EDT
    bars = [{"t": t0 + 900 * k, "o": 1 + k, "h": 2 + k, "l": k, "c": 1.5 + k, "v": 10} for k in range(8)]
    h = NF.resample(bars, 60, offset_s=1800)
    assert [b["t"] for b in h] == [t0, t0 + 3600] and h[0]["o"] == 1 and h[0]["c"] == 4.5 and h[0]["h"] == 5 and h[0]["l"] == 0 and h[0]["v"] == 40
    # 15 dk mumlar 1 dk mumlardan: 13:44 ve 13:46 farklı mumlara düşer
    one = [{"t": t0 + 60 * m, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1} for m in (14, 15)]
    assert [b["t"] for b in NF.resample(one, 15)] == [t0, t0 + 900]


def test_layer_needs_warmup_and_fresh_last_bar():
    hist = regular_15m_history()
    now = hist[-1]["t"] + 900 + 60
    lay = NF.layer(hist, 15, now)
    assert lay and 0 < lay["rsi"] < 100 and set(lay) == {"rsi", "macd", "signal", "ema20", "ema50"}, "ATR bilerek yok"
    assert NF.layer(hist[:70], 15, now) is None, "ısınma için en az 80 mum"
    assert NF.layer(hist, 15, now + 3600) is None, "son mum 1 saat bayatsa ezilmez"


def test_overlay_replaces_only_configured_indices_and_keeps_atr():
    vals = [float(i) for i in range(60)]
    l15 = {"rsi": 44.0, "macd": 1.1, "signal": 1.0, "ema20": 9.9, "ema50": 9.8}
    l60 = {"rsi": 46.0, "macd": 2.1, "signal": 2.0, "ema20": 8.9, "ema50": 8.8}
    vals[6] = 45.0
    vals[27] = 47.0
    out, done = NF.apply_overlay(vals, l15, l60)
    assert out is not vals and vals[6] == 45.0, "girdi değişmez (kopya)"
    assert (out[6], out[7], out[8], out[9], out[10]) == (44.0, 1.1, 1.0, 9.9, 9.8)
    assert (out[27], out[28], out[29], out[30], out[31]) == (46.0, 2.1, 2.0, 8.9, 8.8)
    assert out[12] == 12.0 and out[33] == 33.0, "ATR sütunları TradingView'de kalır"
    assert out[11] == 11.0 and out[14] == 14.0 and out[17] == 17.0, "EMA200, Stoch, hacim dokunulmaz"
    assert len(done) == 10
    # veri hatası kalkanı: TV RSI 70, taze RSI 20 -> 15 dk katmanı ezilmez, 60 dk ezilir
    bad = dict(l15, rsi=20.0)
    vals2 = list(vals)
    vals2[6] = 70.0
    out2, done2 = NF.apply_overlay(vals2, bad, l60)
    assert out2[6] == 70.0 and all(d.endswith("|60") for d in done2)
    # katman yoksa hiçbir şey değişmez
    out3, done3 = NF.apply_overlay(vals, None, None)
    assert out3 == vals and done3 == []


def test_build_layers_includes_forming_bar_from_1m_bars():
    hist = regular_15m_history()
    last = hist[-1]["t"]                                   # 15:45 EDT mumu (Cuma kapanışı)
    now = ts(2026, 10, 19, 17, 7)                          # Pazartesi 13:07 EDT -> 17:00 mumu oluşuyor
    # tarihçe Cuma'ya kadar; pazartesi 13:30'a kadar tamamlanmış mumlar eksik -> katman bayat, ezilmez
    assert NF.build_layers(hist, [], now)["l15"] is None
    # tarihçe pazartesi 16:45'e kadar + 1 dk mumlar 17:00-17:06
    extra = [{"t": ts(2026, 10, 19, 13, 30) + 900 * k, "o": 100, "h": 100.2, "l": 99.8, "c": 100 + 0.01 * k, "v": 10} for k in range(14)]
    full = hist + extra
    one_min = [{"t": ts(2026, 10, 19, 17, m), "o": 100.1, "h": 100.2, "l": 100.0, "c": 100.1 + 0.001 * m, "v": 5} for m in range(7)]
    lay = NF.build_layers(full, one_min, now)
    assert lay["l15"] is not None and lay["l60"] is not None, "oluşmakta olan 17:00 mumu son mum olarak katmanı canlı tutar"
    # aynı veriyi 1 dk mum olmadan ver: son tamamlanmış mum 16:45'te (13 dk önce) başlar -> yine canlı (20 dk sınırı), ama farklı değer
    lay2 = NF.build_layers(full, [], now)
    assert lay2["l15"] is not None and abs(lay["l15"]["rsi"] - lay2["l15"]["rsi"]) > 0, "forming mum değeri etkiler"
    # seans dışı 1 dk mumlar (pre-market 12:00 UTC) yok sayılır
    pre = [{"t": ts(2026, 10, 19, 12, 5), "o": 1, "h": 1, "l": 1, "c": 1, "v": 1}]
    assert NF.build_layers(full, pre, now)["l15"] == lay2["l15"]


class FakeFetch:
    def __init__(self, hist, boom=False):
        self.hist, self.boom, self.calls = hist, boom, []

    def bars(self, symbols, timeframe, start_epoch, max_pages=8):
        self.calls.append(timeframe)
        if self.boom:
            raise RuntimeError("ağ yok")
        if timeframe == "15Min":
            return {s: list(self.hist) for s in symbols}
        return {s: [] for s in symbols}


def test_nasdaqfresh_step_session_gate_apply_and_errors():
    hist = regular_15m_history()
    now = hist[-1]["t"] + 900 + 120                        # Cuma 16:00 EDT'den hemen sonra
    open_fn = lambda dt: {"session": "REGULAR"}
    closed_fn = lambda dt: {"session": "CLOSED"}
    f = FakeFetch(hist)
    nf = NF.NasdaqFresh(f, session_fn=lambda dt: {"session": "REGULAR"})
    nf.set_symbols(["aapl", "msft"])
    assert nf.symbols == ["AAPL", "MSFT"]
    # tamamlanmış mumlar yeterli; 1 dk mum yok ama son mum 16:00'da bitti (2 dk önce) -> taze
    assert nf.step(now) == "ok" and set(nf.layers) == {"AAPL", "MSFT"}
    assert f.calls == ["15Min", "1Min"], "ilk turda geçmiş + canlı"
    nf.step(now + 20)
    assert f.calls == ["15Min", "1Min", "1Min"], "geçmiş 5 dk önbellekte"
    vals = [50.0] * 60
    out, done = nf.apply("aapl", vals, now + 21)
    assert done and out[6] != 50.0 and out[12] == 50.0
    assert nf.apply("zzzz", vals, now + 21) == (vals, []), "bilinmeyen sembol: TradingView"
    assert nf.apply("aapl", vals, now + 21 + NF.LAYER_TTL_S + 1)[1] == [], "iş parçacığı ölürse katman TTL sonrası kullanılmaz"
    assert nf.snapshot()["applied_total"] == 1
    # seans kapanınca katmanlar silinir
    nf._session = closed_fn
    assert nf.step(now + 40) == "closed" and nf.layers == {}
    assert nf.apply("aapl", vals, now + 41)[1] == []
    # ağ hatası istisna olarak yükselir (iş parçacığı yutar) ve eski katman TTL ile kendiliğinden düşer
    nf2 = NF.NasdaqFresh(FakeFetch(hist, boom=True), session_fn=open_fn)
    nf2.set_symbols(["AAPL"])
    try:
        nf2.step(now)
        raise AssertionError("istisna bekleniyordu")
    except RuntimeError:
        pass
    # sembol yok -> boşta
    assert NF.NasdaqFresh(FakeFetch(hist), session_fn=open_fn).step(now) == "idle"


def test_regular_minute_handles_early_close_and_extended_hours():
    assert NF._regular_minute(ts(2026, 10, 16, 13, 30)) and NF._regular_minute(ts(2026, 10, 16, 19, 59))
    assert not NF._regular_minute(ts(2026, 10, 16, 13, 29)) and not NF._regular_minute(ts(2026, 10, 16, 20, 0))
    assert not NF._regular_minute(ts(2026, 10, 16, 8, 0)), "pre-market"
    # 27 Kasım 2026 (Şükran Günü sonrası) erken kapanış 13:00 ET = 18:00 UTC (kış saati)
    assert NF._regular_minute(ts(2026, 11, 27, 17, 59)) and not NF._regular_minute(ts(2026, 11, 27, 18, 0)), "erken kapanış"


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn()
            print("OK", n)
