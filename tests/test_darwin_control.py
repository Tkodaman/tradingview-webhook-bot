"""Darwin kontrol kolu testleri (düz assert): python tests/test_darwin_control.py
Kural: öğrenilmiş girdiler (genler, sağlayıcı ağırlıkları, router Darwin bonusu) çıkarılmış seçim, aynı adaylardan yan yana kaydedilir; seçimi DEĞİŞTİRMEZ."""
import json, logging, os, sys, tempfile, types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"
m_ = types.ModuleType("core.logger"); m_.logger = logging.getLogger("t"); sys.modules["core.logger"] = m_

from services.engine import darwin_arena_rotation as R
from services.engine import darwin_control as DC
from services.engine import rank_bridge as RB

NOW = 1_800_000_000.0


def mk(sym, market, price=100.0, **kw):
    d = {"symbol": sym, "market": market, "price": price, "change_pct": 1.0, "is_open": True,
         "confidence": 60.0, "volume_ratio": 1.0, "xray_ratio": 1.0, "cmf": 0.0, "rsi_mtf": 55.0,
         "high": price * 1.02, "low": price * 0.98}
    d.update(kw)
    return d


def fresh():
    d = tempfile.mkdtemp()
    a = R.DarwinArenaRotation(data_dir=d)
    a.open_shadow_fn = lambda symbol, **kw: object()
    a.regime_fn = lambda: {"regime": "TRENDING_BULL", "stance": "ATTACK"}
    a.market_open_fn = lambda sym, grp: True
    return a, d


def cand(a, tick, genes, ext_w=None):
    sc = a.score_asset(tick, genes, "TRENDING_BULL", use_momentum=False)
    return {"symbol": tick["symbol"], "group": "CRYPTO", "tick": tick, "tier": 2, **sc}


def test_control_score_equals_neutral_arena_score():
    a, _ = fresh()
    neutral = {g: 1.0 for g in R.GENE_OF_COMPONENT.values()}
    t = mk("AAAUSDT", "CRYPTO", volume_ratio=2.5, xray_ratio=1.3, cmf=0.2, confidence=62.0)
    r = cand(a, t, neutral)
    assert abs(DC.control_score(r, 0.0) - r["score"]) < 0.01, (DC.control_score(r, 0.0), r["score"])


def test_control_removes_learned_genes_and_darwin_boost():
    a, _ = fresh()
    learned = {g: 1.0 for g in R.GENE_OF_COMPONENT.values()}
    learned["vol_weight_mult"] = 2.0
    t = mk("AAAUSDT", "CRYPTO", volume_ratio=3.0, confidence=60.0)
    active = cand(a, t, learned)
    neutral = cand(a, t, {g: 1.0 for g in R.GENE_OF_COMPONENT.values()})
    assert active["score"] > neutral["score"], "öğrenilmiş gen aktif puanı değiştirir"
    assert abs(DC.control_score(active, 0.0) - neutral["score"]) < 0.01, "kontrol genleri dondurur"
    assert abs(DC.control_score(active, 5.0) - (neutral["score"] - 5.0)) < 0.01, "router bonusu (+5) kontrolde çıkarılır"
    assert abs(DC.control_score(active, -3.0) - (neutral["score"] + 3.0)) < 0.01, "router cezası (-3) kontrolde çıkarılır"
    w = dict(active, signals={"oscillator": 1.0, "macro_regime": 1.0})       # sağlayıcı ağırlığı 2.0 ise aktif ext büyür; kontrol 1.0 kullanır
    assert abs(DC.control_score(w, 0.0) - (DC.control_score(dict(w, signals={}), 0.0) + 12.0 * 0 + min(12.0, 2.0 * 6.0))) < 0.01


def test_control_ranked_reorders_and_select_keeps_quota():
    a, _ = fresh()
    learned = {g: 1.0 for g in R.GENE_OF_COMPONENT.values()}
    learned["vol_weight_mult"] = 2.5
    hi_vol = cand(a, mk("VOLUSDT", "CRYPTO", volume_ratio=4.0, confidence=40.0), learned)       # öğrenilmiş gen sayesinde öne çıkar
    plain = cand(a, mk("PLNUSDT", "CRYPTO", volume_ratio=1.0, confidence=62.0), learned)
    ranked = {"CRYPTO": sorted([hi_vol, plain], key=lambda r: (r["tier"], r["score"]), reverse=True), "NASDAQ": [], "BIST": []}
    assert ranked["CRYPTO"][0]["symbol"] == "VOLUSDT"
    ctl = DC.control_ranked(ranked, lambda s: 0.0)
    assert ctl["CRYPTO"][0]["symbol"] == "PLNUSDT", [r["symbol"] for r in ctl["CRYPTO"]]
    picked = a._select(ctl, {"CRYPTO": 1, "NASDAQ": 0, "BIST": 0})
    assert [p["symbol"] for p in picked] == ["PLNUSDT"], "kota korunur"
    assert [r["symbol"] for r in ranked["CRYPTO"]] == ["VOLUSDT", "PLNUSDT"], "aktif sıralama DEĞİŞMEZ"


def test_run_cycle_records_both_arms_without_changing_picks():
    a, d = fresh()
    RB.clear()
    ticks = {f"C{i}USDT": mk(f"C{i}USDT", "CRYPTO", 10 + i, confidence=90 - i * 2) for i in range(8)}
    base = a.run_cycle(dict(ticks), "ROTATION", NOW)
    b, d2 = fresh()
    DC_record = DC.record_cycle
    DC.record_cycle = lambda *aa, **kk: (_ for _ in ()).throw(RuntimeError("kayıt çökerse arena çalışmaya devam etmeli"))
    try:
        again = b.run_cycle(dict(ticks), "ROTATION", NOW)
    finally:
        DC.record_cycle = DC_record
    assert [p["symbol"] for p in base["picks"]] == [p["symbol"] for p in again["picks"]], "kontrol kolu seçimi değiştirmez (çökse bile)"
    rows = [json.loads(x) for x in open(os.path.join(d, DC.CYCLES_FILE), encoding="utf-8")]
    assert len(rows) == 1 and rows[0]["actual"] and rows[0]["control"] and rows[0]["random"], rows
    assert not os.path.exists(os.path.join(d2, DC.CYCLES_FILE)), "çöken kayıt dosya bırakmaz"


def test_random_arm_is_seeded_tier_stratified_and_not_a_copy():
    cands = {"CRYPTO": [{"symbol": f"C{i}", "tier": 2 if i < 3 else 1, "score": 100 - i, "tick": {}} for i in range(12)]}
    r1 = DC.random_ranked(cands, "CYC-1")["CRYPTO"]
    r2 = DC.random_ranked(cands, "CYC-1")["CRYPTO"]
    r3 = DC.random_ranked(cands, "CYC-2")["CRYPTO"]
    assert [x["symbol"] for x in r1] == [x["symbol"] for x in r2], "aynı dalga kimliği = aynı sıra (tekrarlanabilir)"
    assert {x["symbol"] for x in r1[:3]} == {"C0", "C1", "C2"}, "rütbe katmanı korunur"
    assert [x["symbol"] for x in r1] != [x["symbol"] for x in cands["CRYPTO"]] or [x["symbol"] for x in r3] != [x["symbol"] for x in cands["CRYPTO"]], "puan sırasının kopyası olmamalı"


def _cyc(i, day, actual, control, t0=1_800_000_000):
    ts = t0 + day * 86400 + i * 1800
    mk_ = lambda syms: [{"s": s, "g": "CRYPTO", "px": 1.0, "t": 2, "sc": 1.0} for s in syms]
    return {"ts": ts, "id": f"c{day}-{i}", "kind": "EXTRA", "actual": mk_(actual), "control": mk_(control), "boost_missing": 0}, ts


def _labels(cycles_nets):
    return {f"{s}|{ts}": ["TP" if n > 0 else "SL", n] for ts, s, n in cycles_nets}


def test_evaluate_verdicts_follow_paired_evidence():
    def build(delta, n_per_day=12, days=4, noise=0.4):
        cyc, nets = [], []
        for day in range(days):
            for i in range(n_per_day):
                c, ts = _cyc(i, day, [f"A{day}_{i}", "S"], [f"K{day}_{i}", "S"])
                cyc.append(c)
                e = ((i % 5) - 2) * noise
                nets += [(ts, f"A{day}_{i}", 1.0 + delta + e), (ts, f"K{day}_{i}", 1.0 - e * 0.5), (ts, "S", 0.5)]
        return cyc, _labels(nets)
    c, l = build(1.5)
    r = DC.evaluate(c, l)
    assert r["verdict"] == "ÖĞRENME_KATKI_VERİYOR" and r["diff_cycles"] == 48 and r["days"] == 4, r
    assert r["overlap_pct"] == 50.0, r
    c, l = build(-1.5)
    assert DC.evaluate(c, l)["verdict"] == "ÖĞRENME_ZARAR_VERİYOR"
    c, l = build(0.0, noise=1.5)
    assert DC.evaluate(c, l)["verdict"] in ("FARK_YOK", "KANIT_BİRİKİYOR"), "fark yoksa hüküm verilmez"
    c, l = build(1.5, n_per_day=4)
    assert DC.evaluate(c, l)["verdict"] == "KANIT_BİRİKİYOR", "16 dalga < 30"
    c, l = build(1.5, days=2, n_per_day=20)
    assert DC.evaluate(c, l)["verdict"] == "KANIT_BİRİKİYOR", "2 gün < 3"
    c, l = build(1.5)
    l.pop(next(iter(l)))                                        # bir etiket eksik: o dalga karara girmez (yarım sonuç yok)
    assert DC.evaluate(c, l)["labeled_cycles"] == 47
    ident = []
    for i in range(40):
        cc, ts = _cyc(i, i % 4, ["X", "Y"], ["X", "Y"])
        ident.append(cc)
    li = _labels([(c_["ts"], s, 1.0) for c_ in ident for s in ("X", "Y")])
    ri = DC.evaluate(ident, li)
    assert ri["diff_cycles"] == 0 and ri["overlap_pct"] == 100.0 and ri["verdict"] == "KANIT_BİRİKİYOR", ri


def test_label_pending_labels_only_settled_crypto_and_caches():
    from services.engine import outcome_label as OL
    d = tempfile.mkdtemp()
    c1, ts1 = _cyc(0, 0, ["AAAUSDT"], ["BBBUSDT"])
    c2, ts2 = _cyc(1, 0, ["CCCUSDT"], ["DDDUSDT"])
    c2["actual"][0]["g"] = "NASDAQ"                                # kripto olmayan etiketlenmez (Binance mumu yok)
    with open(os.path.join(d, DC.CYCLES_FILE), "w", encoding="utf-8") as fh:
        fh.write(json.dumps(c1) + "\n" + json.dumps(c2) + "\n")
    calls = []

    def fetch(sym, ts, n):
        calls.append(sym)
        return [(int(ts * 1000) + 300000 * (i + 1), 1.0, 1.05, 1.0, 1.05) for i in range(n)]
    now = ts2 + DC.SETTLE_S + 5
    res = DC.label_pending(d, now=now, fetch=fetch)
    assert sorted(calls) == ["AAAUSDT", "BBBUSDT", "DDDUSDT"], calls
    n_before = len(calls)
    DC.label_pending(d, now=now, fetch=fetch)
    assert len(calls) == n_before, "önbellek: aynı seçim iki kez mum çekmez"
    early = DC.label_pending(d, now=ts1 + 60, fetch=fetch)
    assert early["fetches"] == 0, "sonucu belli olmayan seçim etiketlenmez"
    rep = DC.report(d)
    assert rep["recorded_cycles"] == 2 and "GÖLGE" in rep["mode"]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
