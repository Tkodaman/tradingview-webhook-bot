"""Sinyal haritası + sinyal defteri testleri: python tests/test_signal_ledger.py
Testler gerçek data/signal_ledger.json'a YAZMAZ (geçici dosya)."""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["USE_POSTGRES"] = "false"
os.environ["FEED_HEALTH_NO_THREAD"] = "1"

from services.engine import signal_ledger as SLm
from services.engine import signal_map as SM


def board(**kw):
    r = {"vol": 3.4, "xr": 1.46, "chg": 1.1, "cmf": 0.17, "rsi": 55, "peak_dd": 0.3, "chg_1h": 0.4, "podium": False, "late": True}
    r.update(kw)
    return r


def test_signal_map_names_three_independent_definitions():
    assert SM.signals_of(board()) == ["MUAZZAM", "FLASH"]
    assert SM.signals_of(board(vol=2.0)) == ["FLASH"], "hacim 3x altı muazzam değil"
    assert SM.signals_of(board(xr=1.05, cmf=0.01)) == [], "XR<1.2 ve kurumsal onay yok"
    assert SM.signals_of(board(chg=-0.2, chg_1h=-0.1)) == [], "düşen varlık fırsat değil"
    assert SM.signals_of({"podium_eligible": True, "is_late_fomo": False}) == ["PODYUM"]
    assert SM.signals_of({"podium_eligible": True, "is_late_fomo": True}) == [], "geç kalınmış podyum sayılmaz"
    assert SM.combo_of({}) == "sinyal yok"
    assert SM.signals_of({"is_flash": True, "podium_eligible": False}) == ["FLASH"], "köprü satırı: hazır bayrak okunur"


def test_context_text_states_other_signals_and_missing_row():
    assert "karşılaştırılamadı" in SM.context_text(None)
    t = SM.context_text({"rank_index": 7, "podium_eligible": False, "is_late_fomo": True, "is_flash": True, "momentum_phase": "LATE_MOMENTUM",
                         "runway_real": 3.2, "decision_gate": "ALLOW_ENTRY"})
    assert "ana podyumda değil (sıra 7)" in t and "geç kalınmış" in t and "Flash: evet" in t and "yol %3.2" in t, t
    assert "ana podyuma uygun (sıra 2)" in SM.context_text({"rank_index": 2, "podium_eligible": True, "is_late_fomo": False})


def test_ledger_records_dedupes_labels_with_real_candle_shape_and_reports_clusters():
    d = tempfile.mkdtemp()
    t0 = 1_700_000_000.0

    def fake(sym, ts, n):                      # 5 dk mumlar: ilk mum %4.5 yukarı (TP) / ya da %3 aşağı (SL)
        px = 100.0
        if sym == "UPUSDT":
            return [(int(ts * 1000), px, px * 1.05, px, px * 1.04)] + [(0, px, px, px, px)] * 40
        return [(int(ts * 1000), px, px, px * 0.97, px * 0.98)] + [(0, px, px, px, px)] * 40
    L = SLm.SignalLedger(os.path.join(d, "s.json"), fetch=fake)
    row = {"podium_eligible": False, "is_late_fomo": True, "rank_index": 9, "momentum_phase": "LATE_MOMENTUM"}
    assert L.record("MUAZZAM", "UPUSDT", 100.0, row, now=t0, extra={"volume_ratio": 3.4, "xray_ratio": 1.4, "change_pct": 1.0})
    assert not L.record("MUAZZAM", "UPUSDT", 100.0, row, now=t0 + 600), "1 sa içinde aynı olay tekrar yazılmaz"
    assert L.record("FLASH", "UPUSDT", 100.0, row, now=t0 + 600), "farklı tür ayrı olay"
    assert L.record("MUAZZAM", "DNUSDT", 100.0, None, now=t0)
    assert not L.record("MUAZZAM", "BTCTRY", 100.0, None, now=t0), "etiket kaynağı Binance USDT"
    ev = L.data["events"]
    assert ev[0]["signals"] == ["MUAZZAM"] and ev[0]["late"] and ev[0]["row_known"] and ev[2]["row_known"] is False
    assert L.resolve(now=t0 + 100) == 0, "3 sa dolmadan etiketlenmez"
    assert L.resolve(now=t0 + 4 * 3600) == 3
    up = [e for e in L.data["events"] if e["symbol"] == "UPUSDT"]
    assert all(e["outcome"]["outcome"] == "TP" for e in up) and [e for e in L.data["events"] if e["symbol"] == "DNUSDT"][0]["outcome"]["outcome"] == "SL"
    rep = L.report()
    assert rep["events"] == 3 and rep["labeled"] == 3 and rep["concordance"]["muazzam_events"] == 1 and rep["concordance"]["router_called_late"] == 1
    assert rep["by_kind"]["MUAZZAM"]["n"] == 2 and rep["by_kind"]["MUAZZAM"]["verdict"] == "kanıt yok", "n<30: hüküm yok"
    assert rep["by_cluster"]["MUAZZAM"]["n"] == 2 and rep["by_cluster"]["FLASH"]["n"] == 1, "olayın kendisi her zaman o sinyaldir (satır olmasa da)"
    L2 = SLm.SignalLedger(os.path.join(d, "s.json"), fetch=fake)
    assert len(L2.data["events"]) == 3, "diskten yüklenir"


def test_production_hooks_do_not_write_in_tests():
    """flash_lane/pipeline emit= verilince (test yolu) gerçek defter yazılmaz."""
    from services.engine import flash_lane as FL
    before = len(SLm.signal_ledger.data["events"])
    ln = FL.FlashLane(emit=lambda *a: None)
    ln.update([{"symbol": "AAAUSDT", "market": "CRYPTO", "price": 1.0, "volume_ratio": 2.6, "cmf": 0.1, "rsi": 60, "peak_drawdown_pct": 0.1,
                "mtf_raw": {"chg_1h": 0.5}, "decision_gate": "ALLOW_ENTRY"}], now=1000.0)
    assert len(SLm.signal_ledger.data["events"]) == before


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
