"""Panel 'BLINK FIX' içeri-alma koruması.

Broker'da görünen ama yerel hafızada olmayan Alpaca pozisyonu panel yenilemesinde hafızaya alınırken
kapanmış kayıtların yeniden 'OPEN' olarak dirilmesini engeller.
"""
from typing import Any, Dict


class _BlinkSkip(Exception):
    """İçeri alma atlandı (hata değil)."""


def blink_adopt_blocked(p: Dict[str, Any], sync_pid: str, sym: str, mgr: Any) -> bool:
    """True -> bu broker pozisyonu yerel hafızaya ALINMAZ.

    - Alpaca kripto: KULLANICI EMRİ gereği izlenmez (sync_with_broker ile aynı kural).
    - Aynı pos_id günlükte zaten kapanmış (PARTIAL hariç).
    - Aynı sembol yakın zamanda kapanmış (broker'da kapatma kuyrukta / bakiye kilitli olabilir).
    """
    if str((p or {}).get("asset_class") or "").lower() == "crypto":
        return True
    hist = getattr(mgr, "trade_history", None) or []
    for t in hist[:500]:
        if t.get("pos_id") == sync_pid and not str(t.get("reason", "")).startswith("PARTIAL"):
            return True
    try:
        if mgr._recently_closed(sym):
            return True
    except Exception:
        pass
    return False
