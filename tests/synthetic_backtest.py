"""
SENTETİK backtest (gerçek piyasa verisi YOK; ağ erişimi kapalı).
Amaç: nihai TP/SL hattının (finalize_levels) maliyet sonrası başabaş isabet oranını ve rastgele-yürüyüş
altında TP/SL tetiklenme olasılıklarını doğrulamak. Gerçek bir strateji kârlılığı kanıtı DEĞİLDİR.
Çalıştırma: python tests/synthetic_backtest.py
"""
import os, sys, math, random
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "x")
import types, logging
if "core.logger" not in sys.modules:
    try:
        import core.logger  # noqa
    except ImportError:
        m = types.ModuleType("core.logger"); m.logger = logging.getLogger("bt"); sys.modules["core.logger"] = m
from core.markets import get_profile, net_rr
from services.risk_engine.levels import finalize_levels
from services.risk_engine.dynamic_sl_tp import calculate_atr_based_tp_sl

CASES = [("BTCUSDT", "CRYPTO", 60000.0, 1.8), ("NEARUSDT", "CRYPTO", 5.0, 2.8), ("DOGEUSDT", "CRYPTO", 0.15, 3.2),
         ("AAPL", "NASDAQ", 200.0, 1.2), ("NVDA", "NASDAQ", 120.0, 2.0), ("SMCI", "NASDAQ", 50.0, 3.0)]

def be_winrate(tp, sl, cost):          # E = w*(tp-c) - (1-w)*(sl+c) = 0
    return (sl + cost) / (tp + sl)

def mc(tp, sl, sigma_bar_pct, n=4000, max_bars=96, seed=1):
    rnd = random.Random(seed); hit_tp = hit_sl = 0
    for _ in range(n):
        x = 0.0
        for _b in range(max_bars):
            x += rnd.gauss(0, sigma_bar_pct)
            if x >= tp: hit_tp += 1; break
            if x <= -sl: hit_sl += 1; break
    return hit_tp / n, hit_sl / n, 1 - (hit_tp + hit_sl) / n

print(f"{'sembol':9}{'pzr':7}{'ATR%':>5} | {'ESKİ tp/sl':>12}{'netRR':>6}{'BE-w':>6} | {'YENİ tp/sl':>12}{'netRR':>6}{'BE-w':>6} | MC(random walk) P(TP) P(SL) P(zaman)")
for sym, mkt, px, atr_pct in CASES:
    cost = get_profile(mkt).round_trip_cost_pct
    otp, osl = calculate_atr_based_tp_sl(entry_price=px, atr_pct=atr_pct, is_crypto=(mkt == "CRYPTO"),
                                         risk_mode="NORMAL", regime="SIDEWAYS", symbol=sym, volume_spike=1.0, is_breakout=False)
    ntp, nsl, info = finalize_levels(sym, mkt, px, px * atr_pct / 100, otp, osl)
    p_tp, p_sl, p_to = mc(ntp, nsl, atr_pct / 3.0)
    print(f"{sym:9}{mkt:7}{atr_pct:5.1f} | {otp:5.2f}/{osl:4.2f}  {net_rr(otp, osl, cost):6.2f}{be_winrate(otp, osl, cost):6.2f} | "
          f"{ntp:5.2f}/{nsl:4.2f}  {info['net_rr']:6.2f}{be_winrate(ntp, nsl, cost):6.2f} | {p_tp:.2f} {p_sl:.2f} {p_to:.2f}")
