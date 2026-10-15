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
    assert {p["symbol"] for p in r2["picks"] if p["group"] == "CRYPTO"} == {"C4USDT", "C5USDT", "C6USDT", "C7USDT"}
    assert len(a.open_picks) == 20
    assert all(p["rank"] <= 4 for p in a.open_picks)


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


def _fake_closed(i, vol_comp, net):
    return {"id": f"p{i}", "group": "CRYPTO", "rank": 1 + i % 4, "kind": "EXTRA", "win": net > 0, "learn": True,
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


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
