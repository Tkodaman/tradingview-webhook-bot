"""Yol laboratuvarı + radar testleri (düz assert): python tests/test_runway_lab.py"""
import json
import os
import random
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["USE_POSTGRES"] = "false"
os.environ["FEED_HEALTH_NO_THREAD"] = "1"

from services.engine import runway_lab as RL

H = 3600_000


def series(n, seed=1, px=100.0, vol=0.01, t0=0):
    rnd = random.Random(seed)
    out, c = [], px
    for i in range(n):
        o = c
        c = max(0.01, c * (1 + rnd.gauss(0, vol)))
        qv = 1000.0 + rnd.random() * 500
        out.append([t0 + i * H, o, max(o, c) * (1 + abs(rnd.gauss(0, vol / 2))), min(o, c) * (1 - abs(rnd.gauss(0, vol / 2))), c, qv, qv * (0.4 + rnd.random() * 0.2)])
    return out


def test_features_no_lookahead():
    btc = series(24 * 30, seed=7)
    a = series(24 * 30, seed=3)
    bidx = RL.btc_index(btc)
    i = 24 * 20
    f1 = RL.features(a, i, btc, bidx)
    a2 = [list(b) for b in a]
    for b in a2[i + 1:]:
        b[2] *= 3; b[4] *= 3              # gelecek değişse de özellik değişmemeli
    assert f1 == RL.features(a2, i, btc, bidx)
    assert set(RL.FEATS) - set(RL.FUT_FEATS) - set(RL.CAT_FEATS) <= set(f1) and f1["regime"] in ("YUKARI", "AŞAĞI") and f1["off_hi24"] >= 0 and 0 <= f1["pos24"] <= 1
    assert 0.4 <= f1["tbr4"] <= 0.6 and abs(f1["tbr_delta"]) < 0.2, "alıcı payı mumun taker alanından"
    short = [b[:6] for b in a]
    assert RL.features(short, i, btc, bidx)["tbr4"] == 0.5, "taker alanı yoksa nötr"
    assert RL.features(a, 10, btc, bidx) is None


def test_futures_and_catalyst_features_past_only_and_missing_is_none():
    t = 100 * H
    fs = {"fund": [(t - 9 * H, 1.0), (t - 17 * H, 0.5), (t - 1 * H, 3.0), (t + 2 * H, 99.0)],
          "oi": [(t - 24 * H, 100.0), (t - 4 * H, 110.0), (t, 121.0), (t + H, 500.0)],
          "lsr": [(t - 24 * H, 2.0), (t, 2.5)], "taker": [(t - 2 * H, 1.2), (t - H, 1.0), (t + H, 9.0)]}
    f = RL.fut_features(fs, t)
    assert f["fund"] == 3.0 and abs(f["fund_chg"] - (3.0 - 0.75)) < 1e-9, f
    assert f["oi4"] == 10.0 and f["oi24"] == 21.0 and f["lsr"] == 2.5 and f["lsr_chg24"] == 0.5 and f["ftaker4"] == 1.1, f
    none = RL.fut_features({"fund": [], "oi": [], "lsr": [], "taker": []}, t)
    assert all(v is None for k, v in none.items() if k != "hour"), "vadelide olmayan varlık: uydurma yok"
    assert none["hour"] == float((t // H) % 24)
    fp = RL.fut_features({"prem": [(t - 24 * H, 1.0), (t, 3.5), (t + H, 50.0)]}, t)
    assert fp["basis"] == 3.5 and fp["basis_chg24"] == 2.5, fp
    stale = RL.fut_features({"oi": [(t - 30 * H, 1.0)]}, t)
    assert stale["oi4"] is None, "bayat veri kullanılmaz"
    ev = [(t - 10 * H, "POS", RL.title_tokens("Binance Will List Foo (FOO) with Seed Tag Applied")),
          (t - 100 * H, "POS", RL.title_tokens("Binance Will List Bar (BAR)")),
          (t - 50 * H, "NEG", RL.title_tokens("Binance Will Delist FOO, BAZ on 2026-10-20")),
          (t + H, "POS", RL.title_tokens("Binance Futures Will Launch BAZUSDT Perpetual (BAZ)"))]
    assert RL.cat_features(ev, "FOO", t) == {"cat_pos": 1.0, "cat_neg": 1.0}
    assert RL.cat_features(ev, "BAR", t) == {"cat_pos": 0.0, "cat_neg": 0.0}, "72 sa dışında olumlu duyuru sayılmaz"
    assert RL.cat_features(ev, "BAZ", t)["cat_pos"] == 0.0, "gelecekteki duyuru kullanılmaz"


def test_fetch_futures_non_listed_symbol_and_fit_skips_none():
    def bad(url):
        raise RuntimeError("HTTP 400")
    fs = RL.fetch_futures("NOPEUSDT", 0, get=bad, end_ms=10 * H)
    assert fs == {"fund": [], "oi": [], "lsr": [], "taker": [], "prem": []}
    rnd = random.Random(3)
    tr = []
    for k in range(600):
        f = {x: rnd.gauss(0, 1) for x in RL.FEATS}
        f["regime"] = "YUKARI"
        f["oi24"] = None if k % 2 else f["oi24"]
        tr.append({"f": f, "o": "TP" if rnd.random() < 0.3 else "SL", "net": 0.0})
    m = RL.fit(tr)
    assert sum(m["feats"]["oi24"]["n"]) == 300, "ölçülmemiş örnek dilime sayılmaz"
    assert isinstance(RL.score(m, dict(tr[1]["f"])), float)


def test_tasfiye_rule_fixed_thresholds_and_no_fabrication():
    assert RL.KURAL == {"off_hi24_min": 3.0, "basis_chg24_max": 0.0, "oi24_max": 0.0}, "eşik sabit kalmalı (değişirse yeni kimlik)"
    ok = {"off_hi24": 4.0, "basis_chg24": -0.5, "oi24": -2.0}
    assert RL.kural_fires(ok) is True
    assert RL.kural_fires(dict(ok, off_hi24=2.9)) is False, "dip eşiğinin altı"
    assert RL.kural_fires(dict(ok, basis_chg24=0.1)) is False, "prim artıyorsa tasfiye yok"
    assert RL.kural_fires(dict(ok, oi24=None)) is False, "ölçülmeyen koşul sayılmaz (uydurma yok)"
    samples = []
    for k in range(120):
        f = dict(ok if k % 3 == 0 else dict(ok, basis_chg24=1.0), regime="YUKARI")
        hit = k % 6 == 0
        samples.append({"ts": 1_700_000_000 + k * 3600, "sym": "X", "f": f, "o": "TP" if hit else "SL",
                        "net": 3.6 if hit else -2.4, "lv": {"5/3": ("TP" if hit else "SL", 4.6 if hit else -3.4)}})
    rs = RL.rule_stats(samples, 5.0, 3.0)
    assert rs["fired"]["n"] == 40 and rs["base"]["n"] == 120 and rs["id"] == "TASFIYE_V1"
    assert RL.rule_stats(samples, 5.0, 3.0)["fired"]["hit"] == rs["fired"]["hit"]


def test_outcome_and_breakeven():
    bars = [[i * H, 100, 100.5, 99.5, 100, 1] for i in range(30)]
    assert RL.outcome(bars, 0) == ("TO", round(0.0 - RL.COST, 4))
    bars[5] = [5 * H, 100, 104.5, 99.5, 104, 1]
    assert RL.outcome(bars, 0) == ("TP", round(4.0 - RL.COST, 4))
    assert abs(RL.breakeven_hit() - (2.4 / 6.0)) < 1e-9


def test_fit_score_and_evaluate_find_planted_signal_out_of_sample():
    rnd = random.Random(5)
    samples = []
    for k in range(4000):
        vr = rnd.random() * 3
        hit = rnd.random() < (0.55 if vr > 2.4 else 0.15)          # gerçek öncül: yüksek hacim oranı
        f = {x: rnd.gauss(0, 1) for x in RL.FEATS}
        f["vol_ratio"] = vr
        f["regime"] = "YUKARI" if k % 2 else "AŞAĞI"
        samples.append({"ts": 1_700_000_000 + k * 3600, "sym": "X", "f": f, "o": "TP" if hit else rnd.choice(["SL", "TO"]),
                        "net": 3.6 if hit else -1.2})
    rep = RL.evaluate(samples)
    assert rep["ok"] and rep["n_train"] < rep["n"] and rep["n_test"] > 1000
    top_feat = rep["features"][0]
    assert top_feat["feat"] == "vol_ratio" and top_feat["consistent"], top_feat
    assert rep["test_top"]["hit"] > rep["test_all"]["hit"] * 1.5, rep["test_top"]
    assert rep["verdict"].startswith("POZİTİF"), rep["verdict"]
    # sinyal yoksa: üst dilim tabandan iyi değil -> pozitif hüküm verilmez
    flat = [dict(s, o="TP" if rnd.random() < 0.2 else "SL", net=0) for s in samples]
    for s in flat:
        s["net"] = 3.6 if s["o"] == "TP" else -2.4
    assert not RL.evaluate(flat)["verdict"].startswith("POZİTİF")
    assert RL.evaluate(samples[:100])["ok"] is False


def test_evaluate_levels_picks_best_variant_and_volatility_verdict():
    rnd = random.Random(9)
    samples = []
    for k in range(3000):
        f = {x: rnd.gauss(0, 1) for x in RL.FEATS}
        f["adr"] = rnd.random() * 10
        f["regime"] = "YUKARI" if k % 2 else "AŞAĞI"
        vol = f["adr"] > 8                                       # oynak: iki yöne de sert (4/2'de TP de SL de artar)
        r = rnd.random()
        o42 = ("TP" if r < 0.22 else "SL") if vol else ("TP" if r < 0.15 else ("SL" if r < 0.45 else "TO"))
        o44 = "TP" if rnd.random() < (0.6 if f["ret1h"] > 1.0 else 0.3) else "SL"     # yön öncülü yalnız 4/4'te
        lv = {"4/2": (o42, 3.6 if o42 == "TP" else (-2.4 if o42 == "SL" else -0.4)),
              "4/4": (o44, 3.6 if o44 == "TP" else -4.4), "5/3": ("TO", -0.4)}
        samples.append({"ts": 1_700_000_000 + k * 3600, "sym": "X", "f": f, "o": lv["4/2"][0], "net": lv["4/2"][1], "lv": lv})
    rep = RL.evaluate_levels(samples)
    assert rep["level"] == "4/4", rep.get("level")
    assert {v["level"] for v in rep["variants"]} == {"4/2", "4/4"}, "isabetsiz (boş modelli) 5/3 çeşidi seçime ve tabloya girmez"
    v42 = next(v for v in rep["variants"] if v["level"] == "4/2")
    assert not v42["verdict"].startswith("POZİTİF"), v42["verdict"]
    allt = {"n": 1000, "hit": 0.24, "sl": 0.54, "net_mean": -0.41, "t": -19.0}
    top = {"n": 100, "hit": 0.31, "sl": 0.67, "net_mean": -0.50, "t": -5.0}
    rg = {"YUKARI": {"top": {"n": 0}, "all": {"n": 0}}, "AŞAĞI": {"top": {"n": 0}, "all": {"n": 0}}}
    assert RL._verdict(top, allt, rg).startswith("OYNAKLIK"), "canlı 17 Eki sayıları: isabet ve stop birlikte arttı"
    assert RL._verdict(dict(top, net_mean=-0.30, sl=0.5), allt, rg).startswith("SIRALAMA")
    assert RL._verdict(dict(top, net_mean=0.6, t=3.0), allt, rg).startswith("POZİTİF")
    assert RL._verdict(dict(top, n=10), allt, rg).startswith("kanıt yok")


def test_radar_scan_resolve_report_with_fake_exchange():
    now_s = 1_800_000_000
    t0 = (now_s - 20 * 86400) * 1000 // H * H
    data = {s: series(24 * 22, seed=i + 1, t0=t0) for i, s in enumerate(["BTCUSDT", "AAAUSDT", "BBBUSDT", "CCCUSDT", "USDCUSDT"])}

    def fake_get(url):
        if "ticker/24hr" in url:
            return [{"symbol": s, "quoteVolume": "1000", "lastPrice": "1"} for s in data]
        sym = url.split("symbol=")[1].split("&")[0]
        st = int(url.split("startTime=")[1].split("&")[0]) if "startTime=" in url else 0
        return [[b[0], b[1], b[2], b[3], b[4], 0, 0, b[5], 0, 0, b[6]] for b in data[sym] if b[0] >= st][:1000]

    d = tempfile.mkdtemp()
    lab = {"ok": True, "threshold": -99.0, "model": {"base": 0.2, "feats": {"ret1h": {"edges": [0.0], "keys": ["0", "1"], "ll": [0.0, 0.5]}}}}
    json.dump(lab, open(os.path.join(d, "lab.json"), "w"))
    rr = RL.RunwayRadar(lab_path=os.path.join(d, "lab.json"), path=os.path.join(d, "radar.json"), get=fake_get)
    import time as _t
    real = _t.time
    try:
        _t.time = lambda: now_s - 2 * 86400            # tarama 2 gün önce: sonuçlanabilir
        rows = rr.scan(now_s - 2 * 86400)
        syms = {r["sym"] for r in rows}
        assert "USDCUSDT" not in syms, "sabit coin evrene girmez"
        assert any(r["kind"] == "RADAR" for r in rows) and all(r["kind"] in ("RADAR", "KONTROL") for r in rows)
        _t.time = lambda: now_s
        rr.resolve(now_s)
    finally:
        _t.time = real
    rep = rr.report()
    assert rep["radar"]["n"] + rep["control"]["n"] >= 1 and rep["verdict"] == "kanıt yok", rep
    assert "Radar" in RL.context_text(rep)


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
