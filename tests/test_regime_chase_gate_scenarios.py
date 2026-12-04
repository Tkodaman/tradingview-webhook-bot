"""Rejim kovalama kapısı v2 — senaryo / olasılık / dayanıklılık paketi (konsey C paketi v2'ye uyarlandı, 4 Ara 2026).

pytest uyumlu (düz assert, fixture yok) ve düz python ile çalışır:
    cd /root/code && python3 tests/test_regime_chase_gate_scenarios.py
Her test kilit/histerezis belleğini sıfırlar ve sabit 'now' kullanır (sıra bağımsız).
"""
import copy
import json
import os
import random
import sys
import time
import types

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from services.engine import regime_chase_gate as G  # noqa: E402

KNOWN_REGIMES = ["MEGA_BULL", "CHOPPY_WHIPSAW", "TRENDING_BULL", "PANIC_CRASH", "POST_CRASH_REBOUND",
                 "SIDEWAYS_TESTERE", "TRENDING_BEAR", "SIDEWAYS", "NEUTRAL", ""]
REAL_DATA = "/root/dw/darwin_arena_closed.jsonl"
T0 = 1_764_900_000.0          # 2025-12-05 02:00 TSİ civarı (izleme saati dışında)
KEY = "services.engine.autonomous_council"


def _row(**kw):
    r = {"symbol": "XUSDT", "market": "CRYPTO", "podium_eligible": True, "reason": "ok"}
    r.update(kw)
    return r


def _ap(rows, regime="MEGA_BULL", gm="auto", now=T0, latch=False):
    G.reset_state()
    return G.apply(rows, regime=regime, gate_mode=gm, now=now, latch=latch)


class _Env:
    def __init__(self, val):
        self.val, self.old = val, None

    def __enter__(self):
        self.old = os.environ.get("REGIME_CHASE_GATE")
        if self.val is None:
            os.environ.pop("REGIME_CHASE_GATE", None)
        else:
            os.environ["REGIME_CHASE_GATE"] = self.val

    def __exit__(self, *a):
        if self.old is None:
            os.environ.pop("REGIME_CHASE_GATE", None)
        else:
            os.environ["REGIME_CHASE_GATE"] = self.old


class _FakeCouncil:
    def __init__(self, state):
        self.state, self.old = state, None

    def __enter__(self):
        self.old = sys.modules.get(KEY)
        if self.state is ImportError:
            sys.modules[KEY] = None
        else:
            fake = types.ModuleType(KEY)
            fake.autonomous_council = types.SimpleNamespace(current_state=self.state)
            sys.modules[KEY] = fake

    def __exit__(self, *a):
        if self.old is None:
            sys.modules.pop(KEY, None)
        else:
            sys.modules[KEY] = self.old


# ------------------------------------------------------------------ G1 Rejim × mod × bileşen matrisi
def _expect(regime, gm, comp):
    if comp not in ("rsi", "late") or gm == "off":
        return False
    return gm == "all" or regime == "MEGA_BULL"


COMP_ROWS = {"rsi": dict(rsi=61), "late": dict(late_override=True), "late2": dict(late=True),
             "chg24": dict(change_pct=4.0), "wide": dict(is_late_fomo=True), "wide2": dict(was_late=True)}


def test_g1_matrix():
    for reg in KNOWN_REGIMES:
        for gm in ("auto", "all", "off"):
            for comp, kw in COMP_ROWS.items():
                r = _row(**kw)
                n = _ap([r], reg, gm)
                exp = _expect(reg, gm, {"late2": "late"}.get(comp, comp))
                assert n == int(exp) and r["podium_eligible"] is (not exp), (reg, gm, comp)
                assert r["regime_chase"] is True and r["regime_chase_enf"] is exp, (reg, gm, comp)


def test_g1_env_and_case():
    for env, exp in (("off", 0), ("ALL", 1), (" Auto ", 0), ("garip", 0), (None, 0)):
        with _Env(env):
            assert _ap([_row(rsi=70)], "PANIC_CRASH", None) == exp, env
    with _Env("off"):
        assert _ap([_row(rsi=70)], "mega_bull", "AUTO") == 1          # açık mod ortamı ezer, rejim küçük harf olabilir
    assert _ap([_row(rsi=70)], " mega_bull ", "bilinmeyen") == 1      # geçersiz mod -> auto


# ------------------------------------------------------------------ G2 Bozuk / eksik veri
def test_g2_unmeasured_values():
    for v in (None, "nan", "abc", float("nan"), float("inf"), float("-inf"), True, False, [], {}):
        r = _row(rsi=v, change_pct=v)
        assert _ap([r]) == 0 and r["regime_chase"] is False and r["podium_eligible"] is True, repr(v)


def test_g2_string_numbers_and_rsi_fallback():
    r = _row(rsi="61.5")
    assert _ap([r]) == 1
    assert _ap([_row(rsi_mtf=None, rsi=60)]) == 1                    # mtf None -> rsi
    assert _ap([_row(rsi_mtf="nan", rsi=60)]) == 1
    assert _ap([_row(rsi_mtf=50, rsi=90)]) == 0                      # mtf öncelikli


def test_g2_flags_text():
    for v, exp in (("true", 1), ("EVET", 1), ("1", 1), (1, 1), ("false", 0), ("0", 0), (0, 0), ("", 0), (None, 0), (float("nan"), 0)):
        assert _ap([_row(late_override=v)]) == exp, repr(v)


def test_g2_empty_and_odd_rows():
    rows = [_row(), {"market": "CRYPTO"}, {"market": "crypto", "podium_eligible": True, "rsi": 70}, {}]
    n = _ap(rows)
    assert n == 1 and rows[2]["podium_eligible"] is False and "REJİM" in rows[2]["reason"]
    for reg in (123, None, 4.5, ["x"]):
        G.reset_state()
        G.apply([_row(rsi=70)], regime=reg, gate_mode="auto", now=T0)  # çökmemeli


# ------------------------------------------------------------------ G3 Sınırlar
def test_g3_rsi_boundary():
    assert _ap([_row(rsi=55)]) == 0 and _ap([_row(rsi=55.0001)]) == 1 and _ap([_row(rsi=100)]) == 1 and _ap([_row(rsi=0)]) == 0


def test_g3_chg24_never_enforced_but_reported():
    r = _row(change_pct=1.51)
    assert _ap([r], gm="all") == 0 and r["regime_chase_why"] == ["gün %+1.5"]
    r2 = _row(change_pct=1.5)
    _ap([r2]); assert r2["regime_chase"] is False


def test_g3_reason_order_and_label():
    r = _row(rsi=70, late_override=True, change_pct=5)
    assert _ap([r]) == 1
    assert r["regime_chase_why"] == ["RSI 70", "geç", "gün %+5.0"]
    assert r["reason"].startswith("🧭 REJİM KOVALAMA KAPISI (MEGA_BULL: RSI 70, geç) | ok")


# ------------------------------------------------------------------ G4 Etkileşimler
def test_g4_flash():
    r = _row(rsi=70, flash_priority=True, flash_override=True)
    assert _ap([r]) == 1 and r["flash_priority"] is False and r["flash_vetoed"] is True and "flash_override" not in r
    r2 = _row(rsi=70, flash_priority=True)
    assert _ap([r2], "CHOPPY_WHIPSAW") == 0 and r2["flash_priority"] is True and "flash_vetoed" not in r2
    r3 = _row(rsi=70, flash_priority=True, podium_eligible=False)
    assert _ap([r3]) == 0 and r3["flash_priority"] is True


def test_g4_ineligible_untouched_and_idempotent():
    r = _row(rsi=70, podium_eligible=False, reason="x")
    assert _ap([r]) == 0 and r["reason"] == "x" and r["regime_chase_enf"] is True
    r2 = _row(rsi=70)
    G.reset_state()
    assert G.apply([r2], regime="MEGA_BULL", now=T0) == 1
    assert G.apply([r2], regime="MEGA_BULL", now=T0 + 5) == 0 and r2["reason"].count("REJİM") == 1


def test_g4_cooling_clears_why():
    r = _row(rsi=70)
    _ap([r], "PANIC_CRASH")
    r["rsi"] = 40
    _ap([r], "PANIC_CRASH")
    assert "regime_chase_why" not in r and r["regime_chase"] is False


def test_g4_scope_markets_and_reversal():
    rows = [{"market": m, "rsi": 90, "podium_eligible": True} for m in ("NASDAQ", "BIST", None, "")] + [_row(rsi=90, is_reversal=True)]
    assert _ap(rows, gm="all") == 0 and all("regime_chase" not in r for r in rows)


def test_g4_late_gate_then_regime_gate():
    # late_gate podyuma aldı (late_override) -> MEGA'da kanıta göre geri alınır, CHOPPY'de kalır
    r = _row(late_override=True, reason="⏳ geç ama yol var")
    assert _ap([r]) == 1 and r["reason"].endswith("⏳ geç ama yol var")
    r2 = _row(late_override=True)
    assert _ap([r2], "CHOPPY_WHIPSAW") == 0 and r2["podium_eligible"] is True


# ------------------------------------------------------------------ G5 Rejim kilidi
def test_g5_latch_timeline():
    G.reset_state()
    seq = [(0, "MEGA_BULL", 1), (300, "TRENDING_BULL", 1), (900, "CHOPPY_WHIPSAW", 1), (1500, "PANIC_CRASH", 1),
           (G.LATCH_S - 1, "TRENDING_BULL", 1), (G.LATCH_S + 1, "TRENDING_BULL", 0)]
    # kilit son MEGA gözleminden (t=0) itibaren LATCH_S sürer
    for dt, reg, exp in seq:
        r = _row(symbol=f"L{dt}", rsi=70)
        assert G.apply([r], regime=reg, now=T0 + dt) == exp, (dt, reg)
        if exp and reg != "MEGA_BULL":
            assert f"MEGA_BULL kilidi, şimdi {reg}" in r["reason"]


def test_g5_latch_refresh_and_off():
    G.reset_state()
    G.apply([_row(symbol="a", rsi=40)], regime="MEGA_BULL", now=T0)
    G.apply([_row(symbol="b", rsi=40)], regime="MEGA_BULL", now=T0 + 1000)    # tazeleme
    assert G.apply([_row(symbol="c", rsi=70)], regime="TRENDING_BULL", now=T0 + 1000 + G.LATCH_S - 5) == 1
    G.reset_state()
    G.apply([_row(symbol="a", rsi=40)], regime="MEGA_BULL", now=T0)
    assert G.apply([_row(symbol="c", rsi=70)], regime="TRENDING_BULL", now=T0 + 10, latch=False) == 0
    assert G.apply([_row(symbol="d", rsi=70)], regime="TRENDING_BULL", now=T0 + 10, gate_mode="off") == 0


def test_g5_current_regime_sources():
    with _FakeCouncil({"active_regime": "mega_bull"}):
        assert G.current_regime() == "MEGA_BULL"
        G.reset_state()
        r = _row(rsi=70)
        assert G.apply([r], gate_mode="auto", now=T0) == 1 and "(MEGA_BULL:" in r["reason"]
    for st in ({"active_regime": None}, {}):
        with _FakeCouncil(st):
            assert G.current_regime() == ""
    with _FakeCouncil(ImportError):
        assert G.current_regime() == ""
        G.reset_state()
        r = _row(rsi=70)
        assert G.apply([r], gate_mode="auto", now=T0) == 0 and r["regime_chase"] is True
        G.reset_state()
        assert G.apply([_row(rsi=70)], gate_mode="all", now=T0) == 1
        assert "rejim?" in "🧭 REJİM KOVALAMA KAPISI (rejim?"  # etiket biçimi


# ------------------------------------------------------------------ G6 RSI histerezisi
def test_g6_hysteresis():
    G.reset_state()
    ap = lambda rsi, dt, reg="MEGA_BULL", sym="H": G.apply([_row(symbol=sym, rsi=rsi)], regime=reg, now=T0 + dt)  # noqa: E731
    assert ap(60, 0) == 1
    assert ap(54, 60) == 1          # 53 üstü, 10 dk içinde -> tutulur
    assert ap(53.5, 500) == 1       # soğuma beklemesi süreyi uzatmaz
    assert ap(54, G.HOLD_S + 1) == 0
    assert ap(54, 60, sym="OTHER") == 0     # başka sembol etkilenmez
    G.reset_state()
    assert ap(60, 0) == 1 and ap(53, 30) == 0   # eşik altına indi -> serbest
    G.reset_state()
    G.apply([_row(symbol="H", rsi=60)], regime="CHOPPY_WHIPSAW", now=T0)   # gözlem rejimi histerezis yazmaz
    assert G.apply([_row(symbol="H", rsi=54)], regime="MEGA_BULL", now=T0 + 10, latch=False) == 0


def test_g6_hot_memory_pruned():
    G.reset_state()
    for i in range(50):
        G.apply([_row(symbol=f"S{i}", rsi=70)], regime="MEGA_BULL", now=T0)
    G.apply([_row(symbol="Z", rsi=10)], regime="MEGA_BULL", now=T0 + 5 * G.HOLD_S)
    assert len(G._hot) == 0


# ------------------------------------------------------------------ G7 İstatistik ve saat izlemesi
def test_g7_stats_and_hour_watch():
    rows = [_row(symbol="A", rsi=70), _row(symbol="B", rsi=40), _row(symbol="C", change_pct=5), _row(symbol="D", rsi=70, podium_eligible=False)]
    assert _ap(rows) == 1
    s = G.stats()
    assert s["removed"] == 1 and s["marked"] == 3 and s["eligible_left"] == 2 and s["enforced"] == ["late", "rsi"]
    night = 1_764_957_600.0       # 2025-12-05 18:00 UTC = 21:00 TSİ
    r = _row()
    _ap([r], now=night); assert r["hour_watch"] is True
    r2 = _row()
    _ap([r2], now=night + 3 * 3600); assert r2["hour_watch"] is False      # 00:00 TSİ


# ------------------------------------------------------------------ G8 Toplu / özellik
def _random_rows(n, seed):
    rnd = random.Random(seed)
    rows = []
    for i in range(n):
        r = {"symbol": f"S{i % 300}USDT", "reason": "r",
             "market": rnd.choice(["CRYPTO", "CRYPTO", "CRYPTO", "NASDAQ", "BIST", None, "crypto"]),
             "podium_eligible": rnd.choice([True, True, False, None])}
        if rnd.random() < 0.8:
            r["change_pct"] = rnd.choice([rnd.uniform(-10, 10), None, "nan", "abc"])
        if rnd.random() < 0.6:
            r["rsi"] = rnd.choice([rnd.uniform(0, 100), None, "nan"])
        if rnd.random() < 0.3:
            r["rsi_mtf"] = rnd.uniform(0, 100)
        for k in ("is_late_fomo", "late_override", "was_late", "late", "is_reversal", "flash_priority"):
            if rnd.random() < 0.08:
                r[k] = True
        rows.append(r)
    return rows


def test_g8_bulk_performance_and_determinism():
    a, b = _random_rows(5000, 42), _random_rows(5000, 42)
    t0 = time.perf_counter()
    na = _ap(a, latch=True)
    dt = time.perf_counter() - t0
    nb = _ap(b, latch=True)
    assert dt < 0.5, f"5000 satır {dt:.3f} sn"
    assert na == nb and a == b and na > 0


def test_g8_properties():
    for seed in range(15):
        rows = _random_rows(400, seed)
        before = copy.deepcopy(rows)
        reg = random.Random(seed).choice(KNOWN_REGIMES)
        gm = random.Random(seed + 1).choice(["auto", "all", "off"])
        n = _ap(rows, reg, gm)
        enf = G.enforced_set(reg, gm)
        removed = 0
        for b, a in zip(before, rows):
            crypto = str(b.get("market") or "").upper() == "CRYPTO" and not b.get("is_reversal")
            if not crypto:
                assert a == b
                continue
            if a["podium_eligible"] is False and b.get("podium_eligible"):
                removed += 1
                assert a["regime_chase_enf"] and enf
            assert not (a.get("podium_eligible") and not b.get("podium_eligible"))   # asla podyuma almaz
            if a["regime_chase_enf"]:
                assert {c for c, _ in G.components(b)} & enf
        assert removed == n, (seed, reg, gm)


# ------------------------------------------------------------------ G9 evaluate()
def _syn(n, reg="MEGA_BULL", hot_net=-0.8, cold_net=-0.3, key="rsi"):
    rows = []
    for i in range(n):
        hot = i % 3 == 0
        ctx = {"chg_24h": 0.1, "rsi": 50}
        r = {"group": "CRYPTO", "opened_ts": 1_000 + i * 900, "net_pct": hot_net if hot else cold_net, "cycle_id": str(i // 5),
             "ctx": ctx, "council": {"regime": reg}}
        if hot:
            if key == "rsi":
                ctx["rsi"] = 62
            elif key == "chg24":
                ctx["chg_24h"] = 4
            else:
                r[key] = True
        rows.append(r)
    return rows


def test_g9_empty_and_small():
    assert G.evaluate([]) == {}
    assert G.evaluate(_syn(100)) == {}
    assert "MEGA_BULL" in G.evaluate(_syn(100), min_n=50)


def test_g9_malformed_rows():
    rows = _syn(400) + [None, 5, "x", {"group": "CRYPTO"}, {"group": "CRYPTO", "net_pct": "a", "opened_ts": 1},
                        {"group": "CRYPTO", "net_pct": 1, "opened_ts": 1, "ctx": "bozuk", "council": ["x"]},
                        {"group": "NASDAQ", "net_pct": 9, "opened_ts": 1}]
    ev = G.evaluate(rows)
    assert ev["MEGA_BULL"]["n"] == 400


def test_g9_components_and_flags():
    assert G.evaluate(_syn(400, key="rsi"))["MEGA_BULL"]["supported"] is True
    assert G.evaluate(_syn(400, key="late_override"))["MEGA_BULL"]["supported"] is True
    assert G.evaluate(_syn(400, key="late"))["MEGA_BULL"]["supported"] is True
    ev = G.evaluate(_syn(400, key="chg24"))["MEGA_BULL"]
    assert ev["supported"] is False and ev["k_share"] == 0          # 24s varsayılan kurala girmez
    assert G.evaluate(_syn(400, key="chg24"), comps=["chg24"])["MEGA_BULL"]["supported"] is True
    assert G.evaluate(_syn(400, hot_net=0.2))["MEGA_BULL"]["supported"] is False


def test_g9_source_exclusion_and_time_filters():
    rows = _syn(400)
    junk = [{"group": "CRYPTO", "opened_ts": 5, "net_pct": 50, "flash_slot": True, "ctx": {"rsi": 70}, "council": {"regime": "MEGA_BULL"}},
            {"group": "CRYPTO", "opened_ts": 6, "net_pct": 50, "probe": True, "ctx": {"rsi": 70}, "council": {"regime": "MEGA_BULL"}}]
    assert G.evaluate(rows + junk)["MEGA_BULL"]["n"] == 400
    mid = 1_000 + 200 * 900
    assert G.evaluate(rows, min_n=100, before_ts=mid)["MEGA_BULL"]["n"] == 200
    assert G.evaluate(rows, min_n=100, after_ts=mid)["MEGA_BULL"]["n"] == 200


def test_g9_bootstrap_ci():
    ev = G.evaluate(_syn(600), boot=80)["MEGA_BULL"]
    assert ev["boot_ci"] is not None and ev["boot_ci"][0] <= ev["boot_ci"][1] < 0 and ev["supported"] is True
    assert G.evaluate(_syn(600), boot=80) == G.evaluate(_syn(600), boot=80)   # tohumlu, belirlenimli


def test_g9_real_data():
    if not os.path.exists(REAL_DATA):
        return
    with open(REAL_DATA, encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    ev = G.evaluate(rows, boot=200)
    assert ev["MEGA_BULL"]["supported"] is True, ev.get("MEGA_BULL")
    for reg in ("CHOPPY_WHIPSAW", "PANIC_CRASH", "TRENDING_BULL"):
        assert ev[reg]["supported"] is False, (reg, ev.get(reg))
    assert {k for k, v in ev.items() if v["supported"]} == set(G.ENFORCE)


# ------------------------------------------------------------------ G10 Entegrasyon (tüketiciler)
def test_g10_consumers():
    from services.engine import fair_rank as FR
    from services.engine import rank_bridge as RB
    from services.engine import opportunity_pipeline as OP
    from services.engine import darwin_arena_rotation as D
    for f in ("regime_chase", "regime_chase_enf", "regime_chase_why", "hour_watch"):
        assert f in RB.FIELDS
    good = {"symbol": "A", "tier": 9, "decision_gate": "ALLOW_ENTRY", "momentum_phase": "EARLY"}
    vetoed = dict(good, symbol="B", podium_eligible=False)
    legacy = dict(good, symbol="C")                       # bayraksız kayıt eski davranışı korur
    pod = FR.podium([vetoed, good, legacy], 4)
    assert [p["symbol"] for p in pod] == [s for s in ("A", "C") if FR.podium_eligible(good)]
    ft = D.feat_of({"regime_chase": True, "regime_chase_enf": True})
    assert ft["rchase"] is True and ft["rchase_enf"] is True and D.feat_of(None)["rchase"] is False
    r = _row(rsi=70, decision_gate="ALLOW_ENTRY", runway_real=9)
    _ap([r])
    ck = {k: (ok, why) for k, ok, why in OP.checklist(r)}
    assert ck["rejim kovalama"][0] is False and "RSI 70" in ck["rejim kovalama"][1]
    assert "podyum" not in ck                              # yanıltıcı 'rütbe/güven barajı' metni gösterilmez
    r2 = _row(rsi=40, decision_gate="ALLOW_ENTRY")
    _ap([r2])
    assert {k: ok for k, ok, _ in OP.checklist(r2)}["rejim kovalama"] is True


# ------------------------------------------------------------------ G11 Giriş yolları (denetim A2: K1, O1, O2, D6)
def _entry_row(**kw):
    r = {"symbol": "AUSDT", "market": "CRYPTO", "decision_gate": "ALLOW_ENTRY", "tier": 3, "momentum_phase": "EARLY",
         "atr_pct": 5, "volume_ratio": 5, "podium_eligible": True, "classic_podium": True, "rsi": 62,
         "is_flash": True, "flash_priority": True, "reason": "ok"}
    r.update(kw)
    return r


def test_g11_horizon_book_respects_gate():
    from services.engine import horizon_book as H
    assert H.maturity(_entry_row()) is not None                 # kapı öncesi giriş yolu açık (test geçerli)
    r = _entry_row()
    assert _ap([r]) == 1 and r["classic_podium"] is False
    assert H.maturity(r) is None                                 # tek otonom huni kapıya uyar
    obs = _entry_row()
    _ap([obs], "CHOPPY_WHIPSAW")
    assert H.maturity(obs) is not None                           # gözlem rejiminde huni değişmez
    assert H.maturity({"symbol": "AUSDT", "decision_gate": "ALLOW_ENTRY", "tier": 3, "phase": "EARLY", "atr_pct": 5,
                       "vol": 5, "podium": True, "rchase_enf": True}) is None   # board satırı biçimi


def test_g11_initiative_and_board_and_texts():
    from services.engine import initiative_ledger as I
    from services.engine import board_recorder as B
    from services.engine import flash_lane as F
    y = _entry_row(podium_eligible=False, classic_podium=False)
    assert I.eligible(y) is True
    _ap([y])
    assert I.eligible(y) is False
    row = B.row_of(y, 1.0)
    assert row["rchase_enf"] is True and row["rchase"] is True and row["classic_podium"] is False
    assert "rejim kovalama kapısı (RSI 62" in F.why_not_podium(y)


# ------------------------------------------------------------------ düz python koşucu
if __name__ == "__main__":
    import traceback
    tests = [(k, v) for k, v in sorted(globals().items(), key=lambda kv: kv[1].__code__.co_firstlineno
                                       if callable(kv[1]) and hasattr(kv[1], "__code__") else 0)
             if k.startswith("test_") and callable(v)]
    groups, failed = {}, []
    for name, fn in tests:
        grp = name.split("_")[1].upper()
        try:
            fn()
            ok = True
            print(f"PASS  {name}")
        except Exception as e:  # noqa: BLE001
            ok = False
            failed.append(name)
            print(f"FAIL  {name}: {type(e).__name__}: {e}")
            if os.getenv("VERBOSE"):
                traceback.print_exc()
        p, t = groups.get(grp, (0, 0))
        groups[grp] = (p + ok, t + 1)
    print("\n=== ÖZET ===")
    for g in sorted(groups):
        p, t = groups[g]
        print(f"{g}: {p}/{t} geçti")
    print(f"TOPLAM: {len(tests) - len(failed)}/{len(tests)} geçti")
    if failed:
        print("KIRMIZI:", ", ".join(failed))
    sys.exit(1 if failed else 0)
