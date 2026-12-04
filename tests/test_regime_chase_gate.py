"""Rejime duyarlı kovalama kapısı v2: MEGA_BULL'da yalnız RSI>55 / geç (late_override) zorlanır; diğer rejim ve bileşenler işaretlenir."""
from services.engine import regime_chase_gate as G

T0 = 1_764_900_000.0


def _row(**kw):
    r = {"symbol": "XUSDT", "market": "CRYPTO", "podium_eligible": True, "reason": "ok"}
    r.update(kw)
    return r


def test_mega_bull_removes_rsi_and_late_only():
    G.reset_state()
    hot, late, chg, wide, cool = (_row(symbol="A", rsi=61), _row(symbol="B", rsi=40, late_override=True),
                                  _row(symbol="C", rsi=40, change_pct=4.0), _row(symbol="D", rsi=40, is_late_fomo=True),
                                  _row(symbol="E", rsi=48, change_pct=0.4))
    n = G.apply([hot, late, chg, wide, cool], regime="MEGA_BULL", gate_mode="auto", now=T0)
    assert n == 2
    assert hot["podium_eligible"] is False and hot["regime_chase_enf"] is True and hot["entry_ready"] is False
    assert "REJİM KOVALAMA" in hot["reason"] and late["podium_eligible"] is False
    assert chg["podium_eligible"] is True and chg["regime_chase"] is True and chg["regime_chase_enf"] is False
    assert wide["podium_eligible"] is True and wide["regime_chase_why"] == ["geç(geniş)"]
    assert cool["podium_eligible"] is True and cool["regime_chase"] is False


def test_choppy_and_panic_only_mark():
    G.reset_state()
    a, b = _row(rsi_mtf=61, late_override=True), _row(rsi=70)
    assert G.apply([a], regime="CHOPPY_WHIPSAW", now=T0, latch=False) == 0
    assert G.apply([b], regime="PANIC_CRASH", now=T0, latch=False) == 0
    assert a["podium_eligible"] is True and a["regime_chase"] is True and b["podium_eligible"] is True


def test_flash_is_vetoed_in_enforced_regime():
    G.reset_state()
    r = _row(rsi=40, late=True, flash_priority=True, flash_override=True)
    assert G.apply([r], regime="MEGA_BULL", gate_mode="auto", now=T0) == 1
    assert r["flash_priority"] is False and r["flash_vetoed"] is True and "flash_override" not in r


def test_modes_and_scope():
    G.reset_state()
    r1, r2, r3 = _row(rsi=60), _row(rsi=60), _row(change_pct=5)
    assert G.apply([r1], regime="PANIC_CRASH", gate_mode="all", now=T0, latch=False) == 1
    assert G.apply([r2], regime="MEGA_BULL", gate_mode="off", now=T0, latch=False) == 0 and r2["podium_eligible"] is True
    assert G.apply([r3], regime="PANIC_CRASH", gate_mode="all", now=T0, latch=False) == 0   # 24s hiçbir modda zorlanmaz
    nas = {"market": "NASDAQ", "rsi": 90, "podium_eligible": True}
    rev = _row(rsi=90, is_reversal=True)
    assert G.apply([nas, rev], regime="MEGA_BULL", gate_mode="all", now=T0) == 0
    assert "regime_chase" not in nas and "regime_chase" not in rev


def test_regime_latch_and_rsi_hysteresis():
    G.reset_state()
    assert G.apply([_row(symbol="Q", rsi=60)], regime="MEGA_BULL", now=T0) == 1
    r = _row(symbol="Z", rsi=62)
    assert G.apply([r], regime="TRENDING_BULL", now=T0 + 600) == 1          # kilit sürüyor
    assert "kilidi, şimdi TRENDING_BULL" in r["reason"]
    assert G.apply([_row(symbol="Z2", rsi=62)], regime="TRENDING_BULL", now=T0 + 600 + G.LATCH_S + 1) == 0
    G.reset_state()
    assert G.apply([_row(symbol="H", rsi=60)], regime="MEGA_BULL", now=T0) == 1
    assert G.apply([_row(symbol="H", rsi=54)], regime="MEGA_BULL", now=T0 + 60) == 1   # soğuma bekleniyor
    assert G.apply([_row(symbol="H", rsi=52.5)], regime="MEGA_BULL", now=T0 + 120) == 0
    assert G.apply([_row(symbol="H", rsi=54)], regime="MEGA_BULL", now=T0 + G.HOLD_S + 1) == 0


def test_unmeasured_and_text_flags():
    G.reset_state()
    r = _row(change_pct=None, rsi="nan", late="false", late_override="0")
    G.apply([r], regime="MEGA_BULL", gate_mode="auto", now=T0)
    assert r["regime_chase"] is False and r["podium_eligible"] is True


def test_evaluate_detects_consistent_regime_and_skips_flash():
    rows = []
    for i in range(400):
        hot = i % 3 == 0
        rows.append({"group": "CRYPTO", "opened_ts": 1_000 + i * 600, "net_pct": -0.8 if hot else -0.3, "cycle_id": str(i // 4),
                     "ctx": {"chg_24h": 0.1, "rsi": 60 if hot else 50}, "council": {"regime": "MEGA_BULL"}})
    rows.append({"group": "CRYPTO", "opened_ts": 5, "net_pct": 99, "flash_slot": True, "ctx": {"rsi": 70},
                 "council": {"regime": "MEGA_BULL"}})
    ev = G.evaluate(rows, min_n=300, boot=50)
    m = ev["MEGA_BULL"]
    assert m["n"] == 400 and m["supported"] is True and m["diff_halves"][0] < 0 and m["boot_ci"][1] < 0
