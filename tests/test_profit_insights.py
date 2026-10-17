"""Kâr teşhisi testleri (düz assert): python tests/test_profit_insights.py"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"
os.environ["FEED_HEALTH_NO_THREAD"] = "1"

from services.engine import profit_insights as PI


def test_waterfall_arena_cost_eats_profit():
    closed = [{"pnl_pct": 0.3, "net_pct": -0.1}, {"pnl_pct": 1.0, "net_pct": 0.6}, {"pnl_pct": -0.5, "net_pct": -0.9},
              {"pnl_pct": 0.2, "net_pct": -0.2, "learn": False}, {"pnl_pct": None, "net_pct": None}]
    w = PI.waterfall_arena(closed)
    assert w["n"] == 3, "öğrenmeye girmeyen ve ölçülemeyen satır sayılmaz"
    assert w["gross_avg_pct"] == round((0.3 + 1.0 - 0.5) / 3, 3) and w["net_avg_pct"] == round((-0.1 + 0.6 - 0.9) / 3, 3)
    assert abs(w["cost_avg_pct"] - 0.4) < 1e-9
    assert w["gross_win_pct"] == 66.7 and w["net_win_pct"] == 33.3 and w["eaten_by_cost"] == 1
    assert w["verdict"] == "kanıt yok", "n<30"
    assert PI.waterfall_arena([]) == {"n": 0}


def test_waterfall_trades_percent_not_currency_and_split():
    hist = [
        {"pos_id": "binance_tr_1_DYDX_TRY", "side": "BUY", "entry_price": 6.1015, "exit_price": 5.971, "quantity": 944.43463, "net_pnl": -140.35},
        {"pos_id": "POS-METISUSDT-1", "side": "BUY", "entry_price": 4.1033, "exit_price": 4.02, "quantity": 24.370628, "net_pnl": -2.33},
        {"pos_id": "POS-X", "side": "BUY", "entry_price": 0, "exit_price": 1, "quantity": 1, "net_pnl": 1},      # ölçülemez
    ]
    real = PI.waterfall_trades(hist, real_only=True)
    assert real["n"] == 1 and real["gross_avg_pct"] == round((5.971 / 6.1015 - 1) * 100, 3)
    assert abs(real["net_avg_pct"] - (-140.35 / (6.1015 * 944.43463) * 100)) < 1e-3
    assert 0.25 < real["cost_avg_pct"] < 0.35, real   # DYDX: kayıtlı maliyet ~%0.30 (bacak başına %0.15)
    paper = PI.waterfall_trades(hist, real_only=False)
    assert paper["n"] == 1
    assert PI.waterfall_trades(hist)["n"] == 2
    short = PI.trade_pct({"side": "SELL", "entry_price": 100, "exit_price": 90, "quantity": 1, "net_pnl": 9.6})
    assert abs(short["gross_pct"] - 10.0) < 1e-9


def row(sym, gate="ALLOW_ENTRY", late=False, podium=True, ready=True, market="CRYPTO", **kw):
    d = {"symbol": sym, "market": market, "decision_gate": gate, "is_late_fomo": late, "podium_eligible": podium, "entry_ready": ready, "tier": 2}
    d.update(kw)
    return d


def test_funnel_stages_and_reasons():
    rows = [row("A"), row("B", gate="DATA_BLOCKED"), row("C", gate="WAIT"), row("D", gate="BLOCKED", tape_block=True),
            row("E", late=True), row("F", podium=False, pfield={"veto": True}), row("G", podium=False, chase_block=True),
            row("H", podium=False, tier=1), row("I", ready=False), row("J"), row("K", market="NASDAQ")]
    f = PI.funnel(rows, ["A"], "CRYPTO")
    n = {s["stage"]: s["n"] for s in f["stages"]}
    assert n == {"Havuz": 10, "Veri tamam": 9, "Kapı açık": 7, "Geç kalınmamış": 6, "Podyuma uygun": 3, "Giriş hazır": 2, "Pozisyonda": 1}, n
    d = {s["stage"]: s["drops"] for s in f["stages"]}
    assert d["Veri tamam"] == {"veri eksik/bayat": 1}
    assert d["Kapı açık"] == {"bekle (koşul olgunlaşmadı)": 1, "piyasa yönü (tape)": 1}
    assert d["Podyuma uygun"] == {"olasılık alanı vetosu": 1, "kovalama işareti": 1, "aşama 1 (podyum için yetersiz)": 1}
    assert d["Pozisyonda"] == {"kota/risk/nakit ya da henüz alınmadı": 1}
    assert PI.funnel(rows, [], "NASDAQ")["stages"][0]["n"] == 1


def test_evidence_counter_and_verdicts():
    closed = [{"net_pct": 0.5 + (i % 3) * 0.1, "thin": True} for i in range(31)] + [{"net_pct": -0.2, "fill": True, "late": True}] * 5
    ev = {e["key"]: e for e in PI.evidence(closed)}
    assert ev["thin"]["n"] == 31 and ev["thin"]["verdict"] == "pozitif" and ev["thin"]["progress_pct"] == 100.0
    assert ev["fill_late"]["n"] == 5 and ev["fill_late"]["verdict"] == "kanıt yok" and ev["fill_late"]["progress_pct"] == round(500 / 30, 1)
    assert ev["surge_slot"]["n"] == 0 and ev["surge_slot"]["net_avg_pct"] is None
    neg = PI.evidence([{"net_pct": -0.5 - (i % 2) * 0.1} for i in range(40)])
    assert {e["key"]: e for e in neg}["elite"]["verdict"] == "negatif"
    noise = PI.evidence([{"net_pct": x} for x in [1.0, -1.0] * 20])
    assert {e["key"]: e for e in noise}["elite"]["verdict"] == "belirsiz"


def test_cost_guard_flags_thin_targets_only_for_candidates():
    rows = [row("A", plan={"tp_pct": 0.9}), row("B", plan={"tp_pct": 2.0}), row("C", plan={"tp_pct": 0.5}, podium=False, ready=False),
            row("D"), row("E", plan={"tp_pct": 0.3}, market="NASDAQ")]
    cost_of = lambda m: 0.4 if m == "CRYPTO" else 0.1
    g = PI.cost_guard(rows, cost_of)
    assert [x["symbol"] for x in g] == ["A"], g     # B yeterli (5x), C aday değil, D planı yok, E hisse maliyetinin 3x'i
    assert g[0]["ratio"] == 2.25 and g[0]["net_if_tp_pct"] == 0.5


def test_context_text_is_honest_when_empty():
    txt = PI.context_text({"waterfall_arena": {"n": 0}, "waterfall_real": {"n": 0}, "waterfall_paper": {"n": 0},
                           "cost_source": {"kind": "varsayım"}, "funnel": [], "evidence": [], "cost_guard": [], "feed_health": None})
    assert "veri yok" in txt and "canlı matris bayat/yok" in txt and "uyarı yok" in txt and "VERİ AKIŞI: bilinmiyor" in txt


def test_feed_text_does_not_call_warmup_healthy():
    assert PI.feed_text(None) == "bilinmiyor"
    assert PI.feed_text({"ok": True, "bad": [], "states": {"TV_CRYPTO": "ISINMA", "TV_US": "ISINMA"}}).startswith("henüz doğrulanmadı")
    assert PI.feed_text({"ok": True, "bad": [], "states": {"TV_CRYPTO": "OK", "NASDAQ_FRESH": "BEKLEMEDE"}}) == "1 kaynak sağlıklı; NASDAQ_FRESH beklemede"
    assert PI.feed_text({"ok": False, "bad": ["BINANCE_XRAY"], "states": {}}) == "BAYAT kaynak: BINANCE_XRAY"


def test_thoughts_only_from_measured_numbers():
    assert PI.thoughts({"evidence": [], "cost_guard": [], "waterfall_arena": {"n": 0}}) == [], "boş veride düşünce yok"
    s = {"evidence": [{"label": "İnce", "n": 4, "need": 30, "net_avg_pct": -0.12, "t": None, "verdict": "kanıt yok"}],
         "cost_guard": [{"symbol": "A", "tp_pct": 0.9, "cost_pct": 0.4}],
         "waterfall_arena": {"n": 50, "gross_avg_pct": 0.1, "cost_avg_pct": 0.4, "net_avg_pct": -0.3, "eaten_by_cost": 12},
         "cost_source": {"kind": "varsayım"}}
    th = {t["category"]: t for t in PI.thoughts(s)}
    assert "İnce 4/30 (net %-0.12)" in th["🧪 Kanıt Sayacı"]["message"] and "hüküm yok" in th["🧪 Kanıt Sayacı"]["message"]
    assert "A (TP %0.9 / maliyet %0.4)" in th["💸 Maliyet Bekçisi"]["message"]
    assert "12 işlem brütte kârlıyken" in th["💸 Maliyet Gerçeği"]["message"] and th["💸 Maliyet Gerçeği"]["level"] == "WARNING"


def test_mae_mfe_normalizes_to_targets_and_classifies():
    closed = [
        {"mae_pct": -1.0, "mfe_pct": 0.1, "tp_pct": 2.0, "sl_pct": 1.0, "win": False, "net_pct": -1.4},    # önce ters (x=1), hedefe yok
        {"mae_pct": -0.2, "mfe_pct": 1.2, "tp_pct": 2.0, "sl_pct": 1.0, "win": False, "net_pct": -0.3},    # yarı yola vardı, kaybetti
        {"mae_pct": 0.1, "mfe_pct": 2.4, "tp_pct": 2.0, "sl_pct": 1.0, "win": True, "net_pct": 1.6},       # hedef aşıldı (y=1.2)
        {"mae_pct": -0.5, "mfe_pct": 0.0, "tp0": 1.0, "sl0": 1.0, "tp_pct": 9, "sl_pct": 9, "win": False},  # tp0/sl0 önce gelir
        {"mae_pct": None, "mfe_pct": 1, "tp_pct": 1, "sl_pct": 1},                                          # ölçülemez
        {"mae_pct": -0.1, "mfe_pct": 0.1, "tp_pct": 1, "sl_pct": 1, "learn": False},                        # öğrenmeye girmez
    ]
    m = PI.mae_mfe(closed)
    assert m["n"] == 4, m
    xs = [(p["x"], p["y"]) for p in m["points"]]
    assert xs == [(1.0, 0.05), (0.2, 0.6), (0.0, 1.2), (0.5, 0.0)], xs
    assert m["never_close_pct"] == 50.0 and m["reached_half_pct"] == 50.0
    assert m["adverse_first_pct"] == 50.0 and m["gave_back_pct"] == 25.0
    assert PI.mae_mfe([])["n"] == 0


def test_pfield_points_and_breakeven():
    rows = [{"symbol": "A", "pfield": {"p_tp_first": 0.2, "breakeven": 0.36, "veto": True, "n": 40}},
            {"symbol": "B", "pfield": {"p_tp_first": 0.5, "breakeven": 0.4}},
            {"symbol": "C", "pfield": {}}, {"symbol": "D"}]
    pf = PI.pfield_points(rows)
    assert pf["n"] == 2 and pf["above_breakeven"] == 1 and pf["vetoed"] == 1


class _Pos:
    def __init__(self, **kw):
        self.__dict__.update(dict(status="OPEN", symbol="DYDX_TRY", entry_price=6.0, stop_loss_price=5.8, target_profit_price=6.5,
                                  quantity=100.0, current_price=6.1, backup_stop_price=5.7, trailing_stop_activated=False,
                                  partial_profit_taken=False), **kw)


def test_real_position_cards():
    pos = [_Pos(), _Pos(symbol="SANDUSDT", paper=True), _Pos(symbol="EGLD_TRY", stop_loss_price=6.1)]
    cards = PI.real_position_cards(pos, {"DYDX_TRY": {"price": 6.12}}, 72.0, lambda p: 600.0,
                                   lambda p: not getattr(p, "paper", False), lambda p, px, age, h: False)
    assert [c["symbol"] for c in cards] == ["DYDX_TRY", "EGLD_TRY"], "kâğıt pozisyon kartta yok"
    c = cards[0]
    assert c["currency"] == "₺" and c["price"] == 6.12 and c["backup_stop"] == 5.7 and c["pnl_pct"] == 2.0
    assert c["time_stop_left_h"] == 62.0 and c["time_stop_applies"] is True and c["age_h"] == 10.0
    assert cards[1]["time_stop_applies"] is False, "stop girişin üstünde (kâr kilidi): zaman stopu uygulanmaz"
    assert cards[1]["price"] == 6.1, "fiyat haritada yoksa pozisyonun kendi fiyatı"


def test_snapshot_runs_without_live_services():
    s = PI.snapshot()
    for k in ("waterfall_arena", "waterfall_real", "waterfall_paper", "evidence", "funnel", "cost_guard", "cost_source"):
        assert k in s, k
    assert isinstance(PI.context_text(s), str)


if __name__ == "__main__":
    for n_, fn in list(globals().items()):
        if n_.startswith("test_"):
            fn()
            print("OK", n_)
