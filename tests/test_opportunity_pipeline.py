"""Fırsat olgunlaşma hattı testleri (düz assert): python tests/test_opportunity_pipeline.py"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["USE_POSTGRES"] = "false"
os.environ["FEED_HEALTH_NO_THREAD"] = "1"

from services.engine import opportunity_pipeline as OP


def row(sym="SOLUSDT", **kw):
    r = {"symbol": sym, "market": "CRYPTO", "decision_gate": "ALLOW_ENTRY", "is_late_fomo": False, "chase_block": False, "tape_block": False,
         "pfield": {"veto": False}, "runway_real": 6.0, "podium_eligible": True, "entry_ready": True, "is_market_open": True,
         "rank_index": 1, "tier": 2, "confidence_score": 62.0, "change_pct": 1.1}
    r.update(kw)
    return r


def test_stages_and_missing_text_with_real_numbers():
    assert OP.assess(row())["stage"] == "GİRİŞE HAZIR" and OP.assess(row())["proximity"] == 100
    a = OP.assess(row(entry_ready=False))
    assert a["stage"] == "RAMAK KALA" and "tutunma" in a["missing"][0], a
    b = OP.assess(row(is_late_fomo=True, change_pct=5.2, podium_eligible=False, entry_ready=False))
    assert b["stage"] == "RAMAK KALA" and "gün %+5.2" in b["missing"][0], "podyum yalnız temel kapılar geçince sorulur"
    c = OP.assess(row(runway_real=2.4, runway_wall=2.6, chase_block=True))
    assert c["stage"] == "OLGUNLAŞIYOR" and any("yol %2.4 < %4" in m and "direnç %2.6" in m for m in c["missing"]), c
    d = OP.assess(row(tape_block=True, tape="RISK_OFF", chase_block=True, is_late_fomo=True,
                      pfield={"veto": True, "p_tp_first": 0.12, "breakeven": 0.4, "n": 128}))
    assert d["stage"] == "İZLEMEDE" and any("P(hedef önce) %12 < başabaş %40 (n=128)" in m for m in d["missing"]), d


def test_no_stage_without_data_closed_market_or_reversal():
    assert OP.assess(row(decision_gate="DATA_BLOCKED")) is None, "veri yoksa aşama uydurulmaz"
    assert OP.assess(row(is_market_open=False)) is None, "kapalı piyasa (ör. hafta sonu NASDAQ) hatta girmez"
    assert OP.assess(row(is_reversal=True)) is None
    u = OP.assess(row(runway_real=None))
    assert u["stage"] == "GİRİŞE HAZIR" and "yol" in u["unknown"], "ölçülemeyen yol bloklamaz ama bilinmiyor diye işaretlenir"


def test_emits_only_on_stage_change_and_summary():
    said = []
    p = OP.OpportunityPipeline(emit=lambda cat, sym, msg, lvl: said.append((cat, sym, msg, lvl)))
    t = 1_000_000.0
    p.update([row("AAAUSDT", is_late_fomo=True, chase_block=True, tape_block=True)], now=t)
    assert not [x for x in said if x[1] == "AAAUSDT"], "ilk görülen İZLEMEDE varlık sessiz"
    p.update([row("AAAUSDT", is_late_fomo=True, chase_block=True, tape_block=True)], now=t + 10)
    p.update([row("AAAUSDT", is_late_fomo=True)], now=t + 20)
    ram = [x for x in said if x[1] == "AAAUSDT"]
    assert len(ram) == 1 and "RAMAK KALA" in ram[0][2] and ram[0][3] == "WARNING", ram
    p.update([row("AAAUSDT", is_late_fomo=True)], now=t + 30)
    assert len([x for x in said if x[1] == "AAAUSDT"]) == 1, "aşama değişmedikçe tekrar yok"
    p.update([row("AAAUSDT")], now=t + 40)
    hz = [x for x in said if x[1] == "AAAUSDT"]
    assert "GİRİŞE HAZIR" in hz[-1][2] and "kanıt kapısıyla kapalı" in hz[-1][2], "hazır aşaması gerçek alımın kapalı olduğunu söyler"
    s = OP.summary_text(p.get())
    assert s.startswith("Hazır 1") and "AAAUSDT" in s
    assert any(x[1] == "GLOBAL" for x in said), "özet satırı akışa yazılır"


def test_radar_tag_and_blocker_summary():
    p = OP.OpportunityPipeline(emit=lambda *a: None)
    snap = p.update([row("BBBUSDT", chase_block=True, tape_block=True, is_late_fomo=True)], now=5.0, radar={"BBBUSDT": 1.25})
    assert snap["items"][0]["radar_score"] == 1.25
    assert "en çok bloklayan: geç kalma 1" in OP.summary_text(snap), OP.summary_text(snap)
    assert "FIRSAT HATTI" in OP.context_text(snap)
    assert "bayat" in OP.context_text(None)


def test_runway_threshold_is_parameter_default_unchanged():
    assert OP.MIN_RUNWAY == 4.0 and OP.runway_min() == 4.0, "varsayılan eşik eski davranış (%4)"
    assert OP.assess(row(runway_real=3.2))["stage"] == "RAMAK KALA", "varsayılanda 3.2 yetmez"
    lo = OP.assess(row(runway_real=3.2), min_runway=3.0)
    assert lo["stage"] == "GİRİŞE HAZIR" and "yol" not in lo["missing_keys"], "eşik 3'e indirilince yol geçer"
    assert OP.assess(row(runway_real=2.9), min_runway=3.0)["stage"] == "RAMAK KALA", "eşiğin altı hâlâ bloklar"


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
