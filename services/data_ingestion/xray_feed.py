"""
X-RAY (Taker Alış/Satış) BESLEMESİ — SADECE GERÇEK VERİ
=======================================================
Kaynak: Binance kline akışındaki taker-buy / toplam quote hacmi (wss_xray_daemon.py -> wss_xray_cache.json).
Kurallar (admin: "asla fake/sahte veri olmamalı"):
  * Veri yoksa / bayatsa (> MAX_AGE_S) None döner. ASLA nötr 1.0 uydurulmaz.
  * Dönen kayıt kaynağı ve yaşı taşır; arayüz bunu ipucunda gösterir.
"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Dict, Optional

CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wss_xray_cache.json")
MAX_AGE_S = 120.0        # kline güncellemesi ~2 sn'de bir gelir; 2 dk'dan eski veri 'anlık' değildir
MEMO_S = 3.0             # dosya her sembol için değil, 3 sn'de bir okunur
SOURCE = "BINANCE_TAKER"

_lock = threading.Lock()
_memo: Dict[str, Any] = {"ts": 0.0, "path": None, "data": {}}


def _clean(sym: str) -> str:
    return str(sym or "").upper().replace("BINANCE:", "").replace("CRYPTO:", "")


def load_cache(path: Optional[str] = None, now: Optional[float] = None) -> Dict[str, Any]:
    path = path or CACHE_FILE
    now = now if now is not None else time.time()
    with _lock:
        if _memo["path"] == path and now - _memo["ts"] < MEMO_S:
            return _memo["data"]
    data: Dict[str, Any] = {}
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                data = raw
    except Exception:
        data = {}
    with _lock:
        _memo.update(ts=now, path=path, data=data)
    return data


def get_xray(symbol: str, path: Optional[str] = None, now: Optional[float] = None,
             max_age: float = MAX_AGE_S) -> Optional[Dict[str, Any]]:
    now = now if now is not None else time.time()
    row = load_cache(path, now).get(_clean(symbol))
    if not isinstance(row, dict):
        return None
    try:
        ratio = float(row["xray_ratio"])
        buy = float(row.get("taker_buy", 0.0))
        sell = float(row.get("taker_sell", 0.0))
        ts = float(row["ts"])
    except (KeyError, TypeError, ValueError):
        return None
    age = now - ts
    if ratio != ratio or ratio <= 0.0 or age < -5.0 or age > max_age or (buy <= 0.0 and sell <= 0.0):
        return None
    return {"ratio": ratio, "buy": buy, "sell": sell, "age_s": round(max(0.0, age), 1),
            "window_min": int(row.get("window_min", 45)), "source": SOURCE,
            "capped": bool(row.get("capped", False)),
            "imbalance": (None if row.get("xray_imbalance") is None else float(row["xray_imbalance"]))}


def reset_memo() -> None:
    with _lock:
        _memo.update(ts=0.0, path=None, data={})
