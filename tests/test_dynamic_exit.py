"""Dinamik çıkış yönetimi testleri (düz assert): python tests/test_dynamic_exit.py"""
import os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from services.risk_engine import dynamic_exit as DX

E, TP, SL = 100.0, 104.0, 98.0          # %4 hedef, %2 risk


def run(**kw):
    base = dict(entry=E, price=E, peak=E, sl=SL, tp=TP, init_tp=TP, init_sl=SL, elapsed_min=10, max_hold_min=180,
                atr_pct_now=1.0, atr_pct_entry=1.0, tape_now="NEUTRAL", tape_entry="NEUTRAL", cost_pct=0.4)
    base.update(kw)
    return DX.manage(**base)


def test_nothing_changes_when_nothing_happened():
    r = run()
    assert not r["sl_changed"] and not r["tp_changed"] and r["rules"] == []


def test_break_even_then_chandelier_and_ratchet_only():
    r = run(price=101.9, peak=101.9)                       # p=0.475 -> R1
    assert r["sl_changed"] and "R1_BE_PLUS" in r["rules"] and abs(r["sl"] - 100.5) < 1e-6
    r = run(price=102.8, peak=103.0, sl=100.5)             # p=0.75 -> chandelier peak-1.2*ATR(1%*price)
    assert "R2_CHANDELIER" in r["rules"] and abs(r["sl"] - (103.0 - 1.2 * 1.028)) < 1e-6
    r2 = run(price=101.0, peak=103.0, sl=r["sl"])          # fiyat geri çekildi: stop ASLA aşağı gelmez
    assert r2["sl"] == r["sl"] and not r2["sl_changed"]
    tight = run(price=103.7, peak=103.7, sl=100.5)         # p=0.925 -> daha sıkı (0.9 ATR)
    assert tight["sl"] > run(price=102.8, peak=102.8, sl=100.5)["sl"]
    off = run(price=102.8, peak=103.0, sl=100.5, tape_now="RISK_OFF")
    assert off["sl"] > r["sl"], "piyasa bozulunca iz daha sıkı"


def test_stop_never_touches_price():
    r = run(price=103.0, peak=104.5, sl=100.0, atr_pct_now=0.05)    # ATR çok küçük: stop fiyata yapışmasın
    assert r["sl"] <= 103.0 * (1 - DX.MIN_GAP) + 1e-9


def test_time_decay_only_when_thesis_stalls():
    r = run(elapsed_min=135, price=99.5, peak=100.3)                # t=0.75, p~0.08: risk mesafesi daralır
    assert "R3_TIME_DECAY" in r["rules"] and r["sl"] > SL
    full = run(elapsed_min=180, price=99.7, peak=100.2)
    assert full["sl"] > r["sl"] and abs(full["sl"] - (E - 2.0 * 0.4)) < 1e-6
    working = run(elapsed_min=150, price=102.0, peak=102.0)         # p=0.5: tez işliyor -> çürüme YOK
    assert "R3_TIME_DECAY" not in working["rules"]
    early = run(elapsed_min=60)
    assert "R3_TIME_DECAY" not in early["rules"]


def test_tape_turn_tightens_only_if_not_already_risk_off():
    r = run(price=99.4, peak=100.1, tape_now="RISK_OFF", tape_entry="NEUTRAL")
    assert "R4_TAPE_TURNED" in r["rules"] and r["sl"] > SL and r["sl"] <= 99.4 - 0.99
    again = run(price=99.4, peak=100.1, tape_now="RISK_OFF", tape_entry="RISK_OFF")
    assert "R4_TAPE_TURNED" not in again["rules"], "giriş zaten RISK_OFF'ta bilinçliydi (rölatif güçle alınmış)"
    up = run(price=102.5, peak=102.5, tape_now="RISK_OFF", tape_entry="NEUTRAL")
    assert "R4_TAPE_TURNED" not in up["rules"], "kârdaki pozisyonda R4 çalışmaz (R1/R2 bakar)"


def test_dynamic_tp_both_directions():
    ext = run(atr_pct_now=1.8, atr_pct_entry=1.0, price=100.5, peak=100.5)       # oynaklık patladı
    assert ext["tp_changed"] and "T1_EXTEND" in ext["rules"] and TP < ext["tp"] <= E + 4.0 * 1.5 + 1e-9
    blocked = run(atr_pct_now=1.8, atr_pct_entry=1.0, tape_now="RISK_OFF")
    assert "T1_EXTEND" not in blocked["rules"], "piyasa zayıfken hedef uzatılmaz"
    calm = run(atr_pct_now=0.4, atr_pct_entry=1.0, elapsed_min=90, price=100.4, peak=100.4)   # oynaklık çöktü
    assert calm["tp_changed"] and "T3_VOL_COLLAPSE" in calm["rules"] and calm["tp"] < TP and calm["tp"] >= E + 4.0 * 0.6 - 1e-9
    bad = run(price=102.3, peak=102.3, tape_now="RISK_OFF")                           # hedefe yaklaştı ama piyasa bozuldu
    assert "T2_TIGHTEN" in bad["rules"] and abs(bad["tp"] - (E + 3.2)) < 1e-6
    assert bad["tp"] > E * 1.007, "hedef maliyeti aşan asgari kârın altına inmez"
    gap = run(price=105.0, peak=105.0)                                                # fiyat hedefi tek hamlede aştı
    assert gap["tp"] <= 105.0, "hedef fiyatın üstüne itilmez: tetiklenebilmeli"
    pull = run(price=103.5, peak=103.5, tape_now="RISK_OFF")                          # T2: kârı al (hedef fiyatın altına çekildi)
    assert pull["tp"] < 103.5, "bozulan piyasada hedef geri çekilir -> kâr alınır"
    done = run(atr_pct_now=0.4, atr_pct_entry=1.0, elapsed_min=90, partial_taken=True)
    assert not done["tp_changed"], "moonbag alındıysa TP'ye dokunulmaz"


def test_missing_inputs_are_skipped_not_invented():
    r = run(atr_pct_now=None, atr_pct_entry=None, tape_now=None, tape_entry=None, price=103.0, peak=103.0, sl=100.5)
    assert "R2_CHANDELIER" in r["rules"], "ATR yoksa risk mesafesinin %60'ı ile yine de iz sürer"
    assert "R4_TAPE_TURNED" not in r["rules"] and "T1_EXTEND" not in r["rules"] and "T3_VOL_COLLAPSE" not in r["rules"]
    bad = DX.manage(entry=0, price=1, peak=1, sl=1, tp=2, init_tp=2, init_sl=1, elapsed_min=1, max_hold_min=1)
    assert not bad["sl_changed"] and not bad["tp_changed"]
    inv = run(init_tp=99.0)                                   # geçersiz plan: dokunma
    assert not inv["sl_changed"] and not inv["tp_changed"]


def test_sl_monotonic_over_random_walk():
    import random
    rnd = random.Random(7)
    sl, tp, peak, price = SL, TP, E, E
    for i in range(400):
        price = max(90.0, price * (1 + rnd.gauss(0, 0.004)))
        peak = max(peak, price)
        r = run(price=price, peak=peak, sl=sl, tp=tp, elapsed_min=i * 0.5, atr_pct_now=0.6 + rnd.random(),
                tape_now=rnd.choice(["NEUTRAL", "RISK_OFF", None]), tape_entry="NEUTRAL")
        assert r["sl"] >= sl - 1e-12, "SL hiçbir koşulda gevşemez"
        assert r["sl"] < price or not r["sl_changed"], "SL fiyatın üstüne çıkmaz"
        assert r["tp"] >= E * 1.007 - 1e-9
        sl, tp = r["sl"], r["tp"]


def test_live_position_manager_integration():
    """Gerçek LiveTradeManager._dynamic_exit_step: BERA benzeri pozisyon (giriş .2501, SL .2414, TP .2676), önceden açılmış (dx alanı yok)."""
    import time
    from datetime import datetime, timezone, timedelta
    from types import SimpleNamespace as NS
    os.chdir(ROOT)
    import services.market_feed.live_stream as LS

    def mkpos(opened_min_ago):
        op = (datetime.now(timezone.utc) - timedelta(minutes=opened_min_ago)).isoformat()
        return LS.ActivePosition(id="P1", symbol="BERAUSDT", market="CRYPTO", side="BUY", entry_price=0.2501, current_price=0.2501, quantity=799.0,
                                 nominal_value=199.0, target_profit_price=0.2676, stop_loss_price=0.2414, break_even_trigger_price=0.2551,
                                 highest_price_seen=0.2501, opened_at=op, atr_value=0.0035)
    fake = NS(market_prices={"BERAUSDT": {"price": 0.26, "atr_pct": 1.4}}, _take_partial_profit=lambda pos_id, ratio=0.5: None)
    step = LS.LiveTradeManager._dynamic_exit_step

    pos = mkpos(20)
    pos.highest_price_seen = 0.26
    step(fake, pos, 0.26, "BERAUSDT")                      # p=0.57: başa-baş+ devreye girer
    assert pos.stop_loss_price > 0.2501 and pos.trailing_stop_activated is True, (pos.stop_loss_price, pos.trailing_stop_activated)
    assert pos.dx_n == 1 and "R1_BE_PLUS" in pos.dx_log[-1]["rules"] and pos.dx_init_tp == 0.2676
    sl1 = pos.stop_loss_price
    pos.dx_last_ts = 0
    step(fake, pos, 0.2555, "BERAUSDT")                    # geri çekilme: stop gevşemez
    assert pos.stop_loss_price == sl1
    step(fake, pos, 0.2555, "BERAUSDT")                    # 15 sn kısıtı: art arda çağrı işlem yapmaz
    assert pos.dx_n == 1

    stalled = mkpos(230)                                   # 3.8 saattir yerinde (max 4s): tez işlemedi -> risk mesafesi daralır
    fake.market_prices["BERAUSDT"] = {"price": 0.2490, "atr_pct": 1.4}
    step(fake, stalled, 0.2490, "BERAUSDT")
    assert stalled.stop_loss_price > 0.2414 and stalled.trailing_stop_activated is False, "zarardaki sıkılaşma 'iz sürücü' sayılmaz"
    assert "R3_TIME_DECAY" in stalled.dx_log[-1]["rules"]

    short = LS.ActivePosition(id="S", symbol="X", market="CRYPTO", side="SELL", entry_price=1.0, current_price=1.0, quantity=1, nominal_value=1,
                              target_profit_price=0.9, stop_loss_price=1.05, break_even_trigger_price=0.98, opened_at=datetime.now(timezone.utc).isoformat())
    step(fake, short, 0.95, "X")
    assert short.stop_loss_price == 1.05, "SHORT'a dokunulmaz (bu sürümde yalnız LONG)"


def test_entry_plan_replaces_archetype_floor_except_l1_majors():
    from services.risk_engine.levels import finalize_levels, plan_for
    from services.engine import rank_bridge as RB
    plan = {"tp_pct": 2.6, "sl_pct": 1.5, "max_hold_min": 180}
    tp0, sl0, i0 = finalize_levels("BERAUSDT", "CRYPTO", 0.25, 0.25 * 0.014, 3.0, 1.5)
    assert (tp0, sl0) == (7.0, 3.5) and i0["plan_used"] is False, "plansız: arketip tabanı (eski davranış) korunur"
    tp1, sl1, i1 = finalize_levels("BERAUSDT", "CRYPTO", 0.25, 0.25 * 0.014, 3.0, 1.5, plan=plan)
    assert i1["plan_used"] is True and tp1 < 5.0 and sl1 < 3.0 and tp1 >= sl1 * 1.2, (tp1, sl1)
    tp2, sl2, i2 = finalize_levels("NEARUSDT", "CRYPTO", 1.0, 0.014, 3.0, 1.5, plan=plan)
    assert i2["plan_used"] is False and sl2 >= 5.0, "NEAR/L1 majör: kullanıcı direktifi, yapısal nefes payı daraltılmaz"
    RB.clear()
    assert plan_for("BERAUSDT") is None
    RB.publish([{"symbol": "BERAUSDT", "plan": plan, "tier": 3}])
    assert plan_for("BERAUSDT") == plan
    RB.clear()


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
