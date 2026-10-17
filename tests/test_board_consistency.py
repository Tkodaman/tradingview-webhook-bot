"""Panel tutarlılığı testleri (düz assert): python tests/test_board_consistency.py
- 'Dinamik Hedef Takibi' mesajı paneldeki listeyle aynı kaynaktan (rank_bridge.top) beslenir; karantinalı/bayat satır gösterilmez.
- Öğrenme eğrisi gölge arena arşivinden NET ve kayan pencereli; kayıt yoksa sahte eğri üretilmez.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.engine import rank_bridge as RB  # noqa: E402
from services.engine import learning_curve as LC  # noqa: E402


def test_rank_bridge_top():
    RB.clear()
    rows = [
        {"symbol": "AAAUSDT", "market": "CRYPTO", "rank_index": 2, "podium_eligible": True, "confidence_score": 70},
        {"symbol": "BBBUSDT", "market": "CRYPTO", "rank_index": 1, "podium_eligible": False, "confidence_score": 90},
        {"symbol": "TIAUSDT", "market": "CRYPTO", "rank_index": 3, "podium_eligible": True, "confidence_score": 60},
        {"symbol": "CCCUSDT", "market": "CRYPTO", "rank_index": 4, "podium_eligible": True, "confidence_score": 50},
    ]
    RB.publish(rows, now=1000.0)
    pod = RB.top(3, eligible_only=True, exclude={"TIAUSDT"}, now=1010.0)
    assert [r["symbol"] for r in pod] == ["AAAUSDT", "CCCUSDT"], pod
    head = RB.top(2, eligible_only=False, now=1010.0)
    assert [r["symbol"] for r in head] == ["BBBUSDT", "AAAUSDT"], head
    assert RB.top(3, now=1000.0 + 500) == [], "bayat yayın: başka sıralama uydurulmaz"
    RB.clear()


def test_learning_curve_no_fake():
    out = LC.build_learning_curve([])
    assert out["learning_curve"] == [] and out["data_source"] == "NO_DATA" and out["sample_count"] == 0, out


def test_arena_curve_rolling_net():
    rows = []
    for i in range(60):
        win = i >= 50                                      # son 10 işlem kazançlı (net +)
        rows.append({"symbol": "X", "market_group": "CRYPTO", "pnl_pct": 2.0 if win else -0.5,
                     "closed_at": f"2026-10-17 {i // 60:02d}:{i % 60:02d}:00 UTC"})
    out = LC.build_arena_curve(rows)
    assert out["data_source"] == "SHADOW_ARENA_NET" and out["sample_count"] == 60, out["data_source"]
    last = out["learning_curve"][-1]
    assert last["n"] == LC.WINDOW and abs(last["win_rate"] - 20.0) < 0.01, last          # son 50'nin 10'u kazanç
    first = out["learning_curve"][0]
    assert first["n"] == 1 and first["win_rate"] == 0.0, first
    # brüt +0.1 maliyetten küçük -> net zarar (kazanç sayılmaz)
    tiny = [{"market_group": "CRYPTO", "pnl_pct": 0.1, "closed_at": f"2026-10-17 01:{i:02d}"} for i in range(12)]
    assert LC.build_arena_curve(tiny)["learning_curve"][-1]["win_rate"] == 0.0


def test_arena_curve_fallback():
    out = LC.build_arena_curve([{"pnl_pct": 1.0, "closed_at": "2026-10-17 01:00"}],
                               [{"pnl_pct": 1.0, "timestamp": "2026-10-17 01:00"}, {"pnl_pct": -1.0, "timestamp": "2026-10-17 02:00"}])
    assert out["data_source"] == "RECORDED_TRADE_HISTORY" and out["learning_curve"][-1]["win_rate"] == 50.0, out


def test_recorder_keeps_surge_outside_top_n():
    from services.engine.board_recorder import BoardRecorder
    br = BoardRecorder(path=os.devnull, top_n=30)
    base = {"market": "CRYPTO", "price": 1.0, "decision_gate": "ALLOW_ENTRY"}
    metis = dict(base, symbol="METISUSDT", rank_index=45, decision_gate="BLOCKED", is_late_fomo=True,
                 volume_ratio=4.0, mtf_raw={"chg_1h": 4.6, "chg_4h": 4.6}, rsi=71)
    calm = dict(base, symbol="CALMUSDT", rank_index=45, volume_ratio=0.8, mtf_raw={"chg_1h": 0.1})
    blocked = dict(base, symbol="BLKUSDT", rank_index=3, decision_gate="BLOCKED", volume_ratio=1.0, mtf_raw={})
    top = dict(base, symbol="TOPUSDT", rank_index=2, volume_ratio=1.0, mtf_raw={})
    sel = [r["symbol"] for r in br.select([metis, calm, blocked, top])]
    assert sel == ["METISUSDT", "TOPUSDT"], sel
    from services.engine.board_recorder import row_of
    assert row_of(metis, 1.0)["surge"] is True and row_of(top, 1.0)["surge"] is False


def test_surge_scanner():
    from services.data_ingestion import surge_scanner as SS
    pairs = [{"symbol": "METISUSDT", "vol": 24_000_000}, {"symbol": "CALMUSDT", "vol": 24_000_000},
             {"symbol": "DUMPUSDT", "vol": 24_000_000}, {"symbol": "NOVOLUSDT", "vol": 0}]
    mini = [  # 24 sa ortalaması saatte 1M: METIS 4M (4x) + %4.6 -> seçilir
        {"symbol": "METISUSDT", "openPrice": "4.0", "lastPrice": "4.184", "quoteVolume": "4000000"},
        {"symbol": "CALMUSDT", "openPrice": "1.0", "lastPrice": "1.002", "quoteVolume": "800000"},
        {"symbol": "DUMPUSDT", "openPrice": "1.0", "lastPrice": "0.95", "quoteVolume": "5000000"},     # hacimli düşüş: sıçrama değil
        {"symbol": "NOVOLUSDT", "openPrice": "1.0", "lastPrice": "1.2", "quoteVolume": "1"},          # 24 sa hacmi yok: ölçülemez
        {"symbol": "BADUSDT", "openPrice": "x"},
    ]
    picks = SS.scan(pairs, fetch=lambda syms: mini)
    assert [p["symbol"] for p in picks] == ["METISUSDT"], picks
    assert picks[0]["vol_ratio_1h"] == 4.0 and picks[0]["chg_1h"] == 4.6, picks[0]

    def boom(_):
        raise OSError("ağ yok")
    assert SS.scan(pairs, fetch=boom) == [] and "ağ yok" in SS.snapshot()["error"]


def test_chase_filter():
    from services.engine import chase_filter as CF
    rows = [{"symbol": f"S{i}USDT", "podium_eligible": True, "reason": "r", "mtf_raw": {"chg_1h": float(i) / 10}} for i in range(10)]
    rows.append({"symbol": "NOMEAS", "podium_eligible": True, "mtf_raw": {}})          # ölçülmemiş: dokunulmaz
    assert CF.ENFORCE is False, "gözlem modu: podyum değişmez (öz-denetim)"
    n = CF.apply(rows)
    blocked = [r["symbol"] for r in rows if r.get("chase_block")]
    assert blocked == ["S8USDT", "S9USDT"] and n == 0, blocked                          # en güçlü %20 işaretli, podyum aynı
    assert rows[9]["podium_eligible"] is True
    CF.ENFORCE = True
    try:
        rows2 = [{"symbol": f"S{i}USDT", "podium_eligible": True, "reason": "r", "mtf_raw": {"chg_1h": float(i) / 10}} for i in range(10)]
        assert CF.apply(rows2) == 2 and rows2[9]["podium_eligible"] is False and rows2[9]["reason"].startswith("🏃 KOVALAMA")
    finally:
        CF.ENFORCE = False
    assert rows[0]["podium_eligible"] is True and rows[-1]["podium_eligible"] is True
    few = [{"podium_eligible": True, "mtf_raw": {"chg_1h": 5.0}} for _ in range(5)]
    assert CF.apply(few) == 0 and all(r["podium_eligible"] for r in few), "az satırda eşik yok"
    neg = [{"podium_eligible": True, "mtf_raw": {"chg_1h": -float(i)}} for i in range(1, 12)]
    assert CF.apply(neg) == 0, "düşüşte olan 'kovalama' sayılmaz"


if __name__ == "__main__":
    for fn in (test_rank_bridge_top, test_learning_curve_no_fake, test_arena_curve_rolling_net, test_arena_curve_fallback,
               test_recorder_keeps_surge_outside_top_n, test_surge_scanner, test_chase_filter):
        fn()
        print("OK", fn.__name__)
    print("TÜMÜ GEÇTİ")
