"""Davranış Atlası + Olasılık Alanı + Menzil Stopu testleri (düz assert): python tests/test_behavior_atlas.py"""
import os
import sys
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.engine import behavior_atlas as BA  # noqa: E402


def bars_flat(n, price=100.0, rng=2.0, t0=0):
    """Her bar: açılış=kapanış=price, yüksek/düşük ±rng/2 % (günlük aralık ~rng %)."""
    out = []
    for i in range(n):
        out.append([t0 + i * 3600000, price, price * (1 + rng / 200.0), price * (1 - rng / 200.0), price])
    return out


def test_adr_and_levels():
    b = bars_flat(24 * 20, rng=4.0)
    adr = BA.adr_at(b, len(b) - 1)
    assert abs(adr - 4.0) < 1e-6, adr
    lv = BA.range_levels(adr)
    assert lv["sl_pct"] == 2.4 and lv["tp_pct"] == 4.8, lv                  # 0.6/1.2 x ADR
    assert BA.range_levels(1.0)["sl_pct"] == BA.SL_MIN                      # alt sınır %1.6
    assert BA.range_levels(30.0)["sl_pct"] == BA.SL_MAX and BA.range_levels(30.0)["tp_pct"] == BA.TP_MAX
    assert BA.range_levels(2.0, -3.1)["sl_pct"] == 3.1                      # 6 sa MAE p80 tabanı
    assert BA.range_levels(None) is None and BA.adr_at(b[:30], 29) is None   # veri yoksa uydurma yok


def test_first_touch():
    b = bars_flat(40)
    b[5] = [b[5][0], 100, 103.5, 99.5, 101]                                 # +%3.5 dokunuş
    assert BA.first_touch(b, 2, 3.0, 2.0) == "TP"
    b[4] = [b[4][0], 100, 104, 97.0, 100]                                   # aynı barda ikisi -> SL
    assert BA.first_touch(b, 2, 3.0, 2.0) == "SL"
    assert BA.first_touch(bars_flat(40), 2, 3.0, 2.0) == "TO"
    assert BA.first_touch(bars_flat(10), 2, 3.0, 2.0) is None               # ufuk dolmadı


def test_build_no_lookahead():
    b = bars_flat(24 * 40)
    regimes = {int(x[0]): "YUKARI" for x in b}
    until = b[24 * 30][0]
    rec = BA.build_symbol("TESTUSDT", b, regimes, until_ms=until)
    assert rec and rec["bars"] == 24 * 30 + 1, rec and rec["bars"]          # until sonrası bar kullanılmaz
    assert rec["archetype"] == "CRYPTO_ALTCOIN_STANDARD"
    assert BA.archetype_of("NEAR_TRY") == "CRYPTO_L1_MAJOR" and BA.archetype_of("TIAUSDT") == "CRYPTO_HIGH_BETA"


def test_possibility_veto():
    rec = {"sl_pct": 2.0, "tp_pct": 4.0, "cells": {"AŞAĞI": {"TP": 5, "SL": 55, "TO": 10, "n": 70, "net_sum": -100.0}}}
    tcell = {"TP": 100, "SL": 300, "TO": 50, "n": 450}
    f = BA.possibility(rec, tcell, "AŞAĞI")
    assert f["veto"] is True and f["state"].startswith("ÇÖKTÜ"), f          # güçlü olumsuz kanıt -> çöker
    assert abs(f["breakeven"] - (2.4 / 6.0)) < 1e-3 and f["p_below_be"] >= 0.9
    good = {"sl_pct": 2.0, "tp_pct": 4.0, "cells": {"YUKARI": {"TP": 40, "SL": 25, "TO": 5, "n": 70, "net_sum": 30.0}}}
    g = BA.possibility(good, {"TP": 200, "SL": 200, "n": 400}, "YUKARI")
    assert g["veto"] is False and g["state"] == "SÜPERPOZİSYON", g
    few = {"sl_pct": 2.0, "tp_pct": 4.0, "cells": {"YUKARI": {"TP": 0, "SL": 8, "TO": 0, "n": 8}}}
    h = BA.possibility(few, None, "YUKARI")
    assert h["veto"] is False and h["state"] == "VERİ AZ", h                # az veride çöküş yok
    assert BA.possibility(None, None, "YUKARI") is None
    assert BA.enforced(f) is True, "AŞAĞI rejimde kanıtlı veto zorlanır"
    up = BA.possibility({"sl_pct": 2.0, "tp_pct": 4.0, "cells": {"YUKARI": rec["cells"]["AŞAĞI"]}}, tcell, "YUKARI")
    assert up["veto"] is True and BA.enforced(up) is False, "YUKARI'da veto yalnız gözlem"
    s = sum(f["dist"].values())
    assert abs(s - 1.0) < 0.01, f["dist"]                                   # süperpozisyon: üç sonucun dağılımı


def test_beta_cdf():
    assert abs(BA._beta_cdf(0.5, 2, 2) - 0.5) < 1e-3
    assert abs(BA._beta_cdf(0.3, 1, 1) - 0.3) < 1e-3


def test_range_reset_and_time_rules():
    from services.market_feed.live_stream import range_reset, _is_real_pos
    pos = NS(id="binance_tr_1_DYDX_TRY", symbol="DYDX_TRY", is_paper=False, is_binance_tr=True, entry_price=6.1015,
             stop_loss_price=6.0159, target_profit_price=6.3578, trailing_stop_activated=False, break_even_activated=False,
             partial_profit_taken=False, range_ts=0.0)
    assert _is_real_pos(pos) and not _is_real_pos(NS(id="SHADOW_X", is_paper=True))
    r = range_reset(pos, 6.031, {"sl_pct": 4.0, "tp_pct": 8.0}, now=1e9)
    assert r["changed"] and abs(pos.stop_loss_price - 6.1015 * 0.96) < 1e-6, pos.stop_loss_price   # genişledi (-%1.4 -> -%4)
    assert abs(pos.target_profit_price - 6.1015 * 1.08) < 1e-6 and pos.dx_init_sl == pos.stop_loss_price
    assert range_reset(pos, 6.031, {"sl_pct": 2.0, "tp_pct": 4.0}, now=1e9 + 3600) is None           # 24 sa dolmadan tekrar yok
    locked = NS(id="b", symbol="X_TRY", is_paper=False, is_binance_tr=True, entry_price=100.0, stop_loss_price=100.5,
                target_profit_price=105.0, trailing_stop_activated=True, break_even_activated=True, partial_profit_taken=True, range_ts=0.0)
    r2 = range_reset(locked, 103.0, {"sl_pct": 4.0, "tp_pct": 8.0}, now=1e9)
    assert locked.stop_loss_price == 100.5 and locked.target_profit_price == 105.0 and r2["locked"] and not r2["changed"]
    near = NS(id="c", symbol="Y_TRY", is_paper=False, tr_live=True, entry_price=100.0, stop_loss_price=95.0, target_profit_price=105.0,
              trailing_stop_activated=False, break_even_activated=False, partial_profit_taken=False, range_ts=0.0)
    range_reset(near, 98.2, {"sl_pct": 1.6, "tp_pct": 3.0}, now=1e9)
    assert near.stop_loss_price == 95.0, "yeni stop fiyata yapışık (98.4 >= 98.2*0.995) -> konmaz"

    from services.risk_engine import dynamic_exit as DX
    kw = dict(entry=100.0, price=100.1, peak=100.2, sl=96.0, tp=108.0, init_tp=108.0, init_sl=96.0, elapsed_min=200, max_hold_min=240,
              fuse=True, giveback=0.4)
    a = DX.manage(**kw)
    b = DX.manage(**kw, time_rules=False)
    assert "R3_TIME_DECAY" in a["rules"] and a["sl_changed"], a
    assert "R3_TIME_DECAY" not in b["rules"] and "R6_FAILED_BREAKOUT" not in b["rules"] and b["sl"] == 96.0, b


if __name__ == "__main__":
    for fn in (test_adr_and_levels, test_first_touch, test_build_no_lookahead, test_possibility_veto, test_beta_cdf,
               test_range_reset_and_time_rules):
        fn()
        print("OK", fn.__name__)
    print("TÜMÜ GEÇTİ")
