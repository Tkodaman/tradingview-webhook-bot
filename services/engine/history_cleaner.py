"""
GEÇMİŞ İŞLEM TEMİZLİĞİ — hayalet / kopya kayıtların tespiti (varsayılan KURU ÇALIŞTIRMA)
=========================================================================================
Canlı veride görülen iki hata sınıfı (VPS, 14.10.2026):
  K1  Aynı pos_id iki kez günlüğe yazılmış (bekleyen kapatma + yeniden başlatma): 31 NASDAQ kaydı çift sayılmış.
  K2  Tek bir gerçek varlığın hayalet kopyaları: NEAR_TRY için 38 kayıt, aynı (uydurma) giriş fiyatı, aynı dakika.
Bu modül yalnız TESPİT eder; silme/uygulama `routers/position_router.py` içindeki yönetici ucunda, yedek alınarak yapılır.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List


def _f(v: Any) -> float:
    try:
        return float(v or 0.0)
    except (TypeError, ValueError):
        return 0.0


def is_try_row(t: Dict[str, Any]) -> bool:
    s = str(t.get("symbol", "")).upper()
    return s.endswith("_TRY") or s.endswith("TRY") or t.get("currency") == "TRY"


def find_phantoms(rows: List[Dict[str, Any]], min_group: int = 3) -> Dict[int, Dict[str, Any]]:
    """{kayıt_id: {"rule": "K1"|"K2", "keep": id, "net_pnl": x}} — silinmesi önerilenler. İlk kayıt (en küçük id) korunur."""
    out: Dict[int, Dict[str, Any]] = {}
    ordered = sorted((r for r in rows if r.get("id") is not None), key=lambda r: r["id"])

    # K1: aynı pos_id (kısmi kâr kilidi hariç)
    seen_pos: Dict[str, int] = {}
    for r in ordered:
        if str(r.get("reason", "")).startswith("PARTIAL"):
            continue
        pid = r.get("pos_id")
        if not pid:
            continue
        if pid in seen_pos:
            out[r["id"]] = {"rule": "K1", "keep": seen_pos[pid], "net_pnl": _f(r.get("net_pnl")), "symbol": r.get("symbol")}
        else:
            seen_pos[pid] = r["id"]

    # K2: aynı sembol + giriş + miktar + neden + dakika, >= min_group kayıt (tek varlığın hayalet kopyaları)
    groups: Dict[tuple, List[Dict[str, Any]]] = defaultdict(list)
    for r in ordered:
        if r["id"] in out:
            continue
        key = (r.get("symbol"), round(_f(r.get("entry_price")), 6), round(_f(r.get("quantity")), 4), r.get("reason"),
               str(r.get("closed_at", ""))[:16])
        groups[key].append(r)
    for key, g in groups.items():
        if len(g) >= min_group:
            for r in g[1:]:
                out[r["id"]] = {"rule": "K2", "keep": g[0]["id"], "net_pnl": _f(r.get("net_pnl")), "symbol": r.get("symbol")}
    return out


def summarize(rows: List[Dict[str, Any]], phantoms: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
    by_id = {r["id"]: r for r in rows if r.get("id") is not None}
    try_total = sum(v["net_pnl"] for i, v in phantoms.items() if is_try_row(by_id.get(i, {})))
    usd_total = sum(v["net_pnl"] for i, v in phantoms.items() if not is_try_row(by_id.get(i, {})))
    return {"rows": len(rows), "phantoms": len(phantoms),
            "by_rule": {k: sum(1 for v in phantoms.values() if v["rule"] == k) for k in ("K1", "K2")},
            "phantom_net_pnl_try": round(try_total, 2), "phantom_net_pnl_usd": round(usd_total, 2)}
