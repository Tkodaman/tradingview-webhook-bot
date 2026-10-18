"""Tez defteri + Baş Yargıç defteri testleri: python tests/test_thesis_and_cj_ledger.py"""
import json
import os
import sys
import tempfile
from types import SimpleNamespace as NS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["USE_POSTGRES"] = "false"
os.environ["FEED_HEALTH_NO_THREAD"] = "1"

from services.engine import cj_ledger as CJ
from services.engine import thesis_ledger as TL

ROW = {"symbol": "AAAUSDT", "price": 100.0, "momentum_phase": "ACCUMULATION", "rank_index": 3, "runway_real": 4.0, "tape_block": False,
       "tape": "NEUTRAL", "volume_ratio": 1.8, "rsi": 60, "is_late_fomo": False}


def test_conditions_only_when_true_at_entry():
    assert set(TL.conditions_for(ROW)) == set(TL.COND_IDS)
    weak = dict(ROW, rank_index=14, runway_real=1.0, volume_ratio=0.9, rsi=75, tape_block=True, is_late_fomo=True)
    assert TL.conditions_for(weak) == ["faz"], "girişte zaten sağlanmayan koşul eklenmez"
    assert TL.conditions_for({"symbol": "X"}) == [], "ölçülemeyen alan koşul uydurmaz"


def test_break_close_and_exit_gain():
    d = tempfile.mkdtemp()
    L = TL.ThesisLedger(os.path.join(d, "t.json"))
    pos = NS(id="P1", symbol="AAAUSDT", entry_price=100.0, is_paper=True, status="OPEN", quantity=1.0)
    assert L.open(pos) is False, "tahta satırı yokken kayıt açılmaz"
    L.observe([ROW])
    assert L.open(pos) is True
    L.observe([dict(ROW, price=101.0)], positions={"P1": pos})
    assert not L.data["entries"]["P1"]["broken"]
    L.observe([dict(ROW, price=101.0, volume_ratio=0.5, momentum_phase="DISTRIBUTION")], positions={"P1": pos}, now=2000.0)
    b = L.data["entries"]["P1"]["broken"]
    assert set(b) == {"hacim", "faz"} and b["hacim"]["pnl_pct"] == 1.0
    pos.status = "CLOSED_SL"
    L.observe([ROW], positions={}, history=[{"pos_id": "P1", "net_pnl": -2.0, "quantity": 1.0, "reason": "CLOSED_SL"}], now=3000.0)
    assert L.data["entries"]["P1"]["closed"]["net_pct"] == -2.0
    r = L.report()["conditions"]["hacim"]
    assert r["n_broken"] == 1 and abs(r["exit_gain_mean"] - ((1.0 - TL.COST_PCT) - (-2.0))) < 1e-6 and r["verdict"] == "kanıt yok"
    L2 = TL.ThesisLedger(os.path.join(d, "t.json"))
    assert "P1" in L2.data["entries"], "durum diskten yüklenir"


def test_cj_counterfactual_flip_and_report():
    cf = CJ.counterfactual(total=61.0, cj_score=90.0, weight=0.25, min_pass=60.0)
    assert cf["approved"] and not cf["approved_neutral"] and cf["flip"] and cf["shift"] == 10.0
    assert not CJ.counterfactual(70.0, 50.0, 0.25, 60.0)["flip"]
    p = os.path.join(tempfile.mkdtemp(), "cj.jsonl")
    CJ.record("AAAUSDT", 1.0, {"provider": "claude:ab12", "action": "BUY", "conf": 90, "score": 90}, 61.0, 0.25, 60.0, path=p)
    CJ.record("BBBUSDT", 1.0, {"provider": "yedek:gemini", "action": "WAIT", "conf": 50, "score": 50}, 61.0, 0.25, 60.0, path=p)
    CJ.record("CCCUSDT", 1.0, {"score": 50}, 40.0, 0.25, 60.0, path=p)
    g = CJ.report(p)["groups"]
    assert g["claude"]["flips"] == 1 and g["gemini"]["flips"] == 0 and g["yok"]["n"] == 1, g


if __name__ == "__main__":
    fails = 0
    for k, v in list(globals().items()):
        if k.startswith("test_") and callable(v):
            try:
                v()
                print("OK  ", k)
            except AssertionError as e:
                fails += 1
                print("FAIL", k, e)
    print("hata:", fails)
    sys.exit(1 if fails else 0)
