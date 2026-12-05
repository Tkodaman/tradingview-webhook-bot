import time

from services.data_ingestion import liquidity_tier as lt
from tools.real_cost_report import summarize


def _t(sym, qv, bid, ask, chg=1.0):
    return {"symbol": sym, "quoteVolume": qv, "priceChangePercent": chg, "bidPrice": bid, "askPrice": ask, "count": 5000}


def test_split_pairs_records_spreads_and_lookup():
    lt.split_pairs([_t("BTCUSDT", 9e8, 100.0, 100.01), _t("THINUSDT", 3e6, 1.0, 1.001), _t("TINYUSDT", 1e5, 1.0, 1.1)], lambda s: False)
    assert abs(lt.spread_of("BTCUSDT") - 0.01) < 1e-3
    assert lt.spread_of("BINANCE:BTCUSDT") == lt.spread_of("BTCUSDT")
    assert lt.spread_of("BTC/USD") == lt.spread_of("BTCUSDT")
    assert lt.spread_of("THINUSDT") is not None
    assert lt.spread_of("TINYUSDT") is None          # $2M altı kaydedilmez
    assert lt.spread_of("NOPEUSDT") is None


def test_spread_stale_after_an_hour():
    lt.split_pairs([_t("ETHUSDT", 9e8, 10.0, 10.001)], lambda s: False)
    assert lt.spread_of("ETHUSDT") is not None
    assert lt.spread_of("ETHUSDT", now=time.time() + 3601) is None


def test_split_pairs_main_thin_unchanged():
    r = lt.split_pairs([_t("BTCUSDT", 9e8, 100.0, 100.01)], lambda s: False)
    assert r["main"] == [{"symbol": "BTCUSDT", "chg": 1.0, "vol": 9e8}]


def test_summarize_real_cost():
    rows = [{"group": "CRYPTO", "spread0": 0.02, "pnl_pct": 0.5}, {"group": "CRYPTO", "spread0": 0.2, "pnl_pct": -0.5}]
    s = summarize(rows, fee=0.2, assumed=0.4)
    assert s["n"] == 2 and s["real_cost_mean"] == 0.31
    assert s["net_real_mean"] == round(0.0 - 0.31, 4)
    assert s["share_spread_gt_0_10"] == 0.5
    assert summarize([]) == {"n": 0}
