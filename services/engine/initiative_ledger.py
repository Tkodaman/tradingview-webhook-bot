"""
OTONOM İNİSİYATİF DEFTERİ — motorun podyum DIŞINDAN, kendi kararıyla aldığı kâğıt girişleri (19 Eki 2026)
=========================================================================================================
Kullanıcı kararı: "otonom bot fırsat gördüğü varlığı kendi inisiyatifiyle kâğıt modda alıp satabilsin". Motor yalnız router podyumunu alıyordu;
piyasa düşerken podyum boşalıyor ve motor hiç işlem yapmıyordu. İnisiyatif adayı = podyumda olmayan ama bot sinyali taşıyan
(MUAZZAM veya FLASH) satır; veto (olasılık alanı), çöküş-panik/tuzak fazı, veri bloğu ve giriş izni olmayan satır ALINMAZ.
Her giriş bu deftere yazılır; sonuç (isabet/net) podyum girişlerinden AYRI okunur, kanıt gelmeden hiçbir şeyi terfi ettirmez.
Yalnız kâğıt (motor zaten LIVE'da çalışmaz); gerçek para ve Binance TR girişleri bu modülün kapsamı dışında.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional

PATH = os.path.join("data", "autonomous_initiative.jsonl")
INITIATIVE_PER_MARKET = 2
BAD_PHASES = {"PANIC_DUMP", "TRAP_DISTRIBUTION"}


def _num(v: Any) -> Optional[float]:
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def eligible(row: Dict[str, Any]) -> bool:
    """SAF: podyum dışı, bot sinyali taşıyan, vetosuz ve sağlıklı faz."""
    from services.engine.signal_map import signals_of
    if not isinstance(row, dict) or not row.get("symbol") or row.get("podium_eligible") or row.get("is_reversal"):
        return False
    if row.get("decision_gate") != "ALLOW_ENTRY" or int(row.get("tier") or 0) < 1:
        return False
    if row.get("momentum_phase") in BAD_PHASES:
        return False
    if (row.get("pfield") or {}).get("veto"):
        return False
    return any(s in ("MUAZZAM", "FLASH") for s in signals_of(row))


def candidates(rows: List[Dict[str, Any]], per_market: int = INITIATIVE_PER_MARKET, scope_fn=None) -> List[Dict[str, Any]]:
    """Market başına en iyi N (önce MUAZZAM, sonra rank_key). scope_fn(symbol, market) -> motor kapsamı (TRY/BIST dışı)."""
    from services.engine.signal_map import signals_of
    by: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows or []:
        if not eligible(r):
            continue
        m = str(r.get("market") or "").upper()
        if scope_fn is not None and not scope_fn(r["symbol"], m):
            continue
        by.setdefault(m, []).append(r)
    out: List[Dict[str, Any]] = []
    for m, lst in by.items():
        lst.sort(key=lambda r: (0 if "MUAZZAM" in signals_of(r) else 1, -(_num(r.get("rank_key")) or 0.0)))
        out.extend(lst[:per_market])
    return out


def note_entry(row: Dict[str, Any], price: float, path: str = PATH) -> None:
    """Girişi deftere yaz (test modunda gerçek dosyaya yazmaz). Hata ticaret hattını etkilemez."""
    if os.getenv("FEED_HEALTH_NO_THREAD") == "1" and path == PATH:
        return
    try:
        from services.engine.signal_map import signals_of
        rec = {"ts": round(time.time(), 1), "symbol": row.get("symbol"), "market": row.get("market"), "price": price,
               "signals": signals_of(row), "rank": row.get("rank_index"), "rank_key": row.get("rank_key"),
               "phase": row.get("momentum_phase"), "runway_real": row.get("runway_real"), "rsi": row.get("rsi")}
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass
