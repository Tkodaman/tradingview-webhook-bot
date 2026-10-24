"""Darwin Arena Rotasyonu testleri (düz assert): python tests/test_arena_rotation.py"""
import json, logging, os, sys, tempfile, time, types
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
m = types.ModuleType("core.logger"); m.logger = logging.getLogger("t"); sys.modules["core.logger"] = m

from services.engine import darwin_arena_rotation as R

TRT = timezone(timedelta(hours=3))
NOW = 1_800_000_000.0


def mk(sym, market, price=100.0, **kw):
    d = {"symbol": sym, "market": market, "price": price, "change_pct": 1.0, "is_open": True,
         "confidence": 60.0, "volume_ratio": 1.0, "xray_ratio": 1.0, "cmf": 0.0, "rsi_mtf": 55.0,
         "high": price * 1.02, "low": price * 0.98}
    d.update(kw)
    return d


def universe(n_c=12, n_n=8, n_b=5, boost=True):
    t = {}
    for i in range(n_c):
        t[f"C{i}USDT"] = mk(f"C{i}USDT", "CRYPTO", 10 + i, confidence=90 - i * 2 if boost else 60)
    for i in range(n_n):
        t[f"N{i}"] = mk(f"N{i}", "NASDAQ", 50 + i, confidence=90 - i * 2)
    for i in range(n_b):
        t[f"B{i}.IS"] = mk(f"B{i}.IS", "BIST", 20 + i, confidence=90 - i * 2)
    return t


def fresh():
    d = tempfile.mkdtemp()
    a = R.DarwinArenaRotation(data_dir=d)
    a.calls = []
    def shadow(symbol, **kw):
        a.calls.append((symbol, kw)); return object()
    a.open_shadow_fn = shadow
    a.regime_fn = lambda: {"regime": "TRENDING_BULL", "stance": "ATTACK"}
    a.market_open_fn = lambda sym, grp: True
    return a, d


def test_slot_kinds():
    def at(h, mi): return datetime(2026, 10, 14, h, mi, tzinfo=TRT).timestamp()
    assert R.DarwinArenaRotation.slot_for(at(10, 0))["kind"] == "ROTATION"
    assert R.DarwinArenaRotation.slot_for(at(10, 29))["kind"] == "ROTATION"
    assert R.DarwinArenaRotation.slot_for(at(10, 30))["kind"] == "EXTRA"
    assert R.DarwinArenaRotation.slot_for(at(11, 0))["kind"] == "EXTRA"
    s = R.DarwinArenaRotation.slot_for(at(10, 5))
    assert datetime.fromtimestamp(s["next_ts"], TRT).strftime("%H:%M") == "10:30"
    s = R.DarwinArenaRotation.slot_for(at(23, 45))
    assert datetime.fromtimestamp(s["next_ts"], TRT).strftime("%H:%M") == "00:00"


def test_rotation_quota_4_4_2():
    a, _ = fresh()
    res = a.run_cycle(universe(), "ROTATION", NOW)
    g = lambda x: sum(1 for p in res["picks"] if p["group"] == x)
    assert (g("CRYPTO"), g("NASDAQ"), g("BIST")) == (4, 4, 2), res["quota"]
    assert len(res["picks"]) <= R.TOTAL_MAX
    top = [p["symbol"] for p in res["picks"] if p["group"] == "CRYPTO"]
    assert set(top) == {"C0USDT", "C1USDT", "C2USDT", "C3USDT"}
    # gölge arenaya DARWIN gerekçesi + kota bypass ile girdi, long
    assert len(a.calls) == 10
    for sym, kw in a.calls:
        assert "DARWIN" in kw["reason"].upper() and kw["bypass_quota"] is True and kw["side"] == "BUY"
        assert kw["tp_pct"] > kw["sl_pct"] > 0


def test_extra_wave_takes_next_not_duplicates():
    a, _ = fresh()
    u = universe()
    a.run_cycle(u, "ROTATION", NOW)
    r2 = a.run_cycle(u, "EXTRA", NOW + 1800)
    syms1 = {p["symbol"] for p in a.open_picks if p["kind"] == "ROTATION"}
    syms2 = {p["symbol"] for p in r2["picks"]}
    assert syms2 and not (syms1 & syms2), "ekstra dalga 'diğer' varlıkları almalı"
    # Elit çekirdek ("sıradaki 4/4/2") AYNEN; üstüne EK keşif slotları (explore=True, rütbe 5+) gelir
    elite2 = [p for p in r2["picks"] if not p["explore"]]
    assert {p["symbol"] for p in elite2 if p["group"] == "CRYPTO"} == {"C4USDT", "C5USDT", "C6USDT", "C7USDT"}
    assert len(elite2) == 10
    assert {p["symbol"] for p in r2["picks"] if p["group"] == "CRYPTO" and p["explore"]} == {"C8USDT", "C9USDT", "C10USDT", "C11USDT"}
    assert len(a.open_picks) == 10 + len(r2["picks"])
    assert all(p["rank"] <= 4 for p in a.open_picks if not p["explore"])


def test_closed_and_stale_excluded():
    a, _ = fresh()
    u = universe()
    u["C0USDT"]["is_open"] = False
    u["C1USDT"]["last_updated_ts"] = time.time() - 5000
    ranked = a.rank_assets({k: dict(v, last_updated_ts=v.get("last_updated_ts")) for k, v in u.items()})
    syms = [r["symbol"] for r in ranked["CRYPTO"]]
    assert "C0USDT" not in syms
    # bayat kontrolü gerçek saate bağlı: ts çok eski -> dışlanır
    assert "C1USDT" not in syms


def test_indices_and_group_session_excluded():
    a, _ = fresh()
    u = universe()
    u["VIX"] = mk("VIX", "NASDAQ", 16.8, confidence=99)
    u["XU100"] = mk("XU100", "BIST", 12000, confidence=99)
    r = a.rank_assets(u)
    assert all(x["symbol"] not in ("VIX", "XU100") for g in r.values() for x in g)
    seen = []
    a.market_open_fn = lambda sym, grp: (seen.append((sym, grp)) or grp != "BIST")   # BIST kapalı
    r = a.rank_assets(u)
    assert r["BIST"] == [] and r["CRYPTO"] and r["NASDAQ"]
    assert ("B0.IS", "BIST") in seen, "seans kontrolü tick'in grubuyla yapılmalı"


def test_bist_code_without_suffix_asks_validator_with_is():
    a, _ = fresh()
    a.market_open_fn = None
    mod = types.ModuleType("services.risk_engine.market_hours")
    asked = []
    mod.market_hours_validator = types.SimpleNamespace(is_market_open=lambda q: (asked.append(q) or (False, "", {})))
    sys.modules["services.risk_engine.market_hours"], old = mod, sys.modules.get("services.risk_engine.market_hours")
    try:
        assert a._is_open("TTKOM", "BIST") is False and asked == ["TTKOM.IS"]
        assert a._is_open("AAPL", "NASDAQ") is False and asked[-1] == "AAPL"
    finally:
        if old is not None:
            sys.modules["services.risk_engine.market_hours"] = old
        else:
            del sys.modules["services.risk_engine.market_hours"]


def test_levels_dynamic_and_rr():
    a, _ = fresh()
    calm = a.compute_levels(mk("AAA", "NASDAQ", 100, high=100.5, low=99.5), "NASDAQ")
    wild = a.compute_levels(mk("BBBUSDT", "CRYPTO", 100, high=110, low=92), "CRYPTO")
    assert wild["sl_pct"] > calm["sl_pct"], (wild, calm)
    for lv in (calm, wild):
        assert lv["tp_pct"] >= lv["sl_pct"] * 1.2
        assert lv["trail_pct"] > 0 and lv["trail_arm_pct"] > 0
    pinned = a.compute_levels(mk("CCCUSDT", "CRYPTO", 100, hedef_pct=6.0, atr_pct=1.0), "CRYPTO")
    assert pinned["tp_pct"] >= 4.0


def _one(a, sym="X1USDT", market="CRYPTO"):
    u = {sym: mk(sym, market, 100.0, confidence=95)}
    for i in range(6):
        u[f"F{i}USDT"] = mk(f"F{i}USDT", market, 10.0, confidence=1)
    res = a.run_cycle(u, "EXTRA", NOW)
    p = [x for x in a.open_picks if x["symbol"] == sym][0]
    return u, p


def test_tp_sl_trailing_timeout_alpha():
    a, _ = fresh()
    u, p = _one(a)
    up = {k: dict(v) for k, v in u.items()}
    up["X1USDT"]["price"] = 100 * (1 + p["tp_pct"] / 100 + 0.01)
    done = a.track(up, NOW + 600)
    assert done and done[0]["outcome"] == "TP" and done[0]["win"]
    assert done[0]["alpha_pct"] is not None and done[0]["alpha_pct"] > 0   # evren yatay, seçim yükseldi

    a, _ = fresh()
    u, p = _one(a)
    dn = {k: dict(v) for k, v in u.items()}
    dn["X1USDT"]["price"] = 100 * (1 - p["sl_pct"] / 100 - 0.01)
    done = a.track(dn, NOW + 600)
    assert done[0]["outcome"] == "SL" and not done[0]["win"]
    assert "X1USDT" in a.state["reentry"], "kaybeden sembol soğumaya girmeli"

    a, _ = fresh()                                    # iz sürücü: kurulum -> zirveden geri çekilme
    u, p = _one(a)
    arm = dict(u); arm["X1USDT"] = dict(u["X1USDT"], price=100 * (1 + p["trail_arm_pct"] / 100 + 0.002))
    a.track(arm, NOW + 300)
    assert a.open_picks and a.open_picks[0]["stop_pct"] > 0, "iz sürücü stopu kâr bölgesine çıkmalı"
    back = dict(u); back["X1USDT"] = dict(u["X1USDT"], price=100 * (1 + a.open_picks[0]["stop_pct"] / 100 - 0.0005))
    done = a.track(back, NOW + 400)
    assert done and done[0]["outcome"] == "TRAIL_STOP" and done[0]["pnl_pct"] > 0

    a, _ = fresh()                                    # zaman aşımı 120 dk
    u, p = _one(a)
    flat = dict(u); flat["X1USDT"] = dict(u["X1USDT"], price=100.05)
    assert not a.track(flat, NOW + 7000)
    done = a.track(flat, NOW + 7300)
    assert done and done[0]["outcome"] == "TIMEOUT"

    a, _ = fresh()                                    # fiyat hiç gelmezse öğrenmeye katılmaz
    u, p = _one(a)
    done = a.track({}, NOW + 7200 + 1900)
    assert done and done[0]["outcome"] == "NO_DATA" and done[0]["learn"] is False


def test_closed_picks_survive_trim_in_append_only_log():
    """Bellek/JSON kapanan listesi CLOSED_KEEP'te kırpılır; salt-ekleme jsonl hiçbir kaydı kaybetmez (23 Eki: 13–20 Eki arena kayıtları kırpmayla silinmişti)."""
    keep = R.CLOSED_KEEP
    R.CLOSED_KEEP = 1
    try:
        a, d = fresh()
        u, p = _one(a)
        a.open_picks.append(dict(p, id=p["id"] + "-B"))
        up = {s: dict(v) for s, v in u.items()}
        up["X1USDT"]["price"] = 100 * (1 + p["tp_pct"] / 100 + 0.01)
        assert len(a.track(up, NOW + 600)) == 2
        assert len(a.closed_picks) == 1
        with open(os.path.join(d, "darwin_arena_closed.jsonl"), encoding="utf-8") as fh:
            rows = [json.loads(x) for x in fh]
        assert len(rows) == 2 and all(r["outcome"] == "TP" and r["symbol"] == "X1USDT" for r in rows)
    finally:
        R.CLOSED_KEEP = keep


def test_path_log_tick_age_and_sl_gap_cap():
    """mfe_5/15/30 + t_mfe/t_mae + giriş tik yaşı kaydı; SL dolumu stop - SL_GAP_CAP_PCT ile sınırlı, ham boşluk saklanır."""
    a, _ = fresh()
    u, p = _one(a)
    assert "tick_age_s" in p
    up = {k: dict(v) for k, v in u.items()}
    up["X1USDT"]["price"] = 100.3
    assert not a.track(up, NOW + 120)
    q = a.open_picks[0]
    assert q["mfe_5"] == 0.3 and q["mfe_15"] == 0.3 and q["mfe_30"] == 0.3 and q["t_mfe_min"] == 2.0
    # N. dakikadaki çıkış vekili: 10. dakikada fiyat geri düşer -> pnl_5 dondu (+0,3), pnl_15/30 son gözlem (-0,2), mae_15 en kötü
    mid = {k: dict(v) for k, v in u.items()}
    mid["X1USDT"]["price"] = 99.8
    assert not a.track(mid, NOW + 600)
    q = a.open_picks[0]
    assert q["pnl_5"] == 0.3 and q["pnl_15"] == -0.2 and q["pnl_30"] == -0.2 and q["mae_5"] == 0.3 and q["mae_15"] == -0.2, q
    assert q["pnl_t_5"] == 2.0 and q["pnl_t_15"] == 10.0, q                 # gözlemin dakikası saklanır
    late = {k: dict(v) for k, v in u.items()}
    late["X1USDT"]["price"] = 100.5
    assert not a.track(late, NOW + 1200)                                  # 20. dk: pnl_15 donar, pnl_30 güncellenir
    q = a.open_picks[0]
    assert q["pnl_15"] == -0.2 and q["pnl_30"] == 0.5, q
    dn = {k: dict(v) for k, v in u.items()}
    dn["X1USDT"]["price"] = 100 * (1 - p["sl_pct"] / 100 - 0.10)      # stoptan %10 aşağı: tek tik boşluğu
    done = a.track(dn, NOW + 600)
    assert done and done[0]["outcome"] == "SL" and done[0].get("gap_raw_pct") is not None
    assert done[0]["pnl_pct"] >= round(-p["sl_pct"] - R.SL_GAP_CAP_PCT, 3) - 1e-6 and done[0]["gap_raw_pct"] < done[0]["pnl_pct"]


def test_evolution_gate_blocks_noise_and_counter_survives_trim():
    """Kanıt kapısı: rastgele (sonuçla ilgisiz) özellik gen oynatmaz; tek güne sıkışan güçlü kanıt da oynatmaz; sayaç kırpmadan etkilenmez."""
    import random
    rng = random.Random(7)
    a, _ = fresh()
    rows = [_fake_closed(i, vol_comp=rng.random() * 10, net=rng.choice([1.5, -1.0])) for i in range(40)]
    a.closed_picks = rows
    a.evolve()
    assert a.get_genes()["vol_weight_mult"] == 1.0, "gürültü kanıt sayılmamalı"
    b, _ = fresh()                                     # güçlü ama TEK gün: kapı >=3 gün ister
    b.closed_picks = [dict(_fake_closed(i, i % 10, 1.5 if i % 10 >= 5 else -1.0), opened_ts=NOW + i) for i in range(40)]
    b.evolve()
    assert b.get_genes()["vol_weight_mult"] == 1.0, "tek günlük kanıt gen oynatmamalı"
    c, _ = fresh()                                     # sayaç: kırpılmış listede de yeni kapanış sayılır (eski sayaç 230-270<8 ile donmuştu)
    c.state["last_evolved_closed_n"] = 270
    c.closed_picks = [_fake_closed(i, i % 10, 1.5 if i % 10 >= 5 else -1.0) for i in range(40)]
    assert c._maybe_evolve() is not None and c.state["last_evolved_ts"] > 0
    assert c._maybe_evolve() is None, "yeni kapanış yokken tekrar evrim olmamalı"
    d_, dd = fresh()                                   # öğrenilmiş ağırlık kapısı: tek günlük/az kümeli geçmiş boş doküman yazar
    d_.closed_picks = [dict(_fake_closed(i, 0, -1.0), alpha_pct=-1.0, ) for i in range(40)]
    assert d_._export_learned_weights(NOW + 7300)
    doc = json.load(open(os.path.join(dd, "darwin_learned_weights.json"), encoding="utf-8"))
    assert doc["proven_winners"] == {} and doc["penalized_symbols"] == {}


def test_sl_wick_watch_measures_recovery_after_stop():
    """SL sonrası 2 sa izlenir: girişe dönen mi (fitil), yoksa aşağı mı gitti; ölçüm uydurulmaz."""
    a, _ = fresh()
    u, p = _one(a)
    dn = {k: dict(v) for k, v in u.items()}
    dn["X1USDT"]["price"] = 100 * (1 - p["sl_pct"] / 100 - 0.01)
    done = a.track(dn, NOW + 600)
    assert done[0]["outcome"] == "SL" and len(a.state["wick_watch"]) == 1
    exit_px = dn["X1USDT"]["price"]
    back = {k: dict(v) for k, v in u.items()}
    back["X1USDT"]["price"] = 100.5                                   # girişin üstüne döndü (fitil)
    a.track(back, NOW + 1500)
    assert not a.state.get("wick_done"), "2 sa dolmadan sonuçlanmaz"
    end = {k: dict(v) for k, v in u.items()}
    end["X1USDT"]["price"] = exit_px * 1.001
    a.track(end, NOW + 600 + R.WICK_WATCH_S + 5)
    w = a.state["wick_done"][0]
    assert w["recovered_entry"] and w["up_d"] and not w["down_d"] and not a.state["wick_watch"], w
    rep = a.wick_report()["groups"]["CRYPTO"]
    assert rep["n"] == 1 and rep["recovered_entry_pct"] == 100.0 and rep["evidence"].startswith("yetersiz")
    assert "sl_wick" in a.accuracy_report()
    # veri hiç gelmezse ölçüm üretilmez; iz sürücü (kâr) çıkışları izlenmez
    b, _ = fresh()
    u2, p2 = _one(b)
    dn2 = {k: dict(v) for k, v in u2.items()}; dn2["X1USDT"]["price"] = 100 * (1 - p2["sl_pct"] / 100 - 0.01)
    b.track(dn2, NOW + 600)
    b.track({}, NOW + 600 + R.WICK_WATCH_S + 4000)
    assert not b.state.get("wick_done") and not b.state["wick_watch"]
    c, _ = fresh()
    u3, p3 = _one(c)
    arm = dict(u3); arm["X1USDT"] = dict(u3["X1USDT"], price=100 * (1 + p3["trail_arm_pct"] / 100 + 0.002))
    c.track(arm, NOW + 300)
    back3 = dict(u3); back3["X1USDT"] = dict(u3["X1USDT"], price=100 * (1 + c.open_picks[0]["stop_pct"] / 100 - 0.0005))
    assert c.track(back3, NOW + 400)[0]["outcome"] == "TRAIL_STOP" and not c.state.get("wick_watch")


def _fake_closed(i, vol_comp, net):
    # 40 satır = 40 farklı sembol, 4 gün (kanıt kapısı: >=30 küme, >=3 gün); closed_ts sıralı
    return {"id": f"p{i}", "symbol": f"S{i}USDT", "opened_ts": NOW + (i % 4) * 86400.0 + i, "closed_ts": NOW + 7200.0 + i, "group": "CRYPTO", "rank": 1 + i % 4, "kind": "EXTRA", "win": net > 0, "learn": True,
            "net_pct": net, "alpha_pct": net, "components": {"vol": vol_comp, "xr": 0.0, "cmf": 0.0, "fomo": 0.0, "defier": 0.0},
            "signals": {"oscillator": 0.0}}


def test_evolution_moves_genes_with_evidence_only():
    a, d = fresh()
    a.closed_picks = [_fake_closed(i, vol_comp=(i % 10), net=(1.5 if i % 10 >= 5 else -1.0)) for i in range(40)]
    before = a.get_genes()["vol_weight_mult"]
    r = a.evolve()
    after = a.get_genes()["vol_weight_mult"]
    assert after > before, (before, after, r)
    assert a.get_genes()["xr_weight_mult"] == 1.0, "kanıtsız gen oynamamalı"
    g = json.load(open(os.path.join(d, "darwin_genetics.json")))
    assert g["vol_weight_mult"] == after and g["total_arena_rounds"] == 1

    a2, _ = fresh()                                    # ters kanıt: hacim kaybettiriyor -> gen düşer
    a2.closed_picks = [_fake_closed(i, vol_comp=(i % 10), net=(-1.0 if i % 10 >= 5 else 1.5)) for i in range(40)]
    a2.evolve()
    assert a2.get_genes()["vol_weight_mult"] < 1.0

    a3, _ = fresh()                                    # gen sınırları
    for _ in range(200):
        a3.closed_picks = [_fake_closed(i, i % 10, 1.5 if i % 10 >= 5 else -1) for i in range(40)]
        a3.evolve()
    assert a3.get_genes()["vol_weight_mult"] <= R.GENE_MAX


def test_throttle_and_defense():
    a, _ = fresh()
    a.closed_picks = [dict(_fake_closed(i, 0, -1.0), group="NASDAQ") for i in range(12)]
    q = a._wave_quota("EXTRA")
    assert q["NASDAQ"] == 2 and q["CRYPTO"] == 4
    assert a._wave_quota("ROTATION")["NASDAQ"] == 4, "rotasyon kısılmaz"
    a.regime_fn = lambda: {"regime": "PANIC_CRASH", "stance": "DEFENSE"}
    assert a._wave_quota("EXTRA")["CRYPTO"] == 2
    q = a._wave_quota("ROTATION")
    assert q["CRYPTO"] == 2 and q["NASDAQ"] == 4, "çöküş tavanı rotasyonda da geçerli; isabet kısması rotasyona uygulanmaz"


def test_nasdaq_extended_hours_closed_for_arena():
    """Ön/sonra seansta NASDAQ tick'i donuk: arena seçmez (NO_MOVEMENT maliyet zararı). Kripto etkilenmez."""
    from services.risk_engine import market_hours as MH
    a, _ = fresh()
    a.market_open_fn = None
    real = MH.market_hours_validator.is_market_open
    try:
        MH.market_hours_validator.is_market_open = lambda s, **kw: (True, "", {"session": "POST_MARKET"})
        assert a._is_open("NVDA", "NASDAQ") is False
        assert a._is_open("BTCUSDT", "CRYPTO") is True
        MH.market_hours_validator.is_market_open = lambda s, **kw: (True, "", {"session": "REGULAR"})
        assert a._is_open("NVDA", "NASDAQ") is True
    finally:
        MH.market_hours_validator.is_market_open = real


def test_extra_wave_explore_slots_extend_elite_core():
    """EXTRA (30 dk) dalga: elit 4/4/2 çekirdeği AYNEN + EK keşif slotları (4/4/2). Keşif rütbeleri 5+ ve explore=True."""
    a, _ = fresh()
    res = a.run_cycle(universe(60, 40, 20), "EXTRA", NOW)
    g = lambda x, **kw: [p for p in res["picks"] if p["group"] == x and all(p[k] == v for k, v in kw.items())]
    assert (len(g("CRYPTO")), len(g("NASDAQ")), len(g("BIST"))) == (8, 8, 4), [len(g(x)) for x in ("CRYPTO", "NASDAQ", "BIST")]
    assert len(res["picks"]) == 20 and len(res["picks"]) <= R.MAX_CONCURRENT_OPEN
    for grp, elite_n in (("CRYPTO", 4), ("NASDAQ", 4), ("BIST", 2)):
        elite = g(grp, explore=False)
        expl = g(grp, explore=True)
        assert len(elite) == elite_n and len(expl) == elite_n, (grp, len(elite), len(expl))
        assert max(p["rank"] for p in elite) <= elite_n and min(p["rank"] for p in expl) > elite_n
        assert min(p["score"] for p in elite) >= max(p["score"] for p in expl) - 1e-9, "elit skorları keşiften düşük olamaz"
    top = {p["symbol"] for p in g("CRYPTO", explore=False)}
    assert top == {"C0USDT", "C1USDT", "C2USDT", "C3USDT"}, top
    assert len({p["symbol"] for p in res["picks"]}) == 20, "mükerrer varlık yok"


def test_rotation_wave_has_no_explore_slots():
    a, _ = fresh()
    res = a.run_cycle(universe(60, 40, 20), "ROTATION", NOW)
    assert len(res["picks"]) == 10 and not any(p["explore"] for p in res["picks"])


def test_boot_gate_waits_for_warmup_and_bridge():
    assert R.boot_gate(30, True)[0] is False, "köprü taze olsa da ısınma süresi dolmadan dalga yok"
    assert R.boot_gate(R.BOOT_MIN_S, True)[0] is True
    assert R.boot_gate(R.BOOT_MIN_S + 60, False)[0] is False, "köprü boşken yedek yola erken düşülmez"
    ok, note = R.boot_gate(R.BOOT_MAX_WAIT_S, False)
    assert ok and "yedek" in note, "köprü hiç gelmezse döngü kilitlenmez"


def test_staged_wave_is_elite_core_only():
    """Açılış sonrası ilk dalga: keşif/doldurma yok, yalnız elit 4/4/2 (gölge bir anda dolmaz)."""
    a, _ = fresh()
    a.shadow_room_fn = lambda: {"CRYPTO": 30, "NASDAQ": 30, "BIST": 30}
    res = a.run_cycle(universe(60, 40, 20), "EXTRA", NOW, staged=True)
    grp = [sum(p["group"] == x for p in res["picks"]) for x in ("CRYPTO", "NASDAQ", "BIST")]
    assert grp == [4, 4, 2] and res["staged"], grp
    assert not any(p["explore"] or p["fill"] for p in res["picks"])
    res2 = a.run_cycle(universe(60, 40, 20), "EXTRA", NOW + 1800)
    assert any(p["explore"] for p in res2["picks"]) and not res2["staged"], "sonraki dalga keşifle genişler"


def _drive_loop(a, u, rows, bridge_from_s, until_s):
    """run_loop'u sahte saatle sürer; (saniye, kind, staged, picks) dalga listesi döner."""
    import asyncio
    from services.engine import rank_bridge as RB
    clock = {"t": NOW}
    waves = []
    orig = a.run_cycle

    def rec(ticks, kind, now=None, staged=False):
        r = orig(ticks, kind, clock["t"], staged=staged)
        waves.append((clock["t"] - NOW, kind, staged, r["picks"]))
        return r
    a.run_cycle = rec

    class _Stop(BaseException):
        pass

    async def fake_sleep(s):
        clock["t"] += s
        if bridge_from_s is not None and clock["t"] - NOW >= bridge_from_s:
            RB.publish(rows, now=clock["t"])      # matris yenileyici (40 sn) taklidi
        if clock["t"] - NOW > until_s:
            raise _Stop()
    real_time, real_sleep = time.time, asyncio.sleep
    time.time, asyncio.sleep = (lambda: clock["t"]), fake_sleep
    RB.clear()
    try:
        asyncio.run(a.run_loop(lambda: u, poll_seconds=30))
    except _Stop:
        pass
    finally:
        time.time, asyncio.sleep = real_time, real_sleep
        RB.clear()
    return waves


def test_run_loop_warms_up_then_stages_then_widens():
    u = universe(60, 40, 20)
    rows = [_bridge_row(f"C{i}USDT", 3, "EARLY_EXPLOSION", True) for i in range(4)]
    a, _ = fresh()
    waves = _drive_loop(a, u, rows, bridge_from_s=60, until_s=2000)
    assert waves, "dalga atılmadı"
    t0, kind0, staged0, picks0 = waves[0]
    assert t0 >= R.BOOT_MIN_S, f"ısınma bitmeden dalga: {t0} sn"
    assert staged0 and len(picks0) == 10 and not any(p["explore"] for p in picks0), (staged0, len(picks0))
    later = [w for w in waves[1:] if w[3]]
    assert later and not later[0][2] and any(p["explore"] for p in later[0][3]), "ikinci dalga keşifle genişlemeli"
    # köprü hiç gelmezse: BOOT_MAX_WAIT_S'de yedek yolla devam (kilitlenme yok)
    b, _ = fresh()
    waves_b = _drive_loop(b, u, rows, bridge_from_s=None, until_s=R.BOOT_MAX_WAIT_S + 60)
    assert waves_b and waves_b[0][0] >= R.BOOT_MAX_WAIT_S and waves_b[0][2], waves_b[:1]


def test_explore_closes_in_defense_macro_and_weak_hit_rate():
    a, _ = fresh()
    assert a._explore_quota("EXTRA") == {"CRYPTO": 4, "NASDAQ": 4, "BIST": 2}
    assert a._explore_quota("ROTATION") == {"CRYPTO": 0, "NASDAQ": 0, "BIST": 0}
    a.regime_fn = lambda: {"regime": "PANIC_CRASH", "stance": "DEFENSE"}
    assert sum(a._explore_quota("EXTRA").values()) == 0, "çöküş/savunmada keşif kapalı"
    a.regime_fn = lambda: {"regime": "TRENDING_BULL", "stance": "ATTACK"}
    a.macro_level_fn = lambda: 2
    assert sum(a._explore_quota("EXTRA").values()) == 0, "makro şokta keşif kapalı"
    a.macro_level_fn = lambda: 0
    a.closed_picks = [dict(_fake_closed(i, 0, -1.0), group="CRYPTO") for i in range(12)]          # isabet 0
    q = a._explore_quota("EXTRA")
    assert q["CRYPTO"] == 0 and q["NASDAQ"] == 4, q
    mid = []
    for i in range(12):
        row = dict(_fake_closed(i, 5, 1.0 if i < 5 else -1.0), group="NASDAQ")                      # isabet 5/12 ≈ 0.42 -> yarım
        row["win"] = i < 5
        mid.append(row)
    a.closed_picks = mid
    assert a._explore_quota("EXTRA")["NASDAQ"] == 2, a._explore_quota("EXTRA")


def test_explore_dropped_before_elite_when_room_is_tight():
    a, _ = fresh()
    a.run_cycle(universe(60, 40, 20), "EXTRA", NOW)                                    # 20 açık
    res = a.run_cycle(universe(60, 40, 20), "EXTRA", NOW + 1800)                       # 20 daha -> tavan 40
    assert len(a.open_picks) <= R.MAX_CONCURRENT_OPEN
    a.open_picks = a.open_picks[:35]                                                    # 5 yer kaldı
    res = a.run_cycle(universe(60, 40, 20), "EXTRA", NOW + 3600)
    assert len(res["picks"]) == 5
    assert not any(p["explore"] for p in res["picks"]), "yer daralınca keşif slotları düşer, elit kalır"


def test_concurrency_cap_and_persistence():
    a, d = fresh()
    u = universe(60, 40, 20)
    for i in range(8):
        a.run_cycle(u, "EXTRA", NOW + i * 1800)
    assert len(a.open_picks) <= R.MAX_CONCURRENT_OPEN
    b = R.DarwinArenaRotation(data_dir=d)
    assert len(b.open_picks) == len(a.open_picks) and b.state["cycle_seq"] == a.state["cycle_seq"]


def test_empty_data_makes_no_noise():
    a, d = fresh()
    res = a.run_cycle({}, "ROTATION", NOW)
    assert res["picks"] == [] and a.state["cycle_seq"] == 0
    assert not os.path.exists(os.path.join(d, "darwin_arena_ss"))


def test_snapshot_written():
    a, d = fresh()
    res = a.run_cycle(universe(), "ROTATION", NOW)
    doc = json.load(open(res["snapshot"]["json"]))
    assert len(doc["podium"]) == 10 and doc["kind"] == "ROTATION"


def test_external_signals_file_and_staleness():
    a, d = fresh()
    t = mk("SIGUSDT", "CRYPTO")
    base = a.score_asset(t, a.get_genes(), "")["score"]
    json.dump({"SIGUSDT": {"x": 1.0, "news": 1.0}}, open(a.external_file, "w"))
    up = a.score_asset(t, a.get_genes(), "")["score"]
    assert up > base
    old = time.time() - 4 * 3600
    os.utime(a.external_file, (old, old))
    assert a.score_asset(t, a.get_genes(), "")["score"] == base, "bayat dış sinyal yok sayılmalı"


def test_due_slot_sealing():
    a, _ = fresh()
    ts = datetime(2026, 10, 14, 10, 0, tzinfo=TRT).timestamp()
    assert a.due(ts) == "ROTATION"
    a.state["last_slot"] = a.slot_for(ts)["slot"]
    assert a.due(ts + 60) is None
    assert a.due(ts + 1800) == "EXTRA"


def test_tournament_engine_quota_and_no_double_evolution():
    from services.engine import darwin_tournament_engine as T
    d = tempfile.mkdtemp(); cwd = os.getcwd(); os.chdir(d)
    try:
        R.darwin_arena_rotation.market_open_fn = lambda sym, grp: True
        eng = T.DarwinTournamentEngine()
        assert eng.mutation_enabled is False
        snap = eng.take_hourly_snapshot(universe())
        g = snap["groups"]
        assert (len(g["CRYPTO"]), len(g["NASDAQ"]), len(g["BIST"])) == (4, 4, 2)
        before = open(eng.genetics_file).read()
        eng._apply_darwinian_mutation({"champion": {"xray_ratio": 3, "cmf": .3, "volume_ratio": 4, "rsi": 60, "pnl_pct": 5}, "overall_win_rate_pct": 80})
        assert open(eng.genetics_file).read() == before
    finally:
        os.chdir(cwd)


def test_fallback_path_skips_risen_and_tokenized_stocks():
    """Köprü bayat/yok iken (otonom motor çalışmayınca gece böyleydi) eski momentum-ödüllü yol YÜKSELMİŞ varlık seçmesin;
    hisse/ETF kripto tokenı (GOOGLBUSDT, QQQBUSDT) kripto adayı değildir."""
    a, _ = fresh()
    u = universe()
    u["RISENUSDT"] = mk("RISENUSDT", "CRYPTO", 10, change_pct=12.0, confidence=99)
    u["HOTRSIUSDT"] = mk("HOTRSIUSDT", "CRYPTO", 10, change_pct=0.5, rsi_mtf=78.0, confidence=99)
    u["FLATUSDT"] = mk("FLATUSDT", "CRYPTO", 10, change_pct=0.4, rsi_mtf=50.0, confidence=70)
    u["N0B_TOKEN"] = u.pop("N0")                                   # NASDAQ sembolünü yeniden adlandırma testi için yer tutucu
    u["N0"] = mk("N0", "NASDAQ", 50)
    u["N0BUSDT"] = mk("N0BUSDT", "CRYPTO", 10, confidence=99)      # N0 hissesinin 'B' tokenı
    ranked = a.rank_assets(u)
    syms = [r["symbol"] for r in ranked["CRYPTO"]]
    assert "RISENUSDT" not in syms and "HOTRSIUSDT" not in syms, syms
    assert "FLATUSDT" in syms
    assert "N0BUSDT" not in syms, "hisse tokenı kripto adayı olmamalı"
    assert all(r["source"] == "ARENA" for r in ranked["CRYPTO"])


def test_bridge_path_unchanged_and_source_recorded():
    from services.engine import rank_bridge as RB
    a, _ = fresh()
    u = universe()
    RB.clear()
    RB.publish([{"symbol": "C3USDT", "market": "CRYPTO", "tier": 3, "podium_eligible": True, "rank_key": 70, "confidence_score": 70, "runway_pct": 5.0,
                 "decision_gate": "ALLOW_ENTRY", "rank_index": 1}], now=time.time())
    ranked = a.rank_assets(u)
    c3 = [r for r in ranked["CRYPTO"] if r["symbol"] == "C3USDT"][0]
    assert c3["source"] == "ROUTER" and c3["tier"] == 3
    res = a.run_cycle(u, "ROTATION", now=NOW)
    assert res["picks"] and all("source" in p for p in res["picks"])
    RB.clear()


def _bridge_row(sym, tier, phase, eligible, micro=0.5, muazzam=False, **kw):
    d = {"symbol": sym, "market": "CRYPTO", "tier": tier, "podium_eligible": eligible, "rank_key": 60, "confidence_score": 60,
         "runway_pct": 5.0, "decision_gate": "ALLOW_ENTRY", "momentum_phase": phase, "rank_index": 1, "is_late_fomo": False,
         "mtf": {"composite": 0.6, "layers": {"micro": micro}, "trigger": {"muazzam": muazzam, "xr_exhaustion": False}}}
    d.update(kw)
    return d


def test_accel_gate_blocks_1h_4h_runners():
    """Günlük % küçük ama son 1s/4s'te fırlamış varlık 'erken' değildir; ölçülemeyen ufuk engellemez (uydurma yok)."""
    a, _ = fresh()
    u = universe()
    u["RUN1USDT"] = mk("RUN1USDT", "CRYPTO", 10, change_pct=0.5, confidence=99, mtf={"chg_1h": 3.4, "chg_4h": 1.0})
    u["RUN4USDT"] = mk("RUN4USDT", "CRYPTO", 10, change_pct=0.5, confidence=99, mtf={"chg_1h": 0.2, "chg_4h": 6.2})
    u["QUIETUSDT"] = mk("QUIETUSDT", "CRYPTO", 10, change_pct=0.5, confidence=99, mtf={"chg_1h": 0.2, "chg_4h": 0.8})
    u["NOMTFUSDT"] = mk("NOMTFUSDT", "CRYPTO", 10, change_pct=0.5, confidence=98)
    syms = [r["symbol"] for r in a.rank_assets(u)["CRYPTO"]]
    assert "RUN1USDT" not in syms and "RUN4USDT" not in syms, syms
    assert "QUIETUSDT" in syms and "NOMTFUSDT" in syms
    assert a.state["accel_blocked"]["CRYPTO"] == 2
    res = a.run_cycle(u, "ROTATION", NOW)
    q = [p for p in res["picks"] if p["symbol"] == "QUIETUSDT"][0]
    assert q["ctx"]["chg_4h"] == 0.8 and q["ctx"]["chg_1h"] == 0.2, "giriş bağlamı kayıtlı olmalı"
    nm = [p for p in res["picks"] if p["symbol"] == "NOMTFUSDT"][0]
    assert nm["ctx"]["chg_4h"] is None, "ölçülemeyen ufuk 0.0 değil None kalmalı"


def test_tier1_probe_slot_keeps_quota_and_is_flagged():
    from services.engine import rank_bridge as RB
    a, _ = fresh()
    u = universe()
    u["T1USDT"] = mk("T1USDT", "CRYPTO", 10, change_pct=0.3, confidence=40, mtf={"chg_1h": 0.1, "chg_4h": 0.5})
    u["T1BADUSDT"] = mk("T1BADUSDT", "CRYPTO", 10, change_pct=0.3, confidence=40, mtf={"chg_1h": 0.1, "chg_4h": 0.5})
    u["T1RUNUSDT"] = mk("T1RUNUSDT", "CRYPTO", 10, change_pct=0.3, confidence=40, mtf={"chg_1h": 4.0, "chg_4h": 0.5})
    RB.clear()
    rows = [_bridge_row(f"C{i}USDT", 3, "EARLY_EXPLOSION", True) for i in range(12)]
    rows += [_bridge_row("T1USDT", 1, "NEUTRAL", False, micro=0.6),                       # keşif adayı
             _bridge_row("T1BADUSDT", 1, "LATE_MOMENTUM", False, micro=0.9, is_late_fomo=True),   # geç kalınmış: olamaz
             _bridge_row("T1RUNUSDT", 1, "NEUTRAL", False, micro=0.9)]                    # 1s ivme kapısına takılır
    RB.publish(rows, now=time.time())
    res = a.run_cycle(u, "ROTATION", NOW)
    crypto = [p for p in res["picks"] if p["group"] == "CRYPTO"]
    assert len(crypto) == 4, "keşif slotu toplam kotayı büyütmemeli"
    probes = [p for p in crypto if p["probe"]]
    assert [p["symbol"] for p in probes] == ["T1USDT"] and probes[0]["source"] == "ROUTER_T1_PROBE"
    assert not any(p["symbol"] in ("T1BADUSDT", "T1RUNUSDT") for p in res["picks"])
    assert any("T1PROBE" in kw["reason"] for s_, kw in a.calls if s_ == "T1USDT")
    # aday yoksa slot ana seçimde kalır
    RB.publish(rows[:12], now=time.time())
    a2, _ = fresh()
    res2 = a2.run_cycle(u, "ROTATION", NOW)
    assert sum(1 for p in res2["picks"] if p["group"] == "CRYPTO") == 4 and not any(p["probe"] for p in res2["picks"])
    RB.clear()


def test_fill_tops_up_shadow_quota_without_polluting_elite():
    """Gölge kotasında boş yer varsa podyum-dışı (geç kalınmamış tier>=1) en iyi adaylar doldurulur; fill=True, evrim/isabet dışı."""
    from services.engine import rank_bridge as RB
    a, _ = fresh()
    a.shadow_room_fn = lambda: {"CRYPTO": 9, "NASDAQ": 0, "BIST": 0}
    u = universe(n_c=4)
    rows = [_bridge_row(f"C{i}USDT", 3, "EARLY_EXPLOSION", True) for i in range(4)]
    for i in range(10):
        u[f"F{i}USDT"] = mk(f"F{i}USDT", "CRYPTO", 10, change_pct=0.3, mtf={"chg_1h": 0.1, "chg_4h": 0.5})
        rows.append(_bridge_row(f"F{i}USDT", 2 if i < 3 else 1, "NEUTRAL", False, micro=0.0, rank_key=80 - i))
    u["LATEUSDT"] = mk("LATEUSDT", "CRYPTO", 10, change_pct=0.3, mtf={"chg_1h": 0.1, "chg_4h": 0.5})
    rows.append(_bridge_row("LATEUSDT", 2, "LATE_MOMENTUM", False, micro=0.0, is_late_fomo=True, rank_key=99))
    RB.clear(); RB.publish(rows, now=time.time())
    res = a.run_cycle(u, "ROTATION", NOW)
    crypto = [p for p in res["picks"] if p["group"] == "CRYPTO"]
    elite = [p for p in crypto if not p["fill"]]
    fill = [p for p in crypto if p["fill"]]
    assert {p["symbol"] for p in elite} == {f"C{i}USDT" for i in range(4)}, "elit çekirdek değişmez"
    assert len(fill) == min(9 - 4, R.FILL_PER_WAVE["CRYPTO"]) == 5, len(fill)
    assert [p["symbol"] for p in fill][:3] == ["F0USDT", "F1USDT", "F2USDT"], "önce yüksek tier/skor"
    assert all(p["explore"] and p["source"] == "ROUTER_FILL" for p in fill)
    assert not any(p["symbol"] == "LATEUSDT" for p in res["picks"]), "geç kalınmış aday, geç kalınmamışlar varken alınmaz"
    # geç kalınmamış aday kalmayınca geç kalınmış (late=True, _LATE) EN SONA alınır: 'yüksekten alınmaz' kuralı ölçülebilir olsun
    a3, _ = fresh()
    a3.shadow_room_fn = lambda: {"CRYPTO": 24, "NASDAQ": 0, "BIST": 0}
    a3.run_cycle(u, "ROTATION", NOW)
    res3 = a3.run_cycle(u, "EXTRA", NOW + 1800)
    lates = [p for p in res3["picks"] if p.get("late")]
    assert [p["symbol"] for p in lates] == ["LATEUSDT"] and lates[0]["fill"], [(p["symbol"], p.get("late")) for p in res3["picks"]]
    assert any("_LATE" in kw["reason"] for s_, kw in a3.calls if s_ == "LATEUSDT")
    assert all("_FILL" in kw["reason"] for s_, kw in a.calls if s_.startswith("F"))
    # oda yoksa doldurma yok
    a2, _ = fresh()
    a2.shadow_room_fn = lambda: {"CRYPTO": 0, "NASDAQ": 0, "BIST": 0}
    assert not any(p.get("fill") for p in a2.run_cycle(u, "ROTATION", NOW)["picks"])
    # doldurma kapanışları elit isabetine/evrime girmez
    a.closed_picks = [dict(group="CRYPTO", fill=True, win=False, learn=True) for _ in range(12)]
    assert a._rolling_hit("CRYPTO") is None
    RB.clear()


def test_shadow_room_respects_group_and_total_caps():
    r =R.shadow_room_from({"CRYPTO": 24, "NASDAQ": 24, "BIST": 10}, {"CRYPTO": 6, "NASDAQ": 2, "BIST": 0}, 40)
    assert sum(r.values()) <= 40 - 8 and all(v >= 0 for v in r.values()), r
    assert R.shadow_room_from({"CRYPTO": 24}, {"CRYPTO": 24}, 40) == {"CRYPTO": 0}


def test_missed_pump_audit_after_two_hours():
    """Dalga evreni 2 sa sonra taranır: patlayan + seçilmemiş varlık, patlamadan önceki rütbe/ivme bilgisiyle kaydedilir."""
    from services.engine import rank_bridge as RB
    a, d = fresh()
    u = universe(n_c=12)
    u["PUMPUSDT"] = mk("PUMPUSDT", "CRYPTO", 1.0, change_pct=0.2, confidence=30, mtf={"chg_1h": 0.1, "chg_4h": 0.3})
    u["MOVEDUSDT"] = mk("MOVEDUSDT", "CRYPTO", 1.0, change_pct=0.2, confidence=30, mtf={"chg_1h": 2.9, "chg_4h": 0.3})
    RB.clear()
    RB.publish([_bridge_row("PUMPUSDT", 1, "NEUTRAL", False, micro=0.0)], now=time.time())
    res = a.run_cycle(u, "ROTATION", NOW)
    assert res["picks"] and res["cycle_id"] in a.cycle_ctx
    later = {k: dict(v) for k, v in u.items()}
    for k in later:
        if k.startswith("C") and k.endswith("USDT"):
            later[k]["price"] *= 1.002
    later["PUMPUSDT"]["price"] = 1.09                       # +%9
    later["MOVEDUSDT"]["price"] = 1.07                      # +%7 ama zaten 1s ivmeliydi
    a.track(later, NOW + 7200 + 5)
    assert not a.cycle_ctx, "denetlenen dalga bağlamı temizlenmeli"
    byname = {p["symbol"]: p for p in a.pumps}
    assert byname["PUMPUSDT"]["picked"] is False and byname["PUMPUSDT"]["tier"] == 1 and byname["PUMPUSDT"]["already_moving"] is False
    assert byname["MOVEDUSDT"]["already_moving"] is True
    rep_ = a.early_detection_report()
    assert rep_["n"] == 2 and rep_["catchable_n"] == 1 and rep_["catchable_by_pre_tier"] == {"1": 1}, rep_
    assert os.path.exists(os.path.join(d, "darwin_missed_pumps.json"))
    # çok eski dalga (bot uzun süre kapalıydı) denetlenmez
    a.cycle_ctx["OLD"] = {"ts": NOW - 99999, "picked": [], "rows": {}}
    a.track(later, NOW + 7300)
    assert "OLD" not in a.cycle_ctx and len(a.pumps) == 2
    RB.clear()


def test_loss_autopsy_end_to_end_and_plan_used():
    from services.engine import rank_bridge as RB
    a, _ = fresh()
    u = universe()
    u["BTCUSDT"] = mk("BTCUSDT", "CRYPTO", 1000.0, confidence=10)
    RB.clear()
    rows = [_bridge_row(f"C{i}USDT", 3, "EARLY_EXPLOSION", True, tape="RISK_ON", rs_4h=0.9, squeeze_pct=0.7, catalyst=False,
                        plan={"tp_pct": 2.0, "sl_pct": 1.0, "max_hold_min": 180}) for i in range(12)]
    RB.publish(rows, now=time.time())
    res = a.run_cycle(u, "ROTATION", NOW)
    p0 = [p for p in res["picks"] if p["group"] == "CRYPTO"][0]
    assert p0["tp_pct"] < 5.0 and p0["sl_pct"] < 3.5, (p0["tp_pct"], p0["sl_pct"], "router planı (TP %2) arena hedefi olmalı, sabit büyük hedef değil")
    assert p0["feat"]["catalyst"] is False and p0["feat"]["squeeze_pct"] == 0.7 and p0["btc_entry"] == 1000.0
    later = {k: dict(v) for k, v in u.items()}
    for k in later:
        if k.startswith("C") and k.endswith("USDT"):
            later[k]["price"] *= 0.97
    later["BTCUSDT"]["price"] = 985.0                      # BTC -%1.5
    done = a.track(later, NOW + 600)
    lost = [d for d in done if d["symbol"] == p0["symbol"]][0]
    assert not lost["win"] and lost["btc_ret_pct"] == -1.5
    assert {"TAPE_DOWN", "NO_CATALYST", "NO_SQUEEZE"} <= set(lost["autopsy"]), lost["autopsy"]
    lc = a.accuracy_report()["loss_causes"]
    assert lc["losers"] >= 1 and lc["tags"]["NO_CATALYST"] >= 1
    RB.clear()


def test_evidence_tags_for_thin_and_surge_slots():
    from services.data_ingestion.asset_universe_manager import asset_universe_manager as aum
    old = (aum.thin_members, getattr(aum, "surge_slots", []))
    aum.thin_members, aum.surge_slots = {"BINANCE:KMNOUSDT"}, ["BINANCE:ERAUSDT"]
    try:
        assert R._evidence_tags("kmnousdt") == {"thin": True, "surge_slot": False}
        assert R._evidence_tags("ERAUSDT") == {"thin": False, "surge_slot": True}
        assert R._evidence_tags("BTCUSDT") == {"thin": False, "surge_slot": False}
    finally:
        aum.thin_members, aum.surge_slots = old


def test_flash_lane_gets_guaranteed_shadow_slot_tagged_and_outside_learning():
    """FLASH adayı (geç kalınmış, ana podyum dışı, ivme kapısına takılmış olsa bile) gölge arenada garantili yuva alır; fill=True (öğrenme dışı),
    flash=True / flash_slot=True etiketli; diğer doldurma ve elit karnesi değişmez. Flash olmayan varlık flash yuvası almaz."""
    from services.engine import rank_bridge as RB
    a, _ = fresh()
    a.shadow_room_fn = lambda: {"CRYPTO": 0, "NASDAQ": 0, "BIST": 0}          # sıradan doldurma kapalı: yuva yalnız flash'a
    u = universe(n_c=4)
    rows = [_bridge_row(f"C{i}USDT", 3, "EARLY_EXPLOSION", True) for i in range(4)]
    for sym, c1 in (("FL1USDT", 3.5), ("FL2USDT", 0.4), ("NOFLUSDT", 0.4)):
        u[sym] = mk(sym, "CRYPTO", 10, change_pct=2.0, mtf={"chg_1h": c1, "chg_4h": 1.0})
    rows.append(_bridge_row("FL1USDT", 1, "LATE_MOMENTUM", False, is_late_fomo=True, is_flash=True, rank_key=70))   # 1s ivme kapısına da takılır
    rows.append(_bridge_row("FL2USDT", 1, "NEUTRAL", False, is_flash=True, rank_key=65))
    rows.append(_bridge_row("NOFLUSDT", 1, "NEUTRAL", False, rank_key=90))
    RB.clear(); RB.publish(rows, now=time.time())
    res = a.run_cycle(u, "ROTATION", NOW)
    crypto = [p for p in res["picks"] if p["group"] == "CRYPTO"]
    slot = [p for p in crypto if p.get("flash_slot")]
    assert {p["symbol"] for p in crypto if p.get("flash")} == {"FL1USDT", "FL2USDT"}, [(p["symbol"], p.get("flash")) for p in crypto]
    assert {p["symbol"] for p in slot} == {"FL1USDT"}, "FL2 ana seçime (keşif yolundan) zaten girdi: etiketli, yuva gerekmedi; FL1 (geç kalınmış) garantili yuvadan"
    assert all(p["fill"] and p["flash"] and p["source"] == "FLASH_LANE" for p in slot)
    assert not any(p["symbol"] == "NOFLUSDT" for p in crypto), "flash olmayan aday yuva almaz"
    assert {p["symbol"] for p in crypto if not p["fill"]} == {"C0USDT", "C1USDT", "C2USDT", "FL2USDT"}, "ana kota 4: elit 3 + mevcut keşif(probe) yuvası (FL2 NEUTRAL tier-1)"
    assert len(crypto) == 5 and len(slot) == 1, "flash yuvası ana kotayı büyütmez, ek yuvadır"
    assert any(p.get("late") for p in slot if p["symbol"] == "FL1USDT"), "geç kalınmış işareti korunur (ayrı okunur)"
    rep = a.accuracy_report()
    assert "flash_report" in rep and rep["flash_report"]["flash"]["n"] == 0
    RB.clear()


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
