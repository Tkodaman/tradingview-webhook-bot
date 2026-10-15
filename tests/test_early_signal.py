"""Erken sinyal kanıtları testleri (düz assert): python tests/test_early_signal.py"""
import logging, os, sys, tempfile, types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
m = types.ModuleType("core.logger"); m.logger = logging.getLogger("t"); sys.modules["core.logger"] = m

from services.engine import early_signal as ES
from services.engine import darwin_arena_rotation as R


def rows(n, med, btc=None, bad=0):
    out = [{"symbol": f"A{i}USDT", "market": "CRYPTO", "chg_4h": med + (i - n / 2) * 0.01} for i in range(n)]
    if btc is not None:
        out.append({"symbol": "BTCUSDT", "market": "CRYPTO", "chg_4h": btc})
    for i in range(bad):
        out[i]["chg_4h"] = -abs(med) - 1
    return out


def test_tape_states():
    assert ES.tape_state(rows(20, 0.1))["CRYPTO"]["state"] == "NEUTRAL"
    assert ES.tape_state(rows(20, 0.6))["CRYPTO"]["state"] == "RISK_ON"
    assert ES.tape_state(rows(20, -1.2))["CRYPTO"]["state"] == "RISK_OFF"
    assert ES.tape_state(rows(20, 0.1, btc=-2.0))["CRYPTO"]["state"] == "RISK_OFF", "BTC sert düşüşü tek başına RISK_OFF"
    assert ES.tape_state(rows(5, -3.0))["CRYPTO"]["state"] == "UNKNOWN", "kesit küçükse kapı uygulanmaz"
    assert ES.tape_state([{"symbol": "X", "market": "CRYPTO", "chg_4h": None}]) == {}, "ölçülemeyen veri sayılmaz"


def test_tape_gate_and_rs():
    off = {"state": "RISK_OFF", "median_4h": -1.2}
    rs_good = ES.relative_strength(-0.4, off)
    assert rs_good == 0.8 and ES.tape_blocks(off, rs_good) is False
    assert ES.tape_blocks(off, ES.relative_strength(-1.1, off)) is True
    assert ES.tape_blocks(off, None) is True, "RISK_OFF'ta rölatif güç kanıtı yoksa geçmez"
    assert ES.tape_blocks({"state": "NEUTRAL"}, None) is False and ES.tape_blocks({"state": "UNKNOWN"}, None) is False
    assert ES.rs_points(None) == 0.0 and ES.rs_points(10) == 3.0 and ES.rs_points(-10) == -3.0 and ES.rs_points(1.0) == 1.5


def test_squeeze_own_history_and_xsec_fallback():
    t = ES.SqueezeTracker(None)
    for i in range(60):                                        # 5 dk adımlarla 5 sa
        t.record("AAAUSDT", 0.05 - (0.0004 * i if i > 30 else 0), now=1000 + i * 300)
    cur = 0.05 - 0.0004 * 59
    ev = t.evidence("AAAUSDT", cur)
    assert ev["src"] == "OWN" and ev["ok"] is True and ev["pct"] <= 0.3 and ev["minutes"] >= 30, ev
    wide = t.evidence("AAAUSDT", 0.05)
    assert wide["ok"] is False and wide["pct"] > 0.5
    # geçmiş yok: akran kesiti
    xs = [0.01 + 0.001 * i for i in range(30)]
    assert t.evidence("NEWUSDT", 0.011, xs)["src"] == "XSEC" and t.evidence("NEWUSDT", 0.011, xs)["ok"] is True
    assert t.evidence("NEWUSDT", 0.035, xs)["ok"] is False
    assert t.evidence("NEWUSDT", 0.011, [0.01] * 30)["ok"] is None, "sabit kesit bilgi taşımaz"
    assert t.evidence("NEWUSDT", None, xs)["ok"] is None and t.evidence("NEWUSDT", 0.01, None)["ok"] is None


def test_squeeze_persistence():
    d = tempfile.mkdtemp()
    p = os.path.join(d, "sq.json")
    a = ES.SqueezeTracker(p)
    for i in range(30):
        a.record("BBBUSDT", 0.02 + i * 0.0001, now=5000 + i * 300)
    a.save()
    b = ES.SqueezeTracker(p)
    assert b.coverage() == {"symbols": 1, "ready": 1}


def test_catalyst_tristate():
    assert ES.catalyst({"muazzam": True}, None) is True
    assert ES.catalyst(None, {"volr_5": 1.5, "cmf_15": 0.05}) is True
    assert ES.catalyst(None, {"volr_5": 0.8, "cmf_15": 0.05}) is False
    assert ES.catalyst({"muazzam": False}, {"volr_5": 1.5, "cmf_15": -0.01}) is False
    assert ES.catalyst(None, {}) is None and ES.catalyst(None, None) is None


def test_exit_plan_from_volatility():
    calm = ES.exit_plan(0.5, "CRYPTO")
    wild = ES.exit_plan(2.5, "CRYPTO")
    assert calm["sl_pct"] < wild["sl_pct"] and calm["tp_pct"] < wild["tp_pct"]
    for pl in (calm, wild):
        assert pl["tp_pct"] >= pl["sl_pct"] * 1.6 - 0.011 and pl["max_hold_min"] > 0
    assert ES.exit_plan(1.5, "CRYPTO", True)["tp_pct"] > ES.exit_plan(1.5, "CRYPTO", False)["tp_pct"], "sıkışma kanıtlıysa hedef geniş"
    assert wild["tp_pct"] <= 6.0 and ES.exit_plan(None, "CRYPTO") is None and ES.exit_plan(0, "CRYPTO") is None
    assert wild["tp_pct"] < 7.0, "düz adaya sabit %7 hedef verilmez"


def test_loss_autopsy_tags():
    A = R.DarwinArenaRotation._autopsy
    late = {"group": "CRYPTO", "ctx": {"chg_1h": 1.9, "chg_4h": 1.0}, "feat": {}, "tp_pct": 4, "sl_pct": 2, "mfe_pct": 0.1, "outcome": "SL"}
    assert "LATE_ENTRY" in A(late) and "NEVER_WORKED" in A(late)
    tape = {"group": "CRYPTO", "ctx": {}, "feat": {"catalyst": False, "squeeze_pct": 0.8}, "btc_ret_pct": -1.1, "tp_pct": 4, "sl_pct": 2,
            "mfe_pct": 2.7, "outcome": "SL"}
    tg = A(tape)
    assert {"TAPE_DOWN", "NO_CATALYST", "NO_SQUEEZE", "GAVE_BACK"} <= set(tg) and "NEVER_WORKED" not in tg
    assert A({"group": "NASDAQ", "ctx": {}, "feat": {}, "tp_pct": 3, "sl_pct": 1, "mfe_pct": 0.5, "outcome": "TIMEOUT"}) == ["TIMEOUT_FLAT"]
    assert A({"group": "BIST", "ctx": {}, "feat": {}, "tp_pct": 3, "sl_pct": 1, "mfe_pct": 0.5, "outcome": "TRAIL_STOP"}) == ["UNEXPLAINED"]


def test_calibration_hint_requires_evidence():
    h = R.DarwinArenaRotation._calibration_hint([{"tier": 1}] * 5)
    assert len(h) == 1 and "yetersiz kanıt" in h[0]
    many = [{"tier": 1, "squeeze_pct": 0.6, "rs_4h": 0.2} for _ in range(25)]
    h = R.DarwinArenaRotation._calibration_hint(many)
    assert any("gevşetilebilir" in x for x in h) and any("rölatif gücü" in x for x in h)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
