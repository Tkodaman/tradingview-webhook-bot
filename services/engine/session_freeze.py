"""
NASDAQ seans dışı sıra dondurma (kullanıcı kararı 2026-10-16).

Sorun: seans öncesi/sonrası hacim oranı, günlük ortalamanın %1.5'i (öncesi) / %1'i (sonrası) VARSAYIMINA bölünerek bulunur ve 8x'e
kadar çıkar; birkaç bin lotluk işlem sıralamanın tepesini ele geçiriyordu (ölçülmüş bir kenar değil).
Çözüm: seans REGULAR iken sıra kaydedilir; PRE/POST/CLOSED'da tahta son düzenli seans sırasında DONDURULUR, her satır etiketlenir
(SEANS ÖNCESİ / SEANS SONRASI / SEANS KAPALI). Dondurulmuş sırada olmayan yeni semboller sona, kendi aralarındaki güncel sırayla eklenir.
Sıra diskte tutulur (restart sonrası da geçerli; deploy hariç listesinde).
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional

STATE_FILE = os.path.join("data", "nasdaq_rth_rank.json")
LABELS = {"PRE": "SEANS ÖNCESİ", "POST": "SEANS SONRASI", "CLOSED": "SEANS KAPALI"}
SAVE_EVERY_S = 60.0

_state: Dict[str, Any] = {"order": [], "ts": 0.0, "loaded": False}


def _load() -> None:
    if _state["loaded"]:
        return
    _state["loaded"] = True
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d.get("order"), list):
            _state["order"], _state["ts"] = [str(s) for s in d["order"]], float(d.get("ts") or 0.0)
    except Exception:
        pass


def _save(now: float) -> None:
    try:
        os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"order": _state["order"], "ts": now}, f)
        os.replace(tmp, STATE_FILE)
    except Exception:
        pass


def freeze_order(rows: List[Dict[str, Any]], frozen: List[str]) -> List[Dict[str, Any]]:
    """SAF: rows'u frozen sembol sırasına göre diz; frozen'da olmayanlar sona, girdi sırasıyla."""
    pos = {s: i for i, s in enumerate(frozen)}
    known = sorted((r for r in rows if r.get("symbol") in pos), key=lambda r: pos[r["symbol"]])
    rest = [r for r in rows if r.get("symbol") not in pos]
    return known + rest


def apply(rows: List[Dict[str, Any]], session: str, now: Optional[float] = None) -> List[Dict[str, Any]]:
    """REGULAR: sırayı kaydet, olduğu gibi dön. PRE/POST/CLOSED: son düzenli seans sırasında dondur ve etiketle.
    Hiç kayıtlı sıra yoksa (ilk kurulum) güncel sıra korunur ama satırlar yine etiketlenir."""
    now = time.time() if now is None else now
    _load()
    sess = str(session or "").upper()
    if sess == "REGULAR":
        _state["order"] = [str(r.get("symbol")) for r in rows if r.get("symbol")]
        if now - float(_state["ts"] or 0.0) >= SAVE_EVERY_S:
            _state["ts"] = now
            _save(now)
        for r in rows:
            r["rank_frozen"] = False
            r.pop("session_label", None)
        return rows
    label = LABELS.get(sess, "SEANS KAPALI")
    out = freeze_order(rows, _state["order"]) if _state["order"] else list(rows)
    for r in out:
        r["session_label"] = label
        r["rank_frozen"] = bool(_state["order"])
    return out


def status() -> Dict[str, Any]:
    _load()
    return {"frozen_count": len(_state["order"]), "saved_ts": _state["ts"]}
