"""
BAŞ YARGIÇ DEFTERİ — konseydeki LLM oyunun (Yüce Divan, ağırlık %25) kararı değiştirip değiştirmediği (18 Eki 2026)
==================================================================================================================
Soru (wtfibought dersi: zayıf model güçlüyü aşağı çekebilir): Claude yerine yedek Gemini cevap verdiğinde konsey kararı değişiyor mu?
Her konsey toplantısında kaydedilir: hangi sağlayıcı cevapladı (claude:<parmakizi> | yedek:gemini | yok), LLM'in eylemi/güveni, konsey
toplam puanı, Baş Yargıç NÖTR (50) olsaydı toplam puan ve karar, eşik. 'flip' = Baş Yargıç oyu kararı (onay/ret) çevirdi.
Bu modül yalnız ölçer; sonuç (kâr) bağlantısı fiyat+zaman ile sonradan etiketlenebilir (price, ts kaydedilir). jsonl, boyut sınırlı.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional

PATH = os.path.join(os.getcwd(), "data", "cj_votes.jsonl")
MAX_BYTES = 8 * 1024 * 1024
NEUTRAL = 50.0
_lock = threading.Lock()


def group_of(provider: Optional[str]) -> str:
    p = str(provider or "")
    if p.startswith("claude"):
        return "claude"
    if p.startswith("yedek") or "gemini" in p:
        return "gemini"
    return "yok"


def counterfactual(total: float, cj_score: float, weight: float, min_pass: float) -> Dict[str, Any]:
    """Baş Yargıç nötr (50) olsaydı: toplam puan, karar ve çevirme."""
    neutral_total = total - (cj_score - NEUTRAL) * weight
    actual, alt = total >= min_pass, neutral_total >= min_pass
    return {"total_neutral": round(neutral_total, 2), "approved": actual, "approved_neutral": alt, "flip": actual != alt,
            "shift": round(total - neutral_total, 2)}


def record(symbol: str, price: Any, cj: Dict[str, Any], total: float, weight: float, min_pass: float, path: str = PATH) -> Optional[Dict[str, Any]]:
    try:
        cf = counterfactual(float(total), float(cj.get("score", NEUTRAL)), float(weight), float(min_pass))
        row = {"ts": round(time.time(), 1), "symbol": str(symbol).upper(), "price": price, "provider": cj.get("provider"),
               "group": group_of(cj.get("provider")), "action": cj.get("action"), "conf": cj.get("conf"), "cj_score": cj.get("score"),
               "total": round(float(total), 2), "min_pass": min_pass, **cf}
        with _lock:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if os.path.exists(path) and os.path.getsize(path) > MAX_BYTES:
                os.replace(path, path + ".1")
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row
    except Exception:
        return None


def report(path: str = PATH, limit: int = 20000) -> Dict[str, Any]:
    rows: List[Dict[str, Any]] = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for ln in fh.readlines()[-limit:]:
                try:
                    rows.append(json.loads(ln))
                except ValueError:
                    pass
    except OSError:
        pass
    g: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        g[r.get("group") or "yok"].append(r)
    out: Dict[str, Any] = {}
    for k, v in g.items():
        n = len(v)
        acts: Dict[str, int] = defaultdict(int)
        for r in v:
            acts[str(r.get("action"))] += 1
        out[k] = {"n": n, "approved_pct": round(100.0 * sum(1 for r in v if r.get("approved")) / n, 1),
                  "flips": sum(1 for r in v if r.get("flip")), "flip_pct": round(100.0 * sum(1 for r in v if r.get("flip")) / n, 1),
                  "shift_mean": round(sum(r.get("shift") or 0 for r in v) / n, 2),
                  "cj_score_mean": round(sum(float(r.get("cj_score") or 0) for r in v) / n, 1), "actions": dict(acts)}
    return {"n": len(rows), "groups": out,
            "note": "flip = Baş Yargıç oyu onay/ret kararını çevirdi (nötr 50 olsaydı karar farklıydı). Kâr bağlantısı henüz yok: price+ts ile sonradan etiketlenir."}
