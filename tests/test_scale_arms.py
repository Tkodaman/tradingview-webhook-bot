"""Ölçek & giriş kolları testleri (düz assert): python tests/test_scale_arms.py"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["USE_POSTGRES"] = "false"

from services.engine import scale_arms as SA

H = 3600_000
M5 = 300_000


def bars(t0, n, step, px=100.0, drift=0.0, rng=1.0):
    out = []
    for i in range(n):
        c = px * (1 + drift * i)
        out.append([t0 + i * step, c, c * (1 + rng / 100), c * (1 - rng / 100), c])
    return out


def test_replay_tp_sl_timeout_and_conservative_same_bar():
    e_ms = 10 * H
    path = [[e_ms + i * M5, 100, 100.5, 99.5, 100] for i in range(30)]
    assert SA.replay(path, e_ms, 100, 2.0, 1.0, 2)["outcome"] == "TO"
    path[5] = [e_ms + 5 * M5, 100, 102.5, 99.5, 101]
    r = SA.replay(path, e_ms, 100, 2.0, 1.0, 2)
    assert r["outcome"] == "TP" and r["gross"] == 2.0 and abs(r["net"] - (2.0 - SA.COST)) < 1e-9
    path[3] = [e_ms + 3 * M5, 100, 103, 98.5, 100]            # aynı barda ikisi: stop (muhafazakâr), daha önce
    assert SA.replay(path, e_ms, 100, 2.0, 1.0, 2)["outcome"] == "SL"
    assert SA.replay(path[:10], e_ms, 100, 2.0, 1.0, 2) is None, "ufuk dolmadıysa sonuç yok"


def test_replay_dip_entry_fills_or_skips():
    e_ms = 0
    path = [[i * M5, 100, 100.2, 99.9, 100] for i in range(200)]
    assert SA.replay(path, e_ms, 100, 1.0, 1.0, 2, dip_pct=0.5, wait_h=1)["outcome"] == "SKIP"
    path[4] = [4 * M5, 100, 100, 99.4, 99.6]                 # limit 99.5 doldu
    path[10] = [10 * M5, 100, 100.6, 99.9, 100.5]            # 99.5 x 1.01 = 100.495 -> TP
    r = SA.replay(path, e_ms, 100, 1.0, 1.0, 2, dip_pct=0.5, wait_h=1)
    assert r["outcome"] == "TP", r


def test_features_no_lookahead_and_filters():
    e_ms = 20 * 24 * H
    h1 = bars(0, 20 * 24 + 48, H, drift=0.0001)              # girişten sonrası da var: kullanılmamalı
    btc = bars(0, 20 * 24 + 48, H, drift=-0.0002)
    f = SA.features(h1, btc, e_ms)
    assert f["adr"] and f["ret1h"] > 0 and f["regime"] == "AŞAĞI" and f["btc4h"] < 0
    f2 = SA.features(h1[:20 * 24], btc[:20 * 24], e_ms)
    assert f == f2, "girişten sonraki mumlar özellikleri değiştirmemeli"
    assert SA.passes("no_chase", f) is False and SA.passes("regime_up", f) is False and SA.passes(None, f) is True
    assert SA.passes("no_chase", {"ret1h": None}) is None


def test_second_generation_filters_levels_and_since():
    f = {"off_hi24": 2.0, "ret1h": 0.3, "regime": "YUKARI"}
    assert SA.passes("not_top", f) is True and SA.passes("not_top+regime_up", f) is True
    assert SA.passes("not_top", {"off_hi24": 0.4, "ret1h": 0.3}) is False, "24 sa zirvesine %1'den yakın = yerel tepe"
    assert SA.passes("not_top", {"off_hi24": 3.0, "ret1h": 1.5}) is False, "son saat +%1.5 = kovalama"
    assert SA.passes("not_top+regime_up", {"off_hi24": 2.0, "ret1h": 0.0, "regime": "AŞAĞI"}) is False
    assert SA.passes("not_top", {"off_hi24": None, "ret1h": 0.0}) is None
    r4 = next(a for a in SA.ARMS if a["id"] == "R4")
    assert SA.levels(r4, {}, {"adr": None}) == {"tp": 4.0, "sl": 2.0}, "sabit seviye ADR istemez"
    res = [{"id": i, "opened_ts": SA.SINCE2 - 3600 if i < 5 else SA.SINCE2 + 3600, "regime": "YUKARI",
            "arms": {"A0": {"outcome": "TO", "net": -0.1, "gross": 0.3}, "R4": {"outcome": "TP", "net": 3.6, "gross": 4.0}}} for i in range(12)]
    rep = SA.aggregate(res)
    r = next(a for a in rep["arms"] if a["id"] == "R4")
    a0 = next(a for a in rep["arms"] if a["id"] == "A0")
    assert r["forward"]["n"] == 7 and r["since"] == SA.SINCE2, r
    assert a0["forward"]["n"] == 12, "1. kuşak kendi FORWARD_FROM'unu korur"
    e_ms = 30 * 24 * H
    h1 = bars(0, 30 * 24 + 10, H)
    ff = SA.features(h1, h1, e_ms)
    assert ff["off_hi24"] is not None and abs(ff["off_hi24"] - 1.0) < 0.01, ff


def test_aggregate_in_out_sample_and_candidate():
    res = []
    for i in range(80):
        fwd = i >= 40
        rg = "YUKARI" if i % 2 else "AŞAĞI"
        res.append({"id": i, "opened_ts": SA.FORWARD_FROM + ((i % 4) * 86400 + 100 if fwd else -100), "regime": rg, "actual_net": -0.5,
                    "arms": {"A0": {"outcome": "TO", "net": -0.6 + (i % 3) * 0.01, "gross": -0.2},
                             "S6": {"outcome": "TP", "net": 0.8 + (i % 5) * 0.1, "gross": 1.2}}})
    rep = SA.aggregate(res)
    s6 = next(a for a in rep["arms"] if a["id"] == "S6")
    a0 = next(a for a in rep["arms"] if a["id"] == "A0")
    assert s6["in_sample"]["n"] == 40 and s6["forward"]["n"] == 40
    assert s6["candidate"] == "KABUL (kâğıda bağla)", s6
    assert a0["all"]["verdict"] == "NEGATİF" and a0["candidate"] == "ELENDİ (negatif)"
    one_day = [dict(r, opened_ts=SA.FORWARD_FROM + 100) if r["opened_ts"] >= SA.FORWARD_FROM else r for r in res]
    s6b = next(a for a in SA.aggregate(one_day)["arms"] if a["id"] == "S6")
    assert s6b["candidate"].startswith("aday") and s6b["forward_days"] == 1, "tek günlük dalga kabul edilmez"
    assert s6["vs_A0"]["diff_mean"] > 1.0
    assert SA.best_arm(rep)["id"] == "S6"
    assert "S6" in SA.context_text(rep)


def test_trial_bar_holds_lucky_arm_at_candidate():
    """20 kol arasında dış örnek t~2.5 (tek testte 'POZİTİF') KABUL olmaz: deneme barajı t>=3.02 ister (qanat 'count' kuralı)."""
    res = []
    for i in range(80):
        fwd = i >= 40
        net = 0.2 + (0.5 if (i // 2) % 2 else -0.5)
        res.append({"id": i, "opened_ts": SA.FORWARD_FROM + ((i % 4) * 86400 + 100 if fwd else -100), "regime": "YUKARI" if i % 2 else "AŞAĞI",
                    "arms": {"A0": {"outcome": "TO", "net": -0.6, "gross": -0.2}, "S6": {"outcome": "TP", "net": net, "gross": net + 0.4}}})
    s6 = next(a for a in SA.aggregate(res)["arms"] if a["id"] == "S6")
    t = s6["forward"]["t"]
    assert 2.0 <= t < 3.02 and s6["forward"]["verdict"] == "POZİTİF", s6["forward"]
    assert s6["bar"]["trials"] == len(SA.ARMS) and s6["bar"]["clears"] is False
    assert s6["candidate"].startswith("aday (deneme barajı"), s6["candidate"]


def test_run_incremental_with_fake_fetch():
    now = SA.FORWARD_FROM + 10 * 86400
    calls = []

    def fake(sym, interval, start, limit):
        calls.append((sym, interval))
        step = H if interval == "1h" else M5
        n = limit if interval == "5m" else min(limit, 400)
        return bars(start - start % step, n, step, drift=0.00002)

    with tempfile.TemporaryDirectory() as d:
        sa = SA.ScaleArms(path=os.path.join(d, "sa.json"), fetch=fake)
        picks = [{"id": f"P{i}", "group": "CRYPTO", "symbol": "ABCUSDT", "entry": 100.0, "opened_ts": now - 5 * 86400 + i * 3600,
                  "tp0": 7.0, "sl0": 3.5, "net_pct": -0.4} for i in range(3)]
        picks.append({"id": "N1", "group": "NASDAQ", "symbol": "AAPL", "entry": 1, "opened_ts": now - 5 * 86400})
        picks.append({"id": "YOUNG", "group": "CRYPTO", "symbol": "ABCUSDT", "entry": 1, "opened_ts": now - 3600})
        rep = sa.run(picks, now=now)
        assert rep["n_picks"] == 3, rep["n_picks"]
        n_calls = len(calls)
        rep2 = sa.run(picks, now=now)
        assert rep2["n_picks"] == 3 and len(calls) == n_calls, "aynı seçim ikinci kez çekilmez"
        assert os.path.exists(os.path.join(d, "sa.json"))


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
