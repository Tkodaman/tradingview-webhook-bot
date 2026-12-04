"""Rejime duyarlı kovalama kapısı: yalnız kanıtlı rejimde podyumdan çıkarır, diğerinde işaretler; ölçülmemiş alan neden üretmez."""
from services.engine import regime_chase_gate as G


def _row(**kw):
    r = {"symbol": "XUSDT", "market": "CRYPTO", "podium_eligible": True, "reason": "ok"}
    r.update(kw)
    return r


def test_enforced_regime_removes_hot_row():
    hot = _row(change_pct=3.2)
    cool = _row(change_pct=0.4, rsi=48)
    n = G.apply([hot, cool], regime="MEGA_BULL", gate_mode="auto")
    assert n == 1
    assert hot["podium_eligible"] is False and hot["regime_chase"] is True
    assert "REJİM KOVALAMA" in hot["reason"]
    assert cool["podium_eligible"] is True and cool["regime_chase"] is False


def test_observe_regime_only_marks():
    hot = _row(rsi_mtf=61)
    n = G.apply([hot], regime="PANIC_CRASH", gate_mode="auto")
    assert n == 0 and hot["podium_eligible"] is True and hot["regime_chase"] is True


def test_late_flags_count_and_flash_is_vetoed():
    r = _row(change_pct=0.1, rsi=40, was_late=True, flash_priority=True, flash_override=True)
    assert G.apply([r], regime="CHOPPY_WHIPSAW", gate_mode="auto") == 1
    assert r["flash_priority"] is False and r["flash_vetoed"] is True and "flash_override" not in r


def test_modes_and_scope():
    r1, r2 = _row(change_pct=5), _row(change_pct=5)
    assert G.apply([r1], regime="PANIC_CRASH", gate_mode="all") == 1
    assert G.apply([r2], regime="MEGA_BULL", gate_mode="off") == 0 and r2["podium_eligible"] is True
    nas = {"market": "NASDAQ", "change_pct": 9, "podium_eligible": True}
    rev = _row(change_pct=9, is_reversal=True)
    assert G.apply([nas, rev], regime="MEGA_BULL", gate_mode="all") == 0
    assert "regime_chase" not in nas and "regime_chase" not in rev


def test_unmeasured_fields_do_not_trigger():
    r = _row(change_pct=None, rsi="nan")
    G.apply([r], regime="MEGA_BULL", gate_mode="auto")
    assert r["regime_chase"] is False and r["podium_eligible"] is True


def test_evaluate_detects_consistent_regime():
    rows = []
    for i in range(400):
        hot = i % 3 == 0
        rows.append({"group": "CRYPTO", "opened_ts": 1_000 + i, "net_pct": -0.8 if hot else -0.3,
                     "ctx": {"chg_24h": 3.0 if hot else 0.1, "rsi": 50}, "council": {"regime": "MEGA_BULL"}})
    ev = G.evaluate(rows, min_n=300)
    assert ev["MEGA_BULL"]["supported"] is True and ev["MEGA_BULL"]["diff_halves"][0] < 0
