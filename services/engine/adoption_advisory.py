"""
ELLE ALINAN POZİSYON DANIŞMANI — kullanıcı borsada elle alım yaptığında bot pozisyonu sahiplenip yönetir; bu modül botun O VARLIK
hakkında zaten bildiği olumsuz kanıtı (toksik karantina, intikam yasağı, çöküş rejimi/defans duruşu) kullanıcıya bildirir.

Neden: 16 Ekim'de LINK_TRY elle alındığında bot LINKUSDT'yi "4 ardışık stop, 24 sa toksik karantina"da tutuyordu ama kullanıcıya
hiçbir şey söylemedi; pozisyon -209 TL ile SL'de kapandı. Bot bildiğini paylaşmalı (admin diyaloğu).

Karar VERMEZ, pozisyona dokunmaz, satmaz: yalnız uyarır (Telegram + log). Uyarı yoksa sessizdir.
"""
from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional, Tuple

from core.logger import logger

CRASH_REGIMES = ("PANIC_CRASH", "CRASH", "CAPITULATION")
DEFENSE_STANCES = ("DEFENSE", "GUARD")
THROTTLE_S = 6 * 3600


def twin_usdt(symbol: str) -> str:
    """LINK_TRY / LINKTRY -> LINKUSDT (botun öğrenme kayıtları USDT ikizinde tutulur)."""
    s = str(symbol).upper().replace("_", "")
    if s.endswith("TRY"):
        s = s[:-3]
    return s if s.endswith("USDT") else f"{s}USDT"


def collect_warnings(regime: Dict[str, str], memory: Optional[Dict[str, Any]], breaker: Tuple[bool, str]) -> List[str]:
    """Saf: botun bildiği olumsuz kanıtları insan diline çevirir. Boş liste = uyarı yok."""
    out: List[str] = []
    if memory and memory.get("is_safe") is False and memory.get("reason"):
        out.append(f"Deneyim hafızası: {memory['reason']}")
    if breaker and breaker[0] and breaker[1]:
        out.append(f"Kayıp sigortası: {breaker[1]}")
    rg, st = str(regime.get("regime", "")).upper(), str(regime.get("stance", "")).upper()
    if any(c in rg for c in CRASH_REGIMES):
        out.append(f"Piyasa rejimi {rg}: bot bu rejimde yeni alım yapmıyor")
    elif st in DEFENSE_STANCES:
        out.append(f"Konsey duruşu {st}: bot savunmada, yeni alım kısıtlı")
    return out


def format_message(symbol: str, entry: float, sl: float, warnings: List[str]) -> str:
    lines = "\n".join(f"• {w}" for w in warnings)
    return (f"⚠️ <b>ELLE ALIM UYARISI</b> — {symbol}\n"
            f"Borsada bulunan pozisyon senkronla yönetime alındı (giriş {entry}, SL {sl}). Botun bu varlık hakkındaki kayıtları:\n{lines}\n"
            f"Bot bu koşullarda bu varlığa kendisi girmezdi. Pozisyonu bot SL/TP ile yönetiyor; tutma/kapatma kararı sizin.")


def _gather(symbol: str) -> Tuple[Dict[str, str], Optional[Dict[str, Any]], Tuple[bool, str]]:
    twin = twin_usdt(symbol)
    regime: Dict[str, str] = {"regime": "", "stance": ""}
    try:
        from services.engine.autonomous_council import autonomous_council
        s = autonomous_council.current_state
        regime = {"regime": str(s.get("active_regime", "")).upper(), "stance": str(s.get("active_stance", "")).upper()}
    except Exception:
        pass
    memory = None
    try:
        from services.engine.experience_memory_engine import experience_memory_engine
        memory = experience_memory_engine.evaluate_signal_against_memory(twin, "BUY", {}, regime.get("regime") or "BİLİNMİYOR")
    except Exception:
        pass
    breaker: Tuple[bool, str] = (False, "")
    try:
        from services.risk_engine.consecutive_loss_breaker import consecutive_loss_breaker
        for s_ in (twin, symbol):
            b = consecutive_loss_breaker.is_trading_paused(symbol=s_, ignore_global=True)
            if b[0]:
                breaker = b
                break
    except Exception:
        pass
    return regime, memory, breaker


def advise_adoption(symbol: str, entry: float, sl: float) -> List[str]:
    """Sahiplenilen elle pozisyon için uyarıları topla, log + Telegram (sembol başına 6 sa'de bir). Uyarı listesini döner."""
    try:
        warnings = collect_warnings(*_gather(symbol))
    except Exception as e:
        logger.warning(f"[ELLE ALIM DANIŞMANI] {symbol} değerlendirilemedi: {e}")
        return []
    if not warnings:
        return []
    logger.warning(f"⚠️ [ELLE ALIM UYARISI] {symbol}: " + " | ".join(warnings))
    msg = format_message(symbol, entry, sl, warnings)

    def _send():
        try:
            from services.engine.telegram_notifier import send_telegram_alert_throttled
            send_telegram_alert_throttled(msg, f"ADOPT_WARN_{twin_usdt(symbol)}", THROTTLE_S)
        except Exception:
            pass
    threading.Thread(target=_send, daemon=True).start()     # senkron döngü Telegram'ı beklemez
    return warnings
