"""Ufuklu otonom defter testleri (düz assert): python tests/test_horizon_book.py"""
import logging, os, sys, tempfile, types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"
m_ = types.ModuleType("core.logger"); m_.logger = logging.getLogger("t"); sys.modules["core.logger"] = m_

from services.engine import horizon_book as H

NOW = 1_800_000_000.0


def bars(atr=3.0, n=60, price=100.0):
    hi, lo, cl = [], [], []
    for i in range(n):
        c = price
        hi.append(c * (1 + atr / 200.0)); lo.append(c * (1 - atr / 200.0)); cl.append(c)
    return {"h": hi, "l": lo, "c": cl}


def row(sym="XUSDT", market="CRYPTO", **kw):
    d = {"symbol": sym, "market": market, "decision_gate": "ALLOW_ENTRY", "tier": 2, "volume_ratio": 4.0, "xray_ratio": 1.5, "change_pct": 2.0,
         "price": 100.0, "rank_key": 5.0, "momentum_phase": "ACCUMULATION"}
    d.update(kw)
    return d


def fresh(atr=3.0):
    d = tempfile.mkdtemp()
    return H.HorizonBook(data_dir=d, bars_fn=lambda s, m: bars(atr), open_fn=lambda s, m: True), d


def test_levels_scale_with_horizon_and_keep_net_rr():
    pl = H.plan_levels(3.0, 0.4)
    assert pl["DAILY"]["sl_pct"] < pl["WEEKLY"]["sl_pct"] < pl["MONTHLY"]["sl_pct"]
    for h, v in pl.items():
        assert (v["tp_pct"] - 0.4) / (v["sl_pct"] + 0.4) >= H.MIN_NET_RR - 1e-6, (h, v)
        lo, hi = H.SL_BOUNDS[h]
        assert lo <= v["sl_pct"] <= hi and v["trail_pct"] >= 0.3
    assert H.stats_from_bars([1.0] * 5, [1.0] * 5, [1.0] * 5) is None, "az veri = seviye yok"


def test_choose_horizon_uses_real_runway_only():
    pl = H.plan_levels(3.0, 0.4)
    assert H.choose_horizon(pl, None) == "DAILY", "ölçülmemiş yol uydurulmaz"
    assert H.choose_horizon(pl, pl["WEEKLY"]["tp_pct"]) == "WEEKLY"
    assert H.choose_horizon(pl, 0.5) == "DAILY"


def test_entry_requires_bot_signal_no_veto_and_data():
    b, _ = fresh()
    ticks = {"XUSDT": {"price": 100.0}}
    assert not b.consider([row(volume_ratio=1.0)], ticks, NOW), "MUAZZAM/FLASH sinyali yok"
    assert not b.consider([row(pfield={"veto": True})], ticks, NOW), "olasılık vetosu"
    assert not b.consider([row(momentum_phase="PANIC_DUMP")], ticks, NOW), "çöküş fazı"
    assert not b.consider([row(market="BIST")], ticks, NOW), "BIST kapsam dışı"
    nodata, _ = fresh(); nodata.bars_fn = lambda s, m: None
    assert not nodata.consider([row()], ticks, NOW), "günlük veri yok = işlem yok"
    got = b.consider([row()], ticks, NOW)
    assert len(got) == 1 and got[0]["horizon"] == "DAILY" and "MUAZZAM" in got[0]["signals"]
    assert not b.consider([row()], ticks, NOW + 5), "aynı sembol tekrar alınmaz"


def test_quota_per_market():
    b, _ = fresh()
    rows = [row(f"C{i}USDT", rank_key=10 - i) for i in range(6)]
    ticks = {r["symbol"]: {"price": 100.0} for r in rows}
    got = b.consider(rows, ticks, NOW)
    assert len(got) == H.MAX_OPEN_PER_MARKET


def test_dynamic_trailing_only_tightens_and_breakeven():
    b, d = fresh()
    p = b.consider([row()], {"XUSDT": {"price": 100.0}}, NOW)[0]
    sl0, arm = p["sl0"], p["trail_arm_pct"]
    b.step({"XUSDT": {"price": 100 * (1 + 0.5 * sl0 / 100 + 0.01)}}, NOW + 60)
    assert p["be_done"] and p["stop_pct"] >= p["cost"], "başabaş çekme"
    b.step({"XUSDT": {"price": 100 * (1 + (arm + 1.0) / 100)}}, NOW + 120)
    st1 = p["stop_pct"]
    assert p["armed"] and st1 > p["cost"]
    b.step({"XUSDT": {"price": 100 * (1 + (arm + 0.3) / 100)}}, NOW + 180)
    assert p["stop_pct"] == st1, "stop geri gevşemez"
    done = b.step({"XUSDT": {"price": 100 * (1 + (st1 - 0.05) / 100)}}, NOW + 240)
    assert done and done[0]["outcome"] == "TRAIL_STOP" and done[0]["net_pct"] > 0
    assert os.path.exists(os.path.join(d, "horizon_book_closed.jsonl"))


def test_tp_extension_then_timeout_and_sl_gap_cap():
    b, _ = fresh()
    p = b.consider([row()], {"XUSDT": {"price": 100.0}}, NOW)[0]
    tp = p["tp_pct"]
    b.step({"XUSDT": {"price": 100 * (1 + 0.95 * tp / 100)}}, NOW + 60)
    assert p["tp_ext"] == 1 and p["tp_pct"] > tp, "hedefe yaklaşınca TP uzar"
    done = b.step({"XUSDT": {"price": 100.0}}, NOW + p["hold_s"] + 10)
    assert done and done[0]["outcome"] in ("TIMEOUT", "TRAIL_STOP", "BE_STOP"), done
    c, _ = fresh()
    q = c.consider([row()], {"XUSDT": {"price": 100.0}}, NOW)[0]
    done = c.step({"XUSDT": {"price": 100 * (1 - 0.30)}}, NOW + 60)             # -%30 tek tik
    assert done[0]["outcome"] == "SL" and done[0]["pnl_pct"] >= -(q["sl0"] + max(H.GAP_CAP_PCT, 0.5 * q["sl0"])) - 1e-6
    assert "XUSDT" in c.state["cooldown"], "kayıp sonrası soğuma"


def test_pause_after_loss_streak():
    b, _ = fresh()
    for i in range(H.PAUSE_AFTER_LOSSES):
        sym = f"S{i}USDT"
        b.consider([row(sym)], {sym: {"price": 100.0}}, NOW + i)
        b.step({sym: {"price": 90.0}}, NOW + i + 30)
    assert b.state["pause_until"] > NOW
    assert not b.consider([row("ZUSDT")], {"ZUSDT": {"price": 100.0}}, NOW + 100), "duraklamada giriş yok"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
