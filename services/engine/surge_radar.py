"""
HAREKET RADARI — sıçrama yapan varlık sıralamada geride kalsa bile görünür olsun (giriş kapıları DEĞİŞMEZ)
=========================================================================================================
Neden: METIS 14 saat yatay (hacim ~0.8x, sıra 12-30) kaldı, sonra hacimle (4x) %+4.6 sıçradı; panel grup başına yalnız ilk 22 satırı
gösterdiği ve satır "tepeden alım kilitli" (geç) olduğu için kullanıcı fırsatı hiç görmedi (yalnız 2 saat sonra 'Kaçırılan Yükselenler').

Bu modül:
  * is_surge(): hacim >= 2.5x VE (1 sa >= %1 ya da 4 sa >= %2.5) [kripto]; NASDAQ için biraz daha düşük eşik. Yalnız ölçülmüş alanlar.
  * select(): grup listesine, ilk-N dışında kalan hareketli varlıkları (en fazla 6) EKLER ve satırın 'reason'unun başına dürüst bir etiket koyar.
    Kapı/ tier/ podyum uygunluğu DOKUNULMAZ: 'GEÇ KALINMIŞ / tepeden alım kilitli' satırı öyle kalır; amaç görünürlük, giriş değil.
  * notify(): Telegram uyarısı (varlık başına 3 sa, saatte en çok 6). Gerçek veriye bağlı: eşiği geçmeyen için mesaj yok.
Eşikler TAHMİNDİR (kanıt: 17 Eki METIS vakası); kaçırılan-yükselen kayıtlarıyla ayarlanır.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

SURGE_VOL = 2.5
CHG_1H = {"CRYPTO": 1.0, "NASDAQ": 0.8}
CHG_4H = {"CRYPTO": 2.5, "NASDAQ": 2.0}
MAX_EXTRA = 6
ALERT_PER_SYMBOL_S = 3 * 3600
ALERT_PER_HOUR = 6

_lock = threading.Lock()
_last_alert: Dict[str, float] = {}
_alert_log: List[float] = []


def _f(v: Any) -> Optional[float]:
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def is_surge(row: Dict[str, Any]) -> Tuple[bool, str]:
    """(hareketli mi, etiket). Hacim ve getiri alanlarından biri ölçülmemişse False (uydurma yok)."""
    m = str(row.get("market") or "").upper()
    if m not in CHG_1H or row.get("is_reversal") or not (_f(row.get("price")) or 0) > 0:
        return False, ""
    if row.get("is_market_open") is False:
        return False, ""                                   # kapalı piyasada donuk fiyat/hacim hareket sayılmaz
    vol = _f(row.get("volume_ratio"))
    raw = row.get("mtf_raw") or {}
    c1, c4 = _f(raw.get("chg_1h")), _f(raw.get("chg_4h"))
    if vol is None or vol < SURGE_VOL or (c1 is None and c4 is None):
        return False, ""
    if not ((c1 is not None and c1 >= CHG_1H[m]) or (c4 is not None and c4 >= CHG_4H[m])):
        return False, ""
    rsi = _f(row.get("rsi"))
    parts = [f"1s %{c1:+.1f}" if c1 is not None else None, f"4s %{c4:+.1f}" if c4 is not None else None, f"hacim {vol:.1f}x",
             f"RSI {rsi:.0f}" if rsi is not None else None]
    return True, "⚡ HAREKETLİ (" + ", ".join(p for p in parts if p) + ")"


def select(final_list: List[Dict[str, Any]], cap: int, extra: int = MAX_EXTRA) -> List[Dict[str, Any]]:
    """İlk `cap` satır + cap dışındaki hareketliler (hacme göre, en fazla `extra`). Etiket 'reason' başına bir kez eklenir."""
    flagged: Dict[int, str] = {}
    for it in final_list:
        ok, note = is_surge(it)
        if ok:
            flagged[id(it)] = note
    out = list(final_list[:cap])
    rest = [it for it in final_list[cap:] if id(it) in flagged]
    rest.sort(key=lambda r: -(_f(r.get("volume_ratio")) or 0.0))
    out += rest[:extra]
    for it in out:
        note = flagged.get(id(it))
        if note and not str(it.get("reason", "")).startswith("⚡ HAREKETLİ"):
            it["surge"] = True
            it["reason"] = note + " | " + str(it.get("reason") or "")
    return out


def notify(rows: List[Dict[str, Any]], send: Optional[Callable[[str, str, int], Any]] = None, now: Optional[float] = None) -> int:
    """Hareketli satırlar için Telegram uyarısı. Dönen: gönderilen uyarı sayısı. Ağ çağrısı ayrı iş parçacığında (olay döngüsünü bekletmez)."""
    now = now if now is not None else time.time()
    todo: List[Tuple[str, str]] = []
    with _lock:
        _alert_log[:] = [t for t in _alert_log if now - t < 3600]
        for it in rows:
            sym = str(it.get("symbol") or "").upper()
            ok, note = is_surge(it)
            if not ok or not sym or len(_alert_log) + len(todo) >= ALERT_PER_HOUR:
                continue
            _prev = _last_alert.get(sym)
            if _prev is not None and now - _prev < ALERT_PER_SYMBOL_S:
                continue
            _last_alert[sym] = now
            gate = "podyum uygun" if it.get("podium_eligible") else str(it.get("reason") or "").split("|")[-1].strip()[:140]
            todo.append((sym, f"{note.replace('⚡ ', '⚡ <b>' + sym + '</b> ')}\nRütbe {it.get('rank_index', '?')} | fiyat {it.get('price')} | {gate}\n"
                              f"<i>Bilgi amaçlıdır; giriş kapıları değişmedi.</i>"))
        _alert_log.extend([now] * len(todo))
    if not todo:
        return 0

    def _send_all() -> None:
        fn = send
        if fn is None:
            try:
                from services.engine.telegram_notifier import send_telegram_alert_throttled as fn  # type: ignore
            except Exception:
                return
        for sym, msg in todo:
            try:
                fn(msg, f"SURGE_{sym}", ALERT_PER_SYMBOL_S)
            except Exception:
                pass
    if send is not None:
        _send_all()                  # test: eşzamanlı
    else:
        threading.Thread(target=_send_all, daemon=True).start()
    return len(todo)


def reset() -> None:
    with _lock:
        _last_alert.clear()
        _alert_log.clear()
