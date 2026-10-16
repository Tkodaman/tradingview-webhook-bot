"""
TEK KAYNAK seans kalkanları + log kısıcı (2026-10-16: kopya katmanları birleştirme).

Önce: Asya gece kilidi iki ayrı kural olarak yazılıydı (auto_runner: yalnız altcoin; order_router: altcoin + düşük hacimli majör,
TRY çiftleri dahil). auto_runner girişleri process_order üzerinden order_router'a da gittiği için ETKİN kural ikisinin birleşimiydi;
iki kopya ayrışmaya açıktı. Artık iki yol da nocturnal_block() çağırır: karar birleşim kuralıyla AYNIDIR (yalnız ret daha erken gelir).

Log kısıcı: karantina / cooldown / gece kilidi uyarıları her değerlendirme turunda her sembol için yazılıyordu (günde ~1 milyon satır).
warn_throttled() aynı (etiket, sembol) için en çok her `every_s` saniyede bir yazar; KARAR mantığına dokunmaz.
"""
from __future__ import annotations

import threading
import time
from typing import Dict, Optional, Tuple

NIGHT_LOCK_MAJORS = {"BTCUSDT", "ETHUSDT", "BTC", "ETH", "BTCTRY", "ETHTRY"}
NIGHT_START_H, NIGHT_END_H = 2, 5          # TSİ 02:00-05:00 Asya likidasyon penceresi
MAJOR_MIN_VOLUME = 1.2                      # gece majörde asgari göreli hacim

_last: Dict[Tuple[str, str], float] = {}
_lock = threading.Lock()


def nocturnal_block(symbol: str, is_crypto: bool, volume_ratio: Optional[float], trt_hour: int) -> Optional[Tuple[str, str]]:
    """SAF: gece kilidi kararı. None = engel yok; aksi halde (ret kodu, açıklama). Ret kodları order_router'ın eski metinleridir."""
    if not is_crypto or not (NIGHT_START_H <= int(trt_hour) < NIGHT_END_H):
        return None
    sym = str(symbol or "").upper()          # biçim olduğu gibi (eski kural 'BTC_TRY'yi majör saymıyordu: davranış korunur)
    if sym not in NIGHT_LOCK_MAJORS:
        return ("NOCTURNAL_FLASH_CRASH_GUARD: 02:00-05:00 TRT Altcoin Gece Kilidi Aktif", "altcoin gece kilidi")
    if float(volume_ratio if volume_ratio is not None else 0.0) < MAJOR_MIN_VOLUME:
        return ("NOCTURNAL_LOW_VOLUME_TRAP", "gece majörde yetersiz hacim")
    return None


def should_log(tag: str, key: str, every_s: float = 900.0, now: Optional[float] = None) -> bool:
    """Aynı (etiket, anahtar) için en çok her every_s saniyede bir True."""
    now = time.time() if now is None else now
    k = (tag, str(key))
    with _lock:
        if now - _last.get(k, 0.0) < every_s:
            return False
        _last[k] = now
        if len(_last) > 20000:                      # bellek sınırı: en eski yarıyı at
            for old in sorted(_last, key=_last.get)[:10000]:
                _last.pop(old, None)
        return True


def warn_throttled(logger, tag: str, key: str, msg: str, every_s: float = 900.0, level: str = "warning") -> None:
    if should_log(tag, key, every_s):
        getattr(logger, level)(msg)
