"""
TP/SL nihai seviye hattı (TEK TANIM). order_router (boyutlandırma + R:R kapısı) ve live_stream.open_position
(gerçek pozisyon) AYNI fonksiyonu kullanır; böylece boyutlandırılan risk ile açılan risk birbirinden sapmaz.
"""
from __future__ import annotations
from typing import Optional, Tuple

from core.markets import get_profile, enforce_min_rr, net_rr

# Arketip yapısal SL'si (ör. NEAR %5 nefes payı kullanıcı direktifidir, DARALTILMAZ) uygulandıktan sonra
# net R:R en az bu değerde olacak şekilde TP yukarı çekilir.
POST_MERGE_MIN_RR = 1.2


def plan_for(symbol: str, max_age: float = 300.0) -> Optional[dict]:
    """Router köprüsündeki TAZE satırın girişe uygun çıkış planı (early_signal.exit_plan); yoksa/bayatsa None (eski arketip hattı)."""
    try:
        from services.engine.rank_bridge import get_row
        row = get_row(symbol, max_age=max_age)
        plan = (row or {}).get("plan")
        return plan if plan else None
    except Exception:
        return None


def finalize_levels(symbol: str, market: str, entry_price: float, atr_value: float,
                    tp_pct: float, sl_pct: float, plan: Optional[dict] = None) -> Tuple[float, float, dict]:
    """(final_tp_pct, final_sl_pct, info) döndürür.
    plan: early_signal.exit_plan çıktısı (girişin oynaklığına/sıkışmasına uygun TP/SL). Verilirse arketip tabanları (altcoin için hep %7/%3.5)
    onun yerine geçer; EXCEPT L1 majör (NEAR/BTC/ETH...): kullanıcı direktifi gereği yapısal nefes payı daraltılmaz."""
    sl = float(sl_pct)
    tp = float(tp_pct)
    atr_pct = (atr_value / entry_price * 100.0) if (atr_value and atr_value > 0 and entry_price > 0) else 0.0
    if atr_pct > 25.0:        # bozuk/yanlış ölçekli ATR (ör. TRY ATR + USDT fiyat) devasa SL üretmesin
        atr_value, atr_pct = 0.0, 0.0
    if atr_pct > 0:
        cap = 5.5 if market == "CRYPTO" else 3.5       # kauçuk kalkan: piyasaya göre tavan
        sl = round(min(cap, max(sl, atr_pct * 2.0)), 2)

    be_pct = 2.0 if market == "CRYPTO" else 1.5
    archetype = "UNKNOWN"
    try:
        from services.risk_engine.asset_intelligence import asset_intelligence_engine
        ai = asset_intelligence_engine.get_asset_profile(
            symbol=symbol, market=market, entry_price=entry_price, atr_value=atr_value)
        tp = max(tp, ai.target_profit_pct)
        sl = max(sl, ai.structural_sl_pct)
        be_pct = ai.min_be_profit_pct
        archetype = ai.archetype
    except Exception:
        pass

    plan_used = False
    if plan and archetype != "CRYPTO_L1_MAJOR" and float(plan.get("tp_pct") or 0) > 0 and float(plan.get("sl_pct") or 0) > 0:
        sl = max(float(plan["sl_pct"]), round(atr_pct * 1.5, 2) if atr_pct > 0 else 0.0)
        tp = float(plan["tp_pct"])
        plan_used = True

    cost = get_profile(market).round_trip_cost_pct
    tp = enforce_min_rr(tp, sl, cost, POST_MERGE_MIN_RR)
    return round(tp, 4), round(sl, 4), {"be_pct": be_pct, "archetype": archetype,
                                       "net_rr": net_rr(tp, sl, cost), "cost": cost, "plan_used": plan_used}
