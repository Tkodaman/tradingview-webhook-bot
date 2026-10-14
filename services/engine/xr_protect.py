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
  * Kârdaysa (>%0.5) stop en az başa-baş (giriş) seviyesine çekilir (kâr kilidi).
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


def new_stop(side: str, entry: float, price: float, old_sl: float) -> Optional[float]:
    """Sıkılaştırılmış stop; sıkılaştırma mümkün değilse None. Dönen değer güncel fiyatı ASLA geçmez."""
    if entry <= 0 or price <= 0:
        return None
    if side == "BUY":
        cand = price * (1.0 - GAP)
        if price > entry * (1.0 + GAP):
            cand = max(cand, entry)                      # kâr kilidi: en az başa-baş
        cand = round(cand, 8)
        return cand if (old_sl is None or old_sl <= 0 or cand > old_sl) and cand < price else None
    if side == "SELL":
        cand = price * (1.0 + GAP)
        if price < entry * (1.0 - GAP):
            cand = min(cand, entry)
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
        ns = new_stop(getattr(pos, "side", ""), float(pos.entry_price), price, float(getattr(pos, "stop_loss_price", 0) or 0))
        if ns is None:
            continue
        old = pos.stop_loss_price
        pos.stop_loss_price = ns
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
