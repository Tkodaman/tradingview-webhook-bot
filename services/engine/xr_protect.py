"""
X-Ray KORUMA — pozisyonu KAPATMADAN stop sıkılaştırma
=====================================================
Eski kod (tradingview_live_client): XR<0.75 iken kârdaki pozisyonu KAPATIYORDU; ama blok XR>=1.20 koşulunun içindeydi
(hiç çalışmazdı) ve zarardaki pozisyonda stop'u giriş fiyatının %0.5 altına çekmek (giriş fiyatı güncel fiyatın üstündeyse)
fiilen anında stop-out = kapatma demekti.

Yeni davranış (admin: "kapatmadan hallet"):
  * Yalnız GERÇEK taker verisi (xray_feed; pencere >= MIN_WINDOW_MIN) ve XR < XR_WEAK iken çalışır.
  * Açık (OPEN) pozisyonun stop'unu yalnız SIKILAŞTIRIR, asla gevşetmez; stop her zaman güncel fiyatın GERİSİNDE kalır
    (BUY için fiyatın en az %0.5 altında / SELL için üstünde) -> bu fonksiyon tek başına pozisyonu kapattırmaz.
  * Kâr kilidi yalnız fiyat canlı başa-baş tabanını (be_floor, kripto >= %2) gördükten sonra: stop >= giriş + maliyet + %0.1.
    Taban görülmeden stop girişin üstüne çekilmez (doktrin: '+%2 görmeden başa-baş yok').
  * Sembol başına 5 dk kısma; Telegram bilgi mesajı.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from core.logger import logger

XR_WEAK = 0.75
MIN_WINDOW_MIN = 15
GAP = 0.005                 # stop güncel fiyattan en az %0.5 geride
THROTTLE_S = 300.0
_last: Dict[str, float] = {}


def new_stop(side: str, entry: float, price: float, old_sl: float, atr_pct: float = 0.0,
             be_min_pct: float = 0.0, cost_pct: float = 0.0) -> Optional[float]:
    """Sıkılaştırılmış stop; sıkılaştırma mümkün değilse None. Dönen değer güncel fiyatı ASLA geçmez.
    Mesafe en az 0.8*ATR: kripto gürültüsü (%1.6) altındaki %0.5'lik stop her dalgalanmada vurulurdu."""
    if entry <= 0 or price <= 0:
        return None
    gap = max(GAP, 0.8 * float(atr_pct or 0.0) / 100.0)
    if side == "BUY":
        cand = price * (1.0 - gap)
        # Kâr kilidi canlı tabana uyar (dynamic_exit.be_floor, kripto >= %2): taban görülmeden stop girişin üstüne çıkmaz;
        # görülünce en az giriş + gidiş-dönüş maliyeti + %0.1 (eski: maliyetsiz başa-baş -> vurulunca net -%0.4).
        if price >= entry * (1.0 + max(GAP, be_min_pct / 100.0)):
            cand = max(cand, entry * (1.0 + (cost_pct + 0.1) / 100.0) if cost_pct > 0 else entry)
        else:
            cand = min(cand, entry * 0.999)
        cand = round(cand, 8)
        return cand if (old_sl is None or old_sl <= 0 or cand > old_sl) and cand < price else None
    if side == "SELL":
        cand = price * (1.0 + gap)
        if price <= entry * (1.0 - max(GAP, be_min_pct / 100.0)):
            cand = min(cand, entry * (1.0 - (cost_pct + 0.1) / 100.0) if cost_pct > 0 else entry)
        else:
            cand = max(cand, entry * 1.001)
        cand = round(cand, 8)
        return cand if (old_sl is None or old_sl <= 0 or cand < old_sl) and cand > price else None
    return None


def protect(positions: Dict[str, Any], symbol: str, price: float, xr: float, window_min: float,
            now: Optional[float] = None, notify=None) -> List[Dict[str, Any]]:
    """Dönen: yapılan stop güncellemeleri. Kapatma YAPMAZ."""
    now = now if now is not None else time.time()
    if xr is None or xr >= XR_WEAK or (window_min or 0) < MIN_WINDOW_MIN or price <= 0:
        return []
    if now - _last.get(symbol, 0.0) < THROTTLE_S:
        return []
    done = []
    for pid, pos in list(positions.items()):
        if getattr(pos, "symbol", None) != symbol or getattr(pos, "status", None) != "OPEN":
            continue
        _atr = (float(getattr(pos, "atr_value", 0.0) or 0.0) / float(pos.entry_price) * 100.0) if float(pos.entry_price) > 0 else 0.0
        _mkt = str(getattr(pos, "market", "CRYPTO") or "CRYPTO")
        try:
            from services.risk_engine.dynamic_exit import be_floor
            _be = be_floor(symbol, _mkt, float(pos.entry_price), float(getattr(pos, "atr_value", 0.0) or 0.0))
        except Exception:
            _be = 2.0 if _mkt.upper() == "CRYPTO" else 0.0
        try:
            from core.markets import get_profile
            _cost = float(get_profile(_mkt).round_trip_cost_pct)
        except Exception:
            _cost = 0.4 if _mkt.upper() == "CRYPTO" else 0.1
        ns = new_stop(getattr(pos, "side", ""), float(pos.entry_price), price, float(getattr(pos, "stop_loss_price", 0) or 0), _atr,
                      be_min_pct=_be, cost_pct=_cost)
        if ns is None:
            continue
        old = pos.stop_loss_price
        pos.stop_loss_price = ns
        # Yalnız KÂR kilidi (stop >= giriş) 'iz sürücü' sayılır. Zarardayken stopu fiyatın %0.5 gerisine çekmek kâr kilidi değildir;
        # bayrak açılırsa iğne-kalkanı (WICK-SHIELD) atlanır ve zarar 'CLOSED_TRAILING' diye yanlış etiketlenirdi (FET/EGLD).
        if ns >= float(pos.entry_price) and getattr(pos, "side", "BUY") == "BUY" or ns <= float(pos.entry_price) and getattr(pos, "side", "") == "SELL":
            pos.trailing_stop_activated = True
        done.append({"id": pid, "symbol": symbol, "old_sl": old, "new_sl": ns})
        logger.warning(f"🛡️ [XR KORUMA] {symbol} XR={xr:.2f}<{XR_WEAK}: stop {old} -> {ns} (pozisyon KAPATILMADI).")
    if done:
        _last[symbol] = now
        if notify:
            try:
                notify(f"🛡️ <b>XR KORUMA</b> {symbol}: taker satış baskın (XR {xr:.2f}). Stop sıkılaştırıldı, pozisyon KAPATILMADI.")
            except Exception:
                pass
    return done
