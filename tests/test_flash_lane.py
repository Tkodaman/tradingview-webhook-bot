"""Flash yarışı testleri: python tests/test_flash_lane.py"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["USE_POSTGRES"] = "false"
os.environ["FEED_HEALTH_NO_THREAD"] = "1"

from services.engine import flash_lane as FL


def row(sym="ERAUSDT", **kw):
    r = {"symbol": sym, "market": "CRYPTO", "volume_ratio": 2.6, "cmf": 0.10, "xray_ratio": 1.0, "rsi": 61.0, "peak_drawdown_pct": 0.1,
         "mtf_raw": {"chg_1h": 0.5}, "decision_gate": "ALLOW_ENTRY", "rank_key": 60, "rank_index": 7, "podium_eligible": False, "is_late_fomo": True}
    r.update(kw)
    return r


def test_definition_matches_auto_runner_gate_and_never_invents():
    assert FL.is_flash_row(row())
    assert not FL.is_flash_row(row(volume_ratio=1.7)) and not FL.is_flash_row(row(rsi=73)) and not FL.is_flash_row(row(peak_drawdown_pct=2.6))
    assert not FL.is_flash_row(row(mtf_raw={"chg_1h": -0.1})), "kırmızı mum flash değil"
    assert not FL.is_flash_row(row(cmf=0.01, xray_ratio=1.0)), "kurumsal onay yok"
    assert FL.is_flash_row(row(cmf=None, xray_ratio=1.2)), "XR yeter"
    assert not FL.is_flash_row({k: v for k, v in row().items() if k != "rsi"}), "alan yoksa False"
    assert FL.is_flash_row({"vol": 2.0, "cmf": 0.1, "rsi": 50, "peak_dd": 0.5, "chg_1h": 0.2}), "tahta kaydı alan adları"


def test_lane_ranks_explains_and_recommends_once_with_cooldown():
    said = []
    ln = FL.FlashLane(emit=lambda c, s, m, l: said.append((c, s, m, l)))
    rows = [row("AAAUSDT", rank_key=50), row("BBBUSDT", rank_key=80, podium_eligible=True, is_late_fomo=False), row("CCCUSDT", volume_ratio=1.0),
            row("DDDUSDT", decision_gate="DATA_BLOCKED")]
    snap = ln.update(rows, now=1000.0)
    assert [i["symbol"] for i in snap["items"]] == ["BBBUSDT", "AAAUSDT"], "sıra rank_key"
    assert snap["items"][0]["main_podium"] and not snap["items"][1]["main_podium"]
    assert "geç kalınmış" in snap["items"][1]["why_not_podium"]
    assert len(said) == 2 and "ana podyumda değil" in [m for _, s, m, _ in said if s == "AAAUSDT"][0]
    assert "kanıtı henüz yok" in said[0][2], "kâr iddiası yok"
    ln.update(rows, now=1100.0)
    assert len(said) == 2, "30 dk içinde tekrar öneri yok"
    ln.update(rows, now=1000.0 + FL.EMIT_COOLDOWN_S + 1)
    assert len(said) == 4
    assert FL.summary_text(ln.get()).startswith("Flash Yarışı: 2 aday")


if __name__ == "__main__":
    fails = 0
    for k, v in list(globals().items()):
        if k.startswith("test_") and callable(v):
            try:
                v(); print("OK  ", k)
            except AssertionError as e:
                fails += 1; print("FAIL", k, e)
    print("hata:", fails)
    sys.exit(1 if fails else 0)
