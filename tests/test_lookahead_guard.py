"""GELECEK SIZINTISI BEKÇİSİ (freqtrade lookahead-analysis'ten uyarlandı): python tests/test_lookahead_guard.py
Yöntem: aynı an için özellik (a) tüm veriyle, (b) veri o ana KESİLMİŞKEN hesaplanır; fark = özellik geleceği görüyor.
Kapsam: runway_lab.features / fut_features / cat_features, scale_arms.features ve vadeli verinin damga anlamı (taker dönem başı)."""
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["USE_POSTGRES"] = "false"
os.environ["FEED_HEALTH_NO_THREAD"] = "1"

from services.engine import runway_lab as RL
from services.engine import scale_arms as SA

H = 3600_000
T0 = 1_760_000_000_000 - 1_760_000_000_000 % H


def bars(n, seed, px=100.0):
    rnd, out = random.Random(seed), []
    for i in range(n):
        o = px
        px = max(1.0, px * (1 + rnd.gauss(0, 0.01)))
        hi, lo = max(o, px) * (1 + rnd.random() * 0.005), min(o, px) * (1 - rnd.random() * 0.005)
        qv = 1e6 * (0.5 + rnd.random())
        out.append([T0 + i * H, o, hi, lo, px, qv, qv * rnd.random()])
    return out


A, BTC = bars(700, 1), bars(700, 2, 60000.0)


def test_runway_features_do_not_see_future_bars():
    full_idx = RL.btc_index(BTC)
    checked = 0
    for i in range(400, 690, 17):
        cut, bcut = A[:i + 1], BTC[:i + 1]
        f_full = RL.features(A, i, BTC, full_idx)
        f_cut = RL.features(cut, i, bcut, RL.btc_index(bcut))
        assert f_full == f_cut, (i, {k: (f_full[k], f_cut[k]) for k in f_full if f_full[k] != f_cut.get(k)})
        checked += 1
    assert checked > 10


def test_scale_arms_features_do_not_see_future_bars():
    for i in range(300, 690, 23):
        entry = A[i][0] + H                                      # i. mum kapanınca giriş
        assert SA.features(A, BTC, entry) == SA.features(A[:i + 1], BTC[:i + 1], entry), i


def test_fut_and_catalyst_features_only_use_past():
    rnd = random.Random(3)
    fs = {k: [(T0 + j * H, rnd.random()) for j in range(700)] for k in ("oi", "lsr", "taker", "prem")}
    fs["fund"] = [(T0 + j * 8 * H, rnd.random()) for j in range(90)]
    ev = [(T0 + j * 5 * H, "POS" if j % 3 else "NEG", frozenset({"AAA"})) for j in range(140)]
    for j in range(200, 690, 29):
        t = T0 + j * H
        past = {k: [x for x in v if x[0] <= t] for k, v in fs.items()}
        assert RL.fut_features(fs, t) == RL.fut_features(past, t), j
        assert RL.cat_features(ev, "AAA", t) == RL.cat_features([e for e in ev if e[0] <= t], "AAA", t), j


def test_taker_ratio_is_stamped_at_period_close():
    """Binance takerlongshortRatio 'timestamp' = dönem BAŞI (18 Eki ölçüldü); oi/lsr = anlık. Taker kapanışa (+1 sa) kaydırılmalı."""
    start = T0 + 100 * H

    def get(url):
        if "takerlongshortRatio" in url or "openInterestHist" in url or "globalLongShortAccountRatio" in url:
            return [{"timestamp": start + j * H, "buySellRatio": "1.0", "sumOpenInterestValue": "1.0", "longShortRatio": "1.0"} for j in range(5)]
        return []

    fs = RL.fetch_futures("AAAUSDT", start, get=get, end_ms=start + 10 * H)
    assert [ts for ts, _ in fs["taker"]] == [start + (j + 1) * H for j in range(5)], fs["taker"]
    assert [ts for ts, _ in fs["oi"]] == [start + j * H for j in range(5)]
    assert [ts for ts, _ in fs["lsr"]] == [start + j * H for j in range(5)]


if __name__ == "__main__":
    fails = 0
    for k, v in list(globals().items()):
        if k.startswith("test_") and callable(v):
            try:
                v()
                print("OK  ", k)
            except AssertionError as e:
                fails += 1
                print("FAIL", k, e)
    print("hata:", fails)
    sys.exit(1 if fails else 0)
