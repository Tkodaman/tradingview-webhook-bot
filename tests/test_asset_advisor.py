"""Varlık danışmanı testleri (düz assert): python tests/test_asset_advisor.py"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["USE_POSTGRES"] = "false"
os.environ["FEED_HEALTH_NO_THREAD"] = "1"

from services.engine import asset_advisor as AA

H, D = 3600_000, 86400_000


def hours(n, px=100.0, amp=1.0, drift=0.0):
    out = []
    for i in range(n):
        c = px * (1 + drift * i) * (1 + 0.01 * amp * ((i % 24) - 12) / 12)
        out.append([i * H, c, c * 1.004, c * 0.996, c])
    return out


def days(n, wick=1.0, px=100.0):
    return [[i * D, px, px * 1.02, px * (1 - wick / 100) - (0.5 if i % 10 == 0 else 0), px * 1.005] for i in range(n)]


def test_wick_stats_and_whales():
    w = AA.wick_stats(days(60, wick=1.0))
    assert w["n"] == 60 and 0.9 < w["low_p50"] < 1.1 and w["low_max"] > w["low_p80"]
    assert w["whale_n"] >= 1 and w["last_whale_ts"] is not None
    assert AA.wick_stats(days(5)) is None, "az veri: ölçüm yok"


def test_propose_moves_stop_beyond_daily_wick_and_flags_deep():
    lv = AA.propose({"adr": 3.0, "mae6_p80": -1.5}, {"low_p80": 2.5}, "CRYPTO")
    assert abs(lv["sl_pct"] - 2.75) < 1e-9, lv              # 2.5 x 1.1 > max(1.8, 1.5)
    assert lv["tp_pct"] >= 1.5 * lv["sl_pct"] - 0.01 and not lv["wick_deep"]
    deep = AA.propose({"adr": 3.0, "mae6_p80": -1.5}, {"low_p80": 8.0}, "CRYPTO")
    assert deep["wick_deep"] and deep["sl_pct"] == 6.0, deep
    st = AA.propose({"adr": 1.0, "mae6_p80": -0.3}, None, "NASDAQ")
    assert st["sl_pct"] == 0.8 and st["cost"] == 0.10, "hisse sınırları ve maliyeti ayrı"
    assert AA.propose({"adr": None}, None, "CRYPTO") is None
    assert 0 < lv["breakeven_p"] < 1


def test_base_rate_counts_and_regime_slice():
    h1 = hours(24 * 60, amp=2.0)
    rg = {int(b[0]): ("YUKARI" if (i // 240) % 2 else "AŞAĞI") for i, b in enumerate(h1)}
    br = AA.base_rate(h1, 1.5, 1.5, 0.4, rg, "YUKARI")
    assert br["all"]["n"] > 100 and 0 < br["regime"]["n"] < br["all"]["n"]
    assert abs(br["all"]["tp_pct"] + br["all"]["sl_pct"] + br["all"]["to_pct"] - 100) < 0.5


def test_today_falling_knife():
    dw = {"low_p90": 3.0}
    d1 = [[0, 100.0, 101.0, 90.0, 91.0]]
    assert AA.today_state(d1, 90.5, dw)["falling_knife"] is True
    assert AA.today_state(d1, 100.5, dw)["falling_knife"] is False


def test_decide_verdicts():
    lv = {"sl_pct": 2.0, "tp_pct": 3.0, "rr": 1.5, "cost": 0.4, "wick_deep": False}
    neg = {"all": {"n": 200, "tp_pct": 20, "sl_pct": 50, "to_pct": 30, "net_mean": -0.8, "t": -4.0}, "regime": {"n": 0}, "regime_now": "YUKARI"}
    d = AA.decide("CRYPTO", lv, neg, None, None, None, None, None, None, "YUKARI")
    assert d["verdict"] == "ALMA" and d["basis_label"] == "90 g", d
    pos = {"all": {"n": 200, "tp_pct": 50, "sl_pct": 20, "to_pct": 30, "net_mean": 0.6, "t": 3.0}, "regime": {"n": 0}}
    row = {"podium_eligible": True, "decision_gate": "ALLOW_ENTRY", "rank_index": 2}
    assert AA.decide("CRYPTO", lv, pos, {"chg_pct": 1.0, "range_pos": 0.5, "falling_knife": False}, row, None, 9.0, None, None, "YUKARI")["verdict"] == "AL"
    weak = {"all": {"n": 53, "tp_pct": 13, "sl_pct": 41, "to_pct": 46, "net_mean": 0.07, "t": 0.14}, "regime": {"n": 0}}
    assert AA.decide("NASDAQ", lv, weak, None, None, None, None, None, None, None)["verdict"] == "BEKLE", "zayıf kanıt AL değildir"
    bad_hist = {"arena": {"n": 4, "net_mean": -0.8, "win_pct": 0.0}}
    bh = AA.decide("CRYPTO", lv, pos, None, row, bad_hist, 9.0, None, None, "YUKARI")
    assert bh["verdict"] == "TEMKİNLİ AL" and bh["size_factor"] == 0.5, "tek varlığa özgü itiraz + pozitif taban oran: yarım sermaye"
    assert AA.decide("CRYPTO", lv, pos, {"chg_pct": 1.0, "range_pos": 0.5, "falling_knife": False}, row, None, 9.0, None, None, "AŞAĞI")["verdict"] == "AL",         "AŞAĞI rejim tek başına AL'i engellemez (ortak bağlam, ağırlık 0.5)"
    assert AA.decide("CRYPTO", lv, neg, None, row, bad_hist, 9.0, None, None, "AŞAĞI")["verdict"] == "ALMA", "sert olumsuz kanıt yine ALMA"
    assert AA.money(100.0, lv, pos["all"], 0.5)["suggested"] == 50.0
    mixed = AA.decide("CRYPTO", lv, pos, None, {"is_late_fomo": True}, None, 1.0, None, None, "AŞAĞI")
    assert mixed["verdict"] == "BEKLE", mixed
    assert AA.decide("CRYPTO", None, None, None, None, None, None, None, None, None)["verdict"] == "VERİ YOK"


def test_own_history_matches_try_and_usdt():
    closed = [{"symbol": "DYDXUSDT", "net_pct": -1.0, "learn": True}, {"symbol": "ABCUSDT", "net_pct": 2.0}]
    trades = [{"pos_id": "binance_tr_1_DYDX_TRY", "symbol": "DYDX_TRY", "side": "BUY", "entry_price": 6.1, "exit_price": 5.97}]
    h = AA.own_history("DYDX_TRY", closed, trades)
    assert h["arena"]["n"] == 1 and h["trades"]["n"] == 1 and h["trades"]["last"][0]["real"] is True


def test_money():
    m = AA.money(1000, {"tp_pct": 3.0, "sl_pct": 2.0, "cost": 0.4}, {"n": 50, "net_mean": -0.2})
    assert m == {"capital": 1000, "win": 26.0, "loss": -24.0, "expected": -2.0}
    assert AA.money(0, {"tp_pct": 3}, None) is None


def test_advise_end_to_end_with_fake_data():
    def kl(sym, interval, start=None, limit=1000):
        return days(limit if interval == "1d" else 26, wick=1.2)

    def hrs(sym, n):
        return hours(24 * n, amp=1.5)

    adv = AA.AssetAdvisor(klines=kl, hours=hrs)
    t = adv.advise("ABC_TRY", capital=500, live_price=None, context={"row": None, "history": None, "arms": None})
    assert t["ok"] and t["market"] == "CRYPTO" and "USDT paritesi" in t["source"], t.get("error")
    assert t["price"] is None and t["prices"] is None and t["price_ccy"] == "TRY", "TRY çiftine USDT fiyatı yazılmaz"
    a = adv.advise("ABCUSDT", capital=500, live_price=None, context={"row": None, "history": None, "arms": None})
    assert a["levels"]["sl_pct"] > 0 and a["prices"]["sl"] < a["price"] < a["prices"]["tp"] and a["price_ccy"] == "USDT"
    assert a["decision"]["verdict"] in ("AL", "TEMKİNLİ AL", "BEKLE", "ALMA") and a["money"]["capital"] == 500
    b = adv.advise("ABCUSDT", capital=500)
    assert b["age_s"] >= 0, "önbellekten"
    short = AA.AssetAdvisor(klines=lambda *a, **k: days(3), hours=lambda s, n: hours(30))
    assert short.advise("XYZUSDT")["ok"] is False


def test_comment_is_dynamic_and_grounded():
    lv = {"sl_pct": 6.0, "tp_pct": 12.0, "rr": 2.0, "cost": 0.4, "wick_deep": False, "breakeven_p": 0.36}
    br = {"regime_now": "AŞAĞI", "regime": {"n": 127, "tp_pct": 8.7, "sl_pct": 15.0, "to_pct": 76.4, "net_mean": 0.35, "t": 0.8}, "all": {"n": 300}}
    arms = {"n_picks": 306, "arms": [{"id": "A0", "all": {"n": 306, "net_mean": -0.55, "t": -9.16}}]}
    hist = {"arena": {"n": 4, "net_mean": -0.87, "win_pct": 25.0}}
    dec = AA.decide("CRYPTO", lv, br, {"chg_pct": 0.9, "range_pos": 0.45, "falling_knife": False}, {"decision_gate": "ALLOW_ENTRY"}, hist, 1.4, arms, None, "AŞAĞI")
    m = AA.money(100.0, lv, dec["basis"], dec.get("size_factor", 1.0))
    c = AA.comment_of("CRYPTO", dec, lv, None, {"decision_gate": "ALLOW_ENTRY"}, hist, 1.4, arms, "AŞAĞI", m)
    assert dec["verdict"] == "BEKLE" and c, dec["verdict"]
    txt = c["summary"]
    assert "127 örnekte" in txt and "t=0.8" in txt and "-0.55" in txt and "yalnız %12" in txt.replace("hedefin yalnız %12'ına", "yalnız %12") and "BTC 7 günlük" in txt, txt
    assert any("BTC" in u for u in c["unlock"]) and any("tepeyi" in u for u in c["unlock"]) and any("arena" in u for u in c["unlock"]), c["unlock"]
    assert AA.comment_of("CRYPTO", {"verdict": "VERİ YOK"}, lv, None, None, None, None, None, None, None) is None
    assert AA.comment_of("CRYPTO", dec, None, None, None, None, None, None, None, None) is None, "seviye yoksa yorum uydurulmaz"


def test_darwin_cash_stance_is_shared_context_not_veto():
    lv = {"sl_pct": 2.0, "tp_pct": 3.0, "rr": 1.5, "cost": 0.4, "wick_deep": False}
    pos = {"all": {"n": 200, "tp_pct": 50, "sl_pct": 20, "to_pct": 30, "net_mean": 0.6, "t": 3.0}, "regime": {"n": 0}}
    row = {"podium_eligible": True, "decision_gate": "ALLOW_ENTRY", "rank_index": 2}
    tod = {"chg_pct": 1.0, "range_pos": 0.5, "falling_knife": False}
    base = AA.decide("CRYPTO", lv, pos, tod, row, None, 9.0, None, None, "YUKARI")
    cash = AA.decide("CRYPTO", lv, pos, tod, row, None, 9.0, None, None, "YUKARI", stance="NAKİT")
    assert base["verdict"] == "AL" and cash["verdict"] == "AL" and cash["soft"] == base["soft"] + 0.5, (base["soft"], cash["soft"])
    assert any("NAKİT" in r["t"] for r in cash["reasons"] if r["k"] == "con")
    both = AA.decide("CRYPTO", lv, pos, tod, row, None, 9.0, None, None, "AŞAĞI", stance="NAKİT")
    assert both["verdict"] != "AL", "aşağı rejim + Darwin NAKİT birlikte AL vermez"
    mom = AA.decide("CRYPTO", lv, pos, tod, row, None, 9.0, None, None, "YUKARI", stance="MOM")
    assert mom["soft"] == base["soft"] and any("MOM" in r["t"] for r in mom["reasons"] if r["k"] == "info")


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
