"""Flash önceliği testleri: python tests/test_flash_priority.py"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["USE_POSTGRES"] = "false"
os.environ["FEED_HEALTH_NO_THREAD"] = "1"

from services.engine import board_recorder as BR
from services.engine import flash_lane as FL
from services.engine import signal_map as SM


def it(sym, tier, key, **kw):
    d = {"symbol": sym, "market": "CRYPTO", "tier": tier, "rank_key": key, "confidence_score": key, "peak_drawdown_pct": 0.0, "decision_gate": "ALLOW_ENTRY"}
    d.update(kw)
    return d


def test_flash_priority_sorts_first_but_keeps_tier_score_order_inside_groups():
    from routers.market_router import _hysteresis_sort
    items = [it("TOPUSDT", 4, 90), it("MIDUSDT", 3, 70), it("F1USDT", 1, 40, flash_priority=True), it("F2USDT", 2, 55, flash_priority=True), it("LOWUSDT", 2, 30)]
    out = [x["symbol"] for x in _hysteresis_sort(items, "TESTMKT_PRIO")]
    assert out == ["F2USDT", "F1USDT", "TOPUSDT", "MIDUSDT", "LOWUSDT"], out
    off = [x["symbol"] for x in _hysteresis_sort([dict(i, flash_priority=False) for i in items], "TESTMKT_OFF")]
    assert off == ["TOPUSDT", "MIDUSDT", "LOWUSDT", "F2USDT", "F1USDT"] or off[0] == "TOPUSDT", "bayrak yoksa eski sıra (tier/skor)"


def test_vetoed_flash_row_cannot_stay_on_top():
    from routers.market_router import _hysteresis_sort
    items = [it("TOPUSDT", 4, 90, podium_eligible=True), it("VETOUSDT", 2, 60, flash_priority=True, podium_eligible=False),
             it("GOODFLASH", 2, 50, flash_priority=True, podium_eligible=True)]
    out = [x["symbol"] for x in _hysteresis_sort(items, "TESTMKT_VETO")]
    assert out[0] == "GOODFLASH" and out.index("VETOUSDT") > out.index("TOPUSDT"), out


def test_panic_and_trap_phases_are_not_flash():
    from services.engine.flash_lane import is_flash_row
    base = {"volume_ratio": 2.0, "cmf": 0.1, "xray_ratio": 1.2, "rsi": 50.0, "peak_drawdown_pct": 0.5, "mtf_raw": {"chg_1h": 1.0}}
    assert is_flash_row(dict(base)) is True
    assert is_flash_row(dict(base, momentum_phase="PANIC_DUMP")) is False
    assert is_flash_row(dict(base, phase="TRAP_DISTRIBUTION")) is False
    assert is_flash_row(dict(base, momentum_phase="LATE_MOMENTUM")) is True, "geç kalınmış flash kalır (flash bilerek geç yakalar)"


def test_classic_podium_flag_keeps_measurement_clean():
    flash_late = {"is_flash": True, "podium_eligible": True, "is_late_fomo": False, "flash_override": True, "classic_podium": False, "was_late": True}
    assert SM.signals_of(flash_late) == ["FLASH"], "flash önceliğiyle podyuma alınan satır 'yalnız-podyum' sayılmaz"
    both = {"is_flash": True, "podium_eligible": True, "is_late_fomo": False, "classic_podium": True}
    assert SM.signals_of(both) == ["FLASH", "PODYUM"]
    assert SM.signals_of({"podium_eligible": True, "is_late_fomo": False}) == ["PODYUM"], "eski kayıtlarda (classic_podium yok) eski mantık"


def test_lane_text_says_priority_override_and_why():
    row = {"symbol": "ERAUSDT", "market": "CRYPTO", "volume_ratio": 2.6, "cmf": 0.1, "rsi": 60, "peak_drawdown_pct": 0.1, "mtf_raw": {"chg_1h": 0.5},
           "decision_gate": "ALLOW_ENTRY", "rank_key": 60, "podium_eligible": True, "is_late_fomo": False, "flash_override": True, "classic_podium": False, "was_late": True}
    said = []
    ln = FL.FlashLane(emit=lambda c, s, m, l: said.append(m))
    snap = ln.update([row], now=5000.0)
    assert snap["items"][0]["flash_priority"] and not snap["items"][0]["main_podium"]
    assert "flash önceliğiyle podyumda" in said[0] and "geç kalınmış" in said[0], said[0]


def test_recorder_keeps_flash_rows_outside_top_n_and_records_flags():
    rec = BR.BoardRecorder(path=os.path.join(os.environ.get("TEMP", "."), "tmp_board_prio.jsonl")) if hasattr(BR, "BoardRecorder") else None
    far = it("FARUSDT", 1, 20, price=1.0, rank_index=99, decision_gate="BLOCKED", is_flash=True, flash_override=True, classic_podium=False, was_late=True)
    near = it("NEARUSDT", 2, 40, price=1.0, rank_index=99)
    sel = rec.select([far, near])
    assert [x["symbol"] for x in sel] == ["FARUSDT"], "flash satırı ilk-N dışında ve kapı kapalı da yazılır; sıradan satır yazılmaz"
    row = BR.row_of(far, 1.0)
    assert row["is_flash"] is True and row["flash_override"] is True and row["classic_podium"] is False and row["was_late"] is True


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
