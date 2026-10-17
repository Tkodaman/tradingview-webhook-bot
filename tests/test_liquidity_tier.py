"""İnce likidite katmanı testleri (düz assert): python tests/test_liquidity_tier.py"""
import os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"

from services.data_ingestion import liquidity_tier as LT


def tk(sym, qv, chg=2.0, bid=1.000, ask=1.001, count=5000):
    return {"symbol": sym, "quoteVolume": str(qv), "priceChangePercent": str(chg), "bidPrice": str(bid), "askPrice": str(ask), "count": count}


def no_junk(_):
    return False


def test_main_threshold_unchanged_and_thin_band():
    out = LT.split_pairs([tk("AUSDT", 6e6), tk("BUSDT", 5e6), tk("CUSDT", 3e6), tk("DUSDT", 2e6), tk("EUSDT", 1.99e6)], no_junk)
    assert [p["symbol"] for p in out["main"]] == ["AUSDT", "BUSDT"], "5M ve üstü ana havuz"
    assert [p["symbol"] for p in out["thin"]] == ["CUSDT", "DUSDT"], "2M-5M ince katman; 2M altı hiç girmez"


def test_thin_audit_spread_trades_and_unmeasured():
    wide = tk("WUSDT", 3e6, bid=1.0, ask=1.01)          # makas ~%1
    few = tk("FUSDT", 3e6, count=300)
    nobook = {"symbol": "NUSDT", "quoteVolume": "3e6", "priceChangePercent": "2", "count": 9000}
    out = LT.split_pairs([wide, few, nobook, tk("GUSDT", 3e6)], no_junk)
    assert [p["symbol"] for p in out["thin"]] == ["GUSDT"]
    assert out["thin_rejected"] == {"makas_genis": 1, "islem_az": 1, "makas_olculemedi": 1}, out["thin_rejected"]


def test_junk_and_bad_rows_skipped_and_main_not_audited():
    out = LT.split_pairs([tk("PEPEUSDT", 9e6), {"symbol": "XUSDT", "quoteVolume": "oops"}, tk("BIGUSDT", 9e6, bid=1.0, ask=1.5, count=1)],
                         lambda s: s.startswith("PEPE"))
    assert [p["symbol"] for p in out["main"]] == ["BIGUSDT"], "ana havuz kapısı eskisi gibi: makas/işlem denetimi yok, junk elenir"


def test_pick_thin_corridor_order_and_cap():
    pairs = [{"symbol": f"T{i}", "chg": 2.0, "vol": 2e6 + i * 1e5} for i in range(10)]
    pairs += [{"symbol": "UP", "chg": 9.0, "vol": 4.9e6}, {"symbol": "FLAT", "chg": 0.1, "vol": 4.9e6}]
    got = LT.pick_thin(pairs)
    assert len(got) == LT.THIN_MAX_SLOTS and got[0]["symbol"] == "T9"
    assert all(g["symbol"] not in ("UP", "FLAT") for g in got), "koridor dışı (aşırı sıçramış/yatay) girmez"


def test_slots_scale_with_evidence_only():
    import random
    rnd = random.Random(1)
    assert LT.slots_for([]) == LT.THIN_MAX_SLOTS and LT.slots_for([1.0] * 29) == LT.THIN_MAX_SLOTS, "n<30: temel kota"
    good = [0.8 + rnd.gauss(0, 0.5) for _ in range(60)]
    bad = [-0.8 + rnd.gauss(0, 0.5) for _ in range(60)]
    noise = [1.0, -1.0] * 30                      # ortalama 0: kanıt yok
    assert LT.slots_for(good) > LT.THIN_MAX_SLOTS and LT.slots_for(good) <= LT.SLOTS_CEIL
    assert LT.slots_for(bad) == LT.SLOTS_FLOOR
    assert LT.slots_for(noise) == LT.THIN_MAX_SLOTS, "anlamsız örnek kotayı oynatmaz"
    assert LT.slots_for([0.5] * 40) == LT.THIN_MAX_SLOTS, "sıfır varyans: ölçülemez"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
