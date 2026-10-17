"""Kaynak karnesi testleri (düz assert): python tests/test_source_scorecard.py"""
import os, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"

from services.engine import source_scorecard as SC

T0 = 1_800_000_000.0


def mk(prices):
    """prices: {sembol: fiyat | None}; testte değiştirilebilir."""
    path = os.path.join(tempfile.mkdtemp(), "sc.json")
    card = SC.SourceScorecard(path=path, price_fn=lambda s: prices.get(s))
    return card, path


def item(src, sym, d=0.8, st=0.9):
    return {"source": src, "symbols": [sym], "direction": d, "strength": st}


def test_record_gates_direction_strength_dedup_and_missing_price():
    prices = {"BTCUSDT": 100.0, "ETHUSDT": 10.0}
    c, _ = mk(prices)
    assert c.record(item("a", "ETHUSDT", d=0.1), T0) == 0, "zayıf yön sayılmaz"
    assert c.record(item("a", "ETHUSDT", st=0.2), T0) == 0, "zayıf güç sayılmaz"
    assert c.record(item("a", "NOPRICE"), T0) == 0, "fiyatı olmayan (kapalı piyasa) kaydedilmez"
    assert c.record(item("a", "ETHUSDT"), T0) == 1
    assert c.record(item("a", "ETHUSDT"), T0 + 600) == 0, "aynı (kaynak, sembol) 30 dk içinde bir kez"
    assert c.record(item("a", "ETHUSDT"), T0 + SC.DEDUP_S + 1) == 1 and c.record(item("b", "ETHUSDT"), T0 + 5) == 1, "farklı kaynak ayrı sayılır"


def test_evaluate_uses_btc_adjusted_alpha_for_crypto_and_raw_for_stocks():
    prices = {"BTCUSDT": 100.0, "ETHUSDT": 10.0, "NVDA": 200.0}
    c, _ = mk(prices)
    c.record(item("a", "ETHUSDT", d=0.8), T0)
    c.record(item("a", "NVDA", d=-0.8), T0)
    assert c.evaluate(T0 + 600) == 0, "ufuk dolmadan değerlendirilmez"
    prices.update({"BTCUSDT": 102.0, "ETHUSDT": 10.5, "NVDA": 198.0})           # ETH +5%, BTC +2% -> alfa +3; NVDA -1%, yön negatif -> +1
    assert c.evaluate(T0 + SC.HORIZON_S + 10) == 2
    rows = {r[2]: r[1] for r in c.state["results"]["a"]}
    assert abs(rows["ETHUSDT"] - 3.0) < 1e-6 and abs(rows["NVDA"] - 1.0) < 1e-6, rows


def test_missing_price_at_horizon_never_fabricates_a_result():
    prices = {"BTCUSDT": 100.0, "ETHUSDT": 10.0}
    c, _ = mk(prices)
    c.record(item("a", "ETHUSDT"), T0)
    prices["ETHUSDT"] = None
    assert c.evaluate(T0 + SC.HORIZON_S + 10) == 0 and not c.state["results"]
    assert c.evaluate(T0 + SC.HORIZON_S + 5000) == 0 and not c.state["pending"], "çok geç kalan örnek atılır"


def _fill(c, src, vals, hours_apart=1):
    c.state["results"][src] = [[T0 + i * 3600 * hours_apart, v, "X"] for i, v in enumerate(vals)]


def test_stats_levels_and_cluster_t():
    c, _ = mk({})
    _fill(c, "good", [0.5 + 0.05 * (i % 3) for i in range(40)])                  # 40 saat, tutarlı pozitif
    _fill(c, "noise", [(-1) ** i * 0.5 for i in range(40)])
    _fill(c, "few", [1.0] * 5)
    g, n, f = c.stats("good"), c.stats("noise"), c.stats("few")
    assert g["level"] == "ölçüldü" and g["mean_alpha_pct"] > 0 and g["hit_pct"] == 100.0, g
    assert n["level"] != "ölçüldü" and f["level"] == "yetersiz" and c.stats("none")["n"] == 0
    # aynı saatteki 40 olay bağımsız sayılmaz: 1 saat, 40 olay -> 'ölçüldü' olamaz
    c.state["results"]["burst"] = [[T0 + i, 0.9, "X"] for i in range(40)]
    assert c.stats("burst")["level"] != "ölçüldü" and c.stats("burst")["hours"] == 1


def test_multipliers_move_only_on_evidence_decay_back_and_stay_bounded():
    c, _ = mk({})
    _fill(c, "good", [0.6 + 0.02 * (i % 4) for i in range(40)])
    _fill(c, "bad", [-0.6 - 0.02 * (i % 4) for i in range(40)])
    _fill(c, "noise", [(-1) ** i * 0.4 for i in range(40)])
    c.state["mult"]["noise"] = 1.3                                                # eski kanıtsız ayar
    ch = c.update_multipliers(T0)
    assert c.multiplier("good") == 1.1 and c.multiplier("bad") == 0.9, (c.state["mult"], ch)
    assert abs(c.multiplier("noise") - 1.25) < 1e-9, "kanıt yoksa 1.0'a doğru geri döner"
    assert c.update_multipliers(T0 + 60) == [], "saatte bir"
    for k in range(30):
        c.update_multipliers(T0 + 7200 * (k + 1))
    assert c.multiplier("good") == SC.MULT_MAX and c.multiplier("bad") == SC.MULT_MIN and c.multiplier("noise") == 1.0
    assert c.changes_since(T0 - 1) and "good" in " ".join(c.changes_since(T0 - 1))


def test_persistence_roundtrip_and_summary():
    prices = {"BTCUSDT": 100.0, "ETHUSDT": 10.0}
    c, path = mk(prices)
    c.record(item("a", "ETHUSDT"), T0)
    _fill(c, "good", [0.5] * 12)
    c.save()
    d = SC.SourceScorecard(path=path, price_fn=lambda s: None)
    assert len(d.state["pending"]) == 1 and d.stats("good")["n"] == 12
    s = d.summary(3)
    assert s["sources_scored"] == 1 and s["best"][0]["source"] == "good" and "kanıt" in s["rule"] or "n>=" in s["rule"]


def test_news_pulse_weights_use_multiplier_and_listing_alert():
    from services.engine import news_pulse as NP
    from services.engine.source_scorecard import source_scorecard as live
    p = NP.NewsPulse(data_dir=tempfile.mkdtemp())
    p.known_symbols = lambda: {"ETHUSDT"}
    now = time.time()
    p.items.append({"ts": now, "source": "tg_x_test", "weight": 1.0, "text": "t", "title": "", "link": "", "direction": 0.8, "strength": 0.9,
                    "symbols": ["ETHUSDT"], "figures": {}, "macro": False, "crypto": True, "kind": "x"})
    base = p.aggregate(now)["ETHUSDT"]["social"]
    live.state["mult"]["tg_x_test"] = 0.5
    try:
        half = p.aggregate(now)["ETHUSDT"]["social"]
    finally:
        live.state["mult"].pop("tg_x_test", None)
    assert 0 < half < base, (base, half)
    assert NP.LISTING_RE.search("Binance Will List Foo (FOO) with Seed Tag Applied") and NP.LISTING_RE.search("Binance will delist XYZ")
    assert not NP.LISTING_RE.search("Binance weekly market recap")


def test_default_sources_are_unique_and_well_formed():
    from services.engine import news_pulse as NP
    names = [s["name"] for s in NP.DEFAULT_SOURCES]
    assert len(names) == len(set(names)) and len(names) >= 30
    for s in NP.DEFAULT_SOURCES:
        assert s["url"].startswith("https://") and s["kind"] in ("rss", "telegram", "bluesky") and 0 < s["weight"] <= 1.5 and s["interval"] >= 60, s
    assert "cryptoslate" not in " ".join(names).lower() and "cryptopanic" not in " ".join(names).lower(), "doğrulanamayan (403/410) kaynak eklenmez"
    reddit = [s["name"] for s in NP.DEFAULT_SOURCES if s["name"].startswith("reddit_")]
    assert sorted(reddit) == ["reddit_bitcoin", "reddit_crypto"], "ek Reddit yok: veri merkezi IP'sinde 429, eski ikisini de sıkıştırır"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
