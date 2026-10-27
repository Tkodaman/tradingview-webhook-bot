"""Öğrenme düzeneği testleri: politika yarışı, sıralayıcı yarışı, öğrenme yöneticisi, yeni çıkış kuralları
(düz assert): python tests/test_learning_loop.py"""
import json, logging, os, sys, tempfile, time, types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
m = types.ModuleType("core.logger"); m.logger = logging.getLogger("t"); sys.modules["core.logger"] = m

from services.risk_engine import dynamic_exit as DX
from services.risk_engine import exit_policies as XP
from services.engine import learned_params as LP
from services.engine import learning_governor as LG
from services.engine import darwin_arena_rotation as R
from services.engine import early_signal as ES
from services.engine import fair_rank as FR

E = 100.0


def tmp_params(params=None):
    d = tempfile.mkdtemp()
    p = os.path.join(d, "learning_governor.json")
    if params is not None:
        json.dump({"params": params}, open(p, "w", encoding="utf-8"))
    LP.set_path(p)
    return p


# ── yeni dinamik çıkış kuralları ────────────────────────────────────────────────────────────────────
def run(**kw):
    base = dict(entry=E, price=E, peak=E, sl=98.0, tp=104.0, init_tp=104.0, init_sl=98.0, elapsed_min=10, max_hold_min=180,
                atr_pct_now=1.0, atr_pct_entry=1.0, tape_now="NEUTRAL", tape_entry="NEUTRAL", cost_pct=0.4)
    base.update(kw)
    return DX.manage(**base)


def test_giveback_fuse_macro_rules():
    gb = run(price=102.9, peak=103.0, sl=100.5, giveback=0.4)                       # zirve +3 (>=1R=2): kârın %60'ı kilitli = 101.8 (şandelye 101.77)
    assert "R5_GIVEBACK" in gb["rules"] and abs(gb["sl"] - 101.8) < 1e-6, gb
    assert "R5_GIVEBACK" not in run(price=102.9, peak=103.0, sl=100.5)["rules"], "giveback yalnız DYN_PLUS politikasında"
    assert run(price=101.6, peak=101.9, sl=98.0, giveback=0.4)["rules"].count("R5_GIVEBACK") == 0, "zirve 1R'in altındaysa kâr geri verme kuralı yok"
    fz = run(elapsed_min=50, price=100.1, peak=100.2, fuse=True)                    # t=0.28, p=0.05: hızlı beklenen aday ilerlemedi
    assert "R6_FAILED_BREAKOUT" in fz["rules"] and abs(fz["sl"] - 99.0) < 1e-6
    assert "R6_FAILED_BREAKOUT" not in run(elapsed_min=50, price=100.1, peak=100.2, fuse=False)["rules"]
    assert "R6_FAILED_BREAKOUT" not in run(elapsed_min=20, price=100.1, peak=100.2, fuse=True)["rules"], "erken: sigorta henüz yok"
    assert "R6_FAILED_BREAKOUT" not in run(elapsed_min=50, price=101.0, peak=101.0, fuse=True)["rules"], "ilerleyen aday için sigorta yok"
    ml = run(price=101.0, peak=101.0, macro_level=2)
    assert "R7_MACRO_LOCK" in ml["rules"] and ml["sl"] >= E * 1.005
    assert "R7_MACRO_LOCK" not in run(price=101.0, peak=101.0, macro_level=1)["rules"]
    assert "R7_MACRO_LOCK" not in run(price=99.5, peak=100.0, macro_level=3)["rules"], "zarardaki pozisyona makro kilit uygulanmaz"


def test_ladder_due_once_at_1r():
    assert DX.ladder_due(100.0, 98.0, 101.9, False) == 0.0
    assert abs(DX.ladder_due(100.0, 98.0, 102.0, False) - 1 / 3) < 1e-9
    assert DX.ladder_due(100.0, 98.0, 105.0, True) == 0.0
    assert DX.ladder_due(100.0, 0.0, 105.0, False) == 0.0


def test_exit_plan_structural_stop():
    a = ES.exit_plan(1.5, "CRYPTO", None, None)["sl_pct"]                           # ATR stopu = 1.5*1.3 = 1.95
    s = ES.exit_plan(1.5, "CRYPTO", None, 1.5)["sl_pct"]                            # dip %1.5 aşağıda -> stop dibin hemen altı (1.875)
    assert abs(a - 1.95) < 1e-9 and abs(s - 1.88) < 0.02 and s != a
    assert ES.exit_plan(1.5, "CRYPTO", None, 0.2)["sl_pct"] == a, "dip çok yakın (gürültü): ATR stopu kalır"
    assert ES.exit_plan(1.5, "CRYPTO", None, 6.0)["sl_pct"] == a, "dip çok uzak (fazla risk): ATR stopu kalır"


# ── politika yarışı ─────────────────────────────────────────────────────────────────────────────────
def race(probe=False, tier=3):
    return XP.PolicyRace(E, 4.0, 2.0, 1.0, tier, "NEUTRAL", 120.0, 0.4, probe=probe)


def path(r, prices, step=5.0, ctx=None):
    for i, px in enumerate(prices, 1):
        r.step(px, i * step, ctx or {"atr_pct_now": 1.0, "tape_now": "NEUTRAL"})
    return r


def test_race_same_path_different_policies():
    # yukarı çık (+%3: hedefin %75'i), sonra düş: FIXED stopa kadar iner, DYN kârı kilitler
    up_down = [100.5, 101.0, 102.0, 103.0, 102.0, 101.0, 100.0, 99.0, 98.0, 97.0]
    r = path(race(), up_down)
    res = r.results(97.0)
    assert res["FIXED"]["outcome"] == "SL" and res["FIXED"]["pnl_pct"] < -2.0
    assert res["DYN"]["outcome"] == "LOCK" and res["DYN"]["pnl_pct"] > res["FIXED"]["pnl_pct"], res
    assert res["DYN_PLUS"]["pnl_pct"] > res["FIXED"]["pnl_pct"] and res["DYN_PLUS"]["rung"] is True, "1R'de kademe satışı yapılmalı"
    assert res["TRAIL"]["outcome"] in ("LOCK", "SL") and res["TRAIL"]["pnl_pct"] > res["FIXED"]["pnl_pct"]
    # düz seyirde hepsi aynı (zaman aşımı) ve maliyet düşülür
    flat = path(race(), [100.0] * 30)
    fr = flat.results(100.0)
    assert all(abs(v["pnl_pct"] + 0.4) < 1e-6 for v in fr.values()), fr
    assert flat.done and all(v["outcome"] == "TIMEOUT" for v in fr.values())


def test_race_tp_and_gap_through():
    r = path(race(), [101.0, 103.9, 104.5])
    res = r.results(104.5)
    assert res["FIXED"]["outcome"] == "TP" and abs(res["FIXED"]["pnl_pct"] - (4.5 - 0.4)) < 1e-6
    assert res["DYN"]["outcome"] in ("TP", "LOCK")


def test_race_scale_in_capital_weighted():
    r = race(probe=True)
    assert XP.SCALE_POLICY in r.st
    path(r, [100.0, 100.5, 101.0, 101.5, 102.0, 103.0, 104.5])
    res = r.results(104.5)
    assert res[XP.SCALE_POLICY]["scaled"] is True
    assert res[XP.SCALE_POLICY]["pnl_pct"] < res["DYN_PLUS"]["pnl_pct"], "yarım boyutlu giriş yükselen yolda tam boyuttan az kazanır (sermaye ağırlıklı)"
    bad = race(probe=True)
    path(bad, [100.0, 99.5, 99.0, 98.5, 97.9, 97.0])
    rb = bad.results(97.0)
    assert rb[XP.SCALE_POLICY]["scaled"] is False and rb[XP.SCALE_POLICY]["pnl_pct"] > rb["DYN_PLUS"]["pnl_pct"], "kanıt gelmeyen probe yarım zarar yazar"


def test_race_roundtrip_and_paired_stats():
    r = path(race(), [100.5, 101.0, 102.0])
    r2 = XP.PolicyRace.from_dict(json.loads(json.dumps(r.to_dict())))
    assert r2.results(102.0) == r.results(102.0)
    rows = [{"A": {"pnl_pct": 1.0 + 0.1 * (i % 3)}, "B": {"pnl_pct": 0.5 + 0.1 * (i % 3)}} for i in range(12)]
    st = XP.paired_stats(rows, "A", "B")
    assert st["n"] == 12 and abs(st["mean"] - 0.5) < 1e-9 and st["t"] is None, "fark sabit (varyans 0): t tanımsız"
    rows[0]["A"]["pnl_pct"] += 0.3
    assert XP.paired_stats(rows, "A", "B")["t"] > 5
    assert XP.paired_stats([], "A", "B") == {"n": 0, "mean": None, "t": None}


# ── arena entegrasyonu: yarış + sıralayıcı yarışı otomatik ─────────────────────────────────────────────
def mkarena():
    d = tempfile.mkdtemp()
    a = R.DarwinArenaRotation(data_dir=d)
    a.open_shadow_fn = lambda symbol, **kw: object()
    a.regime_fn = lambda: {"regime": "TRENDING_BULL", "stance": "ATTACK"}
    a.market_open_fn = lambda sym, grp: True
    return a, d


def universe(n=14):
    t = {}
    for i in range(n):
        t[f"C{i}USDT"] = {"symbol": f"C{i}USDT", "market": "CRYPTO", "price": 10.0 + i, "change_pct": 0.5, "is_open": True, "confidence": 90 - i,
                          "volume_ratio": 1.0, "xray_ratio": 1.0, "cmf": 0.0, "rsi_mtf": 50.0, "high": 12 + i, "low": 9 + i}
    return t


def test_arena_runs_policy_race_automatically():
    from services.engine import rank_bridge as RB
    RB.clear()
    a, d = mkarena()
    NOW = 1_800_000_000.0
    res = a.run_cycle(universe(), "ROTATION", NOW)
    n = len(res["picks"])
    assert n and len(a.races) == n and all(k in a.race_meta for k in a.races)
    up = {k: dict(v, price=v["price"] * 1.001) for k, v in universe().items()}
    a.track(up, NOW + 600)
    flat_end = {k: dict(v) for k, v in universe().items()}
    a.track(flat_end, NOW + 7300)                                   # ufuk doldu: yarışlar kendiliğinden sonuçlanır
    assert not a.races and len(a.pol_results) == n
    pt = a.policy_tournament()
    assert pt["n"] == n and set(pt["per_policy"]) >= {"FIXED", "TRAIL", "DYN", "DYN_PLUS"} and pt["open_races"] == 0
    # kalıcılık: yeni örnek aynı sonuçları okur
    b = R.DarwinArenaRotation(data_dir=d)
    assert len(b.pol_results) == n


def test_ranker_race_on_audit():
    """Havuz: rütbe>=2; RS sıralayıcısı kazananları öne alır, router sırası ters -> RS alfa pozitif, ROUTER negatif."""
    a, d = mkarena()
    NOW = 1_800_000_000.0
    rows, ret_up = {}, {}
    for i in range(20):
        sym = f"R{i}USDT"
        # satır: [px,g,tier,phase,c1,c4,c24,rsi,vol,cmf,tape,rs,sq,catalyst,rank_key,micro,composite]
        rows[sym] = [10.0, "CRYPTO", 3, "ACCUMULATION", 0.1, 0.2, 0.3, 50, 1.0, 0.0, "NEUTRAL", float(i), 0.5, True, 100.0 - i, 0.1, 0.5]
    a.cycle_ctx["CYC1"] = {"ts": NOW, "picked": [], "rows": rows}
    ticks = {}
    for i in range(20):
        sym = f"R{i}USDT"
        ticks[sym] = {"symbol": sym, "market": "CRYPTO", "price": 10.0 * (1 + (i - 10) * 0.004), "is_open": True}   # yüksek RS = yüksek getiri
    a.track(ticks, NOW + 7300)
    rep = a.ranker_report()
    assert rep["RS"]["avg_alpha_pct"] > 0 > rep["ROUTER"]["avg_alpha_pct"], rep
    assert rep["RS"]["vs_ROUTER_mean"] > 0 and "RANDOM" in rep and "CATALYST_FIRST" in rep
    # Havuz router'ın puanladığı TÜM sakin varlıklar (canlıda rütbe>=2 dalga başına 0-6 idi -> yarış n=1'de kaldı)
    b, _ = mkarena()
    rows_t1 = {s: [r[0], r[1], 1] + r[3:] for s, r in rows.items()}
    b.cycle_ctx["CYC2"] = {"ts": NOW, "picked": [], "rows": rows_t1}
    b.track(ticks, NOW + 7300)
    assert b.ranker_report()["ROUTER"]["n"] == 1, "tier-1 havuz da yarışa girer"
    # Piyasa kapalıyken (fiyatlar donuk) kıyas yapılmaz
    c, _ = mkarena()
    c.cycle_ctx["CYC3"] = {"ts": NOW, "picked": [], "rows": rows}
    c.track({s: dict(t, price=10.0) for s, t in ticks.items()}, NOW + 7300)
    assert "ROUTER" not in c.ranker_report(), "donuk fiyatla sahte örnek yok"
    # ölçülemeyen alan: sıralayıcı havuzdan dışlanır (uydurma yok)
    keys = R.DarwinArenaRotation._ranker_keys([10.0, "CRYPTO", 3, "X", 0, 0, 0, 50, 1, 0], "C", "S")
    assert keys["ROUTER"] is None and keys["RS"] is None and keys["SQUEEZE"] is None and keys["RANDOM"] is not None


# ── öğrenme yöneticisi ─────────────────────────────────────────────────────────────────────────────
def rows_for(n, diff, noise=0.3):
    out = []
    for i in range(n):
        base = (i % 5 - 2) * 0.2
        out.append({"DYN_PLUS": {"pnl_pct": base + diff + (noise if i % 2 else -noise)}, "DYN": {"pnl_pct": base},
                    "FIXED": {"pnl_pct": base - 0.5}, "TRAIL": {"pnl_pct": base - 0.2}})
    return out


def test_choose_policy_needs_evidence_and_hysteresis():
    now = 10_000_000.0
    new, ev = LG.choose_policy("DYN", rows_for(10, 1.0), now, 0.0)
    assert new is None and "yetersiz" in ev["why"]
    new, ev = LG.choose_policy("DYN", rows_for(60, 0.6), now, 0.0)
    assert new == "DYN_PLUS", ev
    new, ev = LG.choose_policy("DYN", rows_for(60, 0.6), now, now - 3600)
    assert new is None and "histerezis" in ev["why"]
    new, ev = LG.choose_policy("DYN", rows_for(60, 0.01), now, 0.0)
    assert new is None and "anlamlı biçimde" in ev["why"], "etki büyüklüğü eşiğin altında: değişmez"
    new, ev = LG.choose_policy("DYN_PLUS", rows_for(60, -0.5), now, 0.0)
    assert new in ("DYN", "FIXED", "TRAIL"), "mevcut politika anlamlı kötüyse en iyi alternatife geçer"


def test_tune_accel_scale_direction_and_bounds():
    def picks(hi_net, lo_net, n=30):
        out = []
        for i in range(n):
            out.append({"group": "CRYPTO", "learn": True, "net_pct": lo_net + (0.3 if i % 2 else -0.3), "ctx": {"chg_1h": 0.2, "chg_4h": 0.5}})
            out.append({"group": "CRYPTO", "learn": True, "net_pct": hi_net + (0.3 if i % 2 else -0.3), "ctx": {"chg_1h": 2.0, "chg_4h": 4.0}})
        return out
    new, ev = LG.tune_accel_scale(1.0, picks(-0.8, 0.4))
    assert new == 0.95 and "sıkılaşır" in ev["why"]
    new, ev = LG.tune_accel_scale(1.0, picks(0.9, 0.0))
    assert new == 1.05 and "gevşer" in ev["why"]
    assert LG.tune_accel_scale(1.0, picks(0.1, 0.1))[0] is None
    assert LG.tune_accel_scale(0.6, picks(-0.8, 0.4))[0] is None, "alt sınırda daha fazla sıkılaşmaz"
    assert LG.tune_accel_scale(1.0, picks(-0.8, 0.4, n=5))[0] is None, "yetersiz kanıt"


def test_tune_rs_weight():
    good = {"RS": {"n": 40, "vs_ROUTER_mean": 0.3, "vs_ROUTER_t": 2.6}}
    new, ev, last = LG.tune_rs_weight(1.0, good, 0)
    assert new == 1.1 and last == 40
    assert LG.tune_rs_weight(1.1, good, 35)[0] is None, "yeni denetim az: tekrar ayarlanmaz"
    bad = {"RS": {"n": 40, "vs_ROUTER_mean": -0.3, "vs_ROUTER_t": -2.6}}
    assert LG.tune_rs_weight(1.0, bad, 0)[0] == 0.9
    assert LG.tune_rs_weight(2.0, good, 0)[0] is None, "üst sınır"
    assert LG.tune_rs_weight(1.0, {"RS": {"n": 10, "vs_ROUTER_mean": 1.0, "vs_ROUTER_t": 5.0}}, 0)[0] is None


def test_learned_params_bounds_and_consumers():
    tmp_params({"accel_scale": 0.8, "rs_weight": 2.0, "live_policy": "DYN"})
    assert LP.get("accel_scale", 1.0) == 0.8 and LP.get("live_policy", "DYN_PLUS") == "DYN"
    # tüketiciler: ivme limiti ölçeklenir (kripto 4s limiti 5.0 -> 4.0), rs puanı ağırlıkla ölçeklenir
    assert FR.accel_reasons(0.0, 4.5, 0.0, "CRYPTO") != [] and FR.accel_reasons(0.0, 3.9, 0.0, "CRYPTO") == []
    assert ES.rs_points(1.0) == 3.0
    tmp_params({"accel_scale": 99, "rs_weight": -5, "live_policy": "BOGUS"})
    assert LP.get("accel_scale", 1.0) == 1.4 and LP.get("rs_weight", 1.0) == 0.25, "sınır dışı değerler kırpılır"
    assert LP.get("live_policy", "DYN_PLUS") == "DYN_PLUS", "geçersiz seçim varsayılana döner"
    tmp_params(None)
    assert LP.get("accel_scale", 1.0) == 1.0 and FR.accel_reasons(0.0, 4.9, 0.0, "CRYPTO") == [], "dosya yok: eski davranış"


def test_governor_run_once_autonomous_end_to_end():
    _old_pin, LG.PINNED_LIVE_POLICY = LG.PINNED_LIVE_POLICY, None      # 27 Eki: bu test yönetici seçimini sınar; sabitleme ayrı testte
    try:
        _governor_run_once_body()
    finally:
        LG.PINNED_LIVE_POLICY = _old_pin


def test_governor_pinned_live_policy():
    """27 Eki: sabitlenmiş canlı politika (DYN_PLUS) FIXED'e çevrilemez; yarış kanıtı yalnız raporlanır, sabite geri getirilir."""
    assert LG.PINNED_LIVE_POLICY == "DYN_PLUS"
    assert LG.pinned_policy_action("FIXED", "DYN_PLUS") == "DYN_PLUS", "26 Eki olayı: FIXED'e düşmüşse sabite geri getirilir"
    assert LG.pinned_policy_action("DYN_PLUS", "DYN_PLUS") is None, "zaten sabitse işlem yok"
    assert LG.pinned_policy_action("FIXED", None) is None, "sabitleme kapalıysa yönetici serbest"
    assert LG.pinned_policy_action("FIXED", "BOGUS") is None, "geçersiz politika adı uygulanmaz"
    p = tmp_params({"live_policy": "FIXED"})
    a, d = mkarena()
    now = 21_000_000.0
    # FIXED, DYN_PLUS'tan 'anlamlı' iyi görünse bile (26 Eki durumu) yönetici onu seçmez
    a.pol_results = [{"id": f"z{i}", "group": "CRYPTO", "tier": 3, "probe": False, "ts": now, "res": r} for i, r in enumerate(rows_for(60, -0.6))]
    a.state["last_cycle_ts"] = now - 100
    g = LG.LearningGovernor(path=p)
    g.state["params"]["live_policy"] = "FIXED"
    out = g.run_once(a, tick_source=lambda: {}, now=now)
    assert out["decisions"] == ["live_policy FIXED->DYN_PLUS"], out
    assert g.state["params"]["live_policy"] == "DYN_PLUS"
    out = g.run_once(a, tick_source=lambda: {}, now=now + 700)
    assert "live_policy" not in " ".join(out["decisions"]), "sabitken tekrar değişmez"
    assert g.state["verdicts"]["policy"]["pinned"] == "DYN_PLUS"


def _governor_run_once_body():
    p = tmp_params(None)
    a, d = mkarena()
    now = 20_000_000.0
    a.pol_results = [{"id": f"x{i}", "group": "CRYPTO", "tier": 3, "probe": False, "ts": now - 10, "res": r} for i, r in enumerate(rows_for(60, 0.6))]
    a.state["last_cycle_ts"] = now - 100
    g = LG.LearningGovernor(path=p)
    out = g.run_once(a, tick_source=lambda: {}, now=now)
    saved = json.load(open(p, encoding="utf-8"))
    assert "live_policy" not in saved["params"], "varsayılan DYN_PLUS'ı geçen politika yok: parametre yazılmaz (varsayılan korunur)"
    # kayıtlar ve sağlık yazılır
    assert saved["runs"] == 1 and saved["health"] and "policy" in saved["verdicts"] and isinstance(out["decisions"], list)
    # güçlü kanıt: DYN_PLUS'tan anlamlı iyi bir politika varsa kararı kanıtıyla geçmişe yazar ve parametreyi ÖĞRENİLMİŞ okuyucuya iletir
    g.state["params"]["live_policy"] = "DYN"
    a.pol_results = [{"id": f"y{i}", "group": "CRYPTO", "tier": 3, "probe": False, "ts": now, "res": r} for i, r in enumerate(rows_for(60, 0.6))]
    out = g.run_once(a, tick_source=lambda: {}, now=now + 1)
    assert out["decisions"] == ["live_policy DYN->DYN_PLUS"], out
    assert g.state["history"][-1]["param"] == "live_policy" and g.state["history"][-1]["evidence"]["candidates"]
    LP.set_path(p)
    assert LP.get("live_policy", "X") == "DYN_PLUS"
    out = g.run_once(a, tick_source=lambda: {}, now=now + 2)
    assert out["decisions"] == [], "histerezis: hemen tekrar değişmez"


def test_governor_self_audit_flags_broken_pipeline():
    p = tmp_params(None)
    a, d = mkarena()
    now = 30_000_000.0
    a.state["last_cycle_ts"] = now - 5 * 3600
    a.cycle_ctx["OLD"] = {"ts": now - 8 * 3600, "picked": [], "rows": {}}
    a.race_meta["Z"] = {"sym": "Z", "t0": now - 6 * 3600}
    ticks = {f"C{i}USDT": {"symbol": f"C{i}USDT", "market": "CRYPTO", "price": 1.0} for i in range(10)}      # mtf yok
    g = LG.LearningGovernor(path=p)
    h = {x["name"]: x for x in g.health(a, lambda: ticks, now)}
    assert h["tick_mtf_coverage"]["ok"] is False and h["arena_cycle_recent"]["ok"] is False
    assert h["audit_not_stuck"]["ok"] is False and h["races_not_stuck"]["ok"] is False
    ok_ticks = {k: dict(v, mtf={"chg_4h": 0.1}) for k, v in ticks.items()}
    assert {x["name"]: x for x in g.health(a, lambda: ok_ticks, now)}["tick_mtf_coverage"]["ok"] is True


def test_probe_verdict_requires_evidence():
    v = LG.probe_verdict({"probe_vs_main": {"probe": {"n": 5, "avg_net_pct": 1.0}, "main": {"n": 5, "avg_net_pct": 0.0}}}, {})
    assert v["probe_ok"] is None and v["scale_in_adopt"] is False
    v = LG.probe_verdict({"probe_vs_main": {"probe": {"n": 40, "avg_net_pct": 0.2}, "main": {"n": 40, "avg_net_pct": 0.3}}},
                         {"probe_scale_in": {"n": 40, "mean": 0.2, "t": 2.5}})
    assert v["probe_ok"] is True and v["scale_in_adopt"] is True


# ── fırsat-maliyeti rotasyonu ─────────────────────────────────────────────────────────────────────────
def test_stall_rotation_zero_loss_doctrine():
    from services.risk_engine.rotation_engine import rotation_engine as RE
    P = types.SimpleNamespace
    stalled_flat = P(symbol="OLD1", dx_t=0.7, dx_p=0.05, unrealized_pnl_pct=0.1)
    stalled_loss = P(symbol="OLD2", dx_t=0.8, dx_p=0.0, unrealized_pnl_pct=-0.5)
    working = P(symbol="OLD3", dx_t=0.7, dx_p=0.6, unrealized_pnl_pct=2.0)
    fresh = {"tier": 3, "podium_eligible": True, "tape_block": False, "catalyst": True}
    r = RE.evaluate_stall_rotation("NEW", fresh, [stalled_flat, stalled_loss, working])
    assert r["rotate"] and r["target_to_close"] == "OLD1", "yalnız kârda/başabaş durağan pozisyon kapatılır"
    assert not RE.evaluate_stall_rotation("NEW", fresh, [stalled_loss, working])["rotate"], "zararla rotasyon yasak"
    for bad in ({"tier": 2}, {**fresh, "tape_block": True}, {**fresh, "catalyst": False}, {**fresh, "podium_eligible": False}, None):
        assert not RE.evaluate_stall_rotation("NEW", bad, [stalled_flat])["rotate"]


# ── canlı pozisyon: kademe + fitil ──────────────────────────────────────────────────────────────────
def test_live_ladder_and_policy_switch():
    from datetime import datetime, timezone, timedelta
    from types import SimpleNamespace as NS
    os.chdir(ROOT)
    import services.market_feed.live_stream as LS
    tmp_params(None)
    op = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
    pos = LS.ActivePosition(id="P2", symbol="ABCUSDT", market="CRYPTO", side="BUY", entry_price=100.0, current_price=100.0, quantity=10.0,
                            nominal_value=1000.0, target_profit_price=104.0, stop_loss_price=98.0, break_even_trigger_price=102.0,
                            highest_price_seen=102.2, opened_at=op, atr_value=1.0)
    calls = []

    def fake_partial(pos_id, ratio=0.5):
        calls.append(ratio)
        pos.quantity = round(pos.quantity * (1 - ratio), 4)
        pos.partial_profit_taken = True
        pos._is_partial_locked = True
    fake = NS(market_prices={"ABCUSDT": {"price": 102.2, "atr_pct": 1.0}}, _take_partial_profit=fake_partial)
    # TP1 kuralı (hedefte %80 sat, %20 koş) etkinken +1R kademesi ÇALIŞMAZ: TP1'den önce 1/3 satıp kuralı bozmasın.
    LS.LiveTradeManager._dynamic_exit_step(fake, pos, 102.2, "ABCUSDT")
    assert calls == [] and not getattr(pos, "dx_rung", False), "TP1 kuralı varken +1R kademesi çalışmamalı"
    # TP1 kapalıysa (TP1_FRAC = 0) eski +1R kademesi aynen çalışır
    _tp1 = LS.TP1_FRAC
    LS.TP1_FRAC = 0.0
    try:
        pos.dx_last_ts = 0; pos.dx_rung_try_ts = 0
        LS.LiveTradeManager._dynamic_exit_step(fake, pos, 102.2, "ABCUSDT")
    finally:
        LS.TP1_FRAC = _tp1
    assert calls == [1 / 3] and pos.dx_rung is True and pos.partial_profit_taken is False and pos._is_partial_locked is False
    pos.dx_last_ts = 0; pos.dx_rung_try_ts = 0
    LS.TP1_FRAC = 0.0
    try:
        LS.LiveTradeManager._dynamic_exit_step(fake, pos, 102.2, "ABCUSDT")
    finally:
        LS.TP1_FRAC = _tp1
    assert calls == [1 / 3], "kademe bir kez uygulanır"
    assert pos.dx_p is not None and pos.dx_t is not None
    # politika FIXED seçilirse dinamik adım hiç çalışmaz
    tmp_params({"live_policy": "FIXED"})
    pos2 = LS.ActivePosition(id="P3", symbol="ABCUSDT", market="CRYPTO", side="BUY", entry_price=100.0, current_price=100.0, quantity=10.0,
                             nominal_value=1000.0, target_profit_price=104.0, stop_loss_price=98.0, break_even_trigger_price=102.0,
                             highest_price_seen=103.0, opened_at=op, atr_value=1.0)
    LS.LiveTradeManager._dynamic_exit_step(fake, pos2, 103.0, "ABCUSDT")
    assert pos2.stop_loss_price == 98.0 and not getattr(pos2, "dx_n", 0)
    tmp_params({"live_policy": "DYN"})                              # DYN: kademe/R5-R7 yok ama R1-R4 çalışır
    LS.LiveTradeManager._dynamic_exit_step(fake, pos2, 103.0, "ABCUSDT")
    assert pos2.stop_loss_price > 98.0 and not getattr(pos2, "dx_rung", False)
    tmp_params(None)


def test_evolution_heartbeat_keeps_darwin_alive_without_side_effects():
    """Darwin evrim motoru olaya bağlıydı; kalp atışı süre koşulunu kendisi kontrol eder. Motor yüklü değilse içe aktarma YAPMAZ (yan etki yok)."""
    p = tmp_params(None)
    g = LG.LearningGovernor(path=p)
    sys.modules.pop("services.engine.darwin_evolution_engine", None)
    hb = g.evolution_heartbeat(now=1000.0)
    assert hb["engine"] is False and hb["triggered"] is False
    assert "services.engine.darwin_evolution_engine" not in sys.modules, "kalp atışı motoru kendisi yüklememeli"
    calls = []
    fake = types.SimpleNamespace(state={"last_analysis_timestamp": 1000.0, "generation": 7},
                                 check_and_trigger_evolution_if_needed=lambda: (calls.append(1) or True))
    mod = types.ModuleType("services.engine.darwin_evolution_engine"); mod.darwin_evolution_engine = fake
    sys.modules["services.engine.darwin_evolution_engine"] = mod
    try:
        hb = g.evolution_heartbeat(now=2000.0)
        assert hb["engine"] and hb["triggered"] is True and calls == [1] and hb["generation"] == 7
        a, d = mkarena()
        h = {x["name"]: x for x in g.health(a, None, 1000.0 + 4 * 3600)}
        assert h["darwin_evolution_recent"]["ok"] is False, "3 saatten eski sentez = bozulma"
        h = {x["name"]: x for x in g.health(a, None, 1000.0 + 1 * 3600)}
        assert h["darwin_evolution_recent"]["ok"] is True
        fake.check_and_trigger_evolution_if_needed = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        assert "error" in g.evolution_heartbeat(now=3000.0), "motor hatası yöneticiyi çökertmez"
    finally:
        del sys.modules["services.engine.darwin_evolution_engine"]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
