"""
ÖĞRENİLMİŞ PARAMETRELER — öğrenme yöneticisinin (learning_governor) yazdığı, sınırlı ve süreli önbellekli okuyucu
=================================================================================================================
Tüketiciler (router/fair_rank/early_signal/live_stream) buradan okur; dosya yoksa/bozuksa/sınır dışıysa VARSAYILAN döner
(sistem öğrenme yöneticisi olmadan da eskisi gibi çalışır). Yazma yalnızca yöneticidedir (atomik).
"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Dict

PATH = os.path.join(os.getcwd(), "data", "learning_governor.json")
TTL_S = 30.0
BOUNDS: Dict[str, tuple] = {"accel_scale": (0.6, 1.4), "rs_weight": (0.25, 2.0), "cont_slack": (0.0, 1.0),
                                "exit_tp_scale": (0.7, 1.5), "exit_sl_scale": (0.7, 1.3)}
CHOICES: Dict[str, tuple] = {"live_policy": ("FIXED", "TRAIL", "DYN", "DYN_PLUS", "DYN_HALF")}

_lock = threading.Lock()
_cache: Dict[str, Any] = {"ts": 0.0, "params": {}}


def set_path(path: str) -> None:
    """Test/özel dizin için; önbelleği sıfırlar."""
    global PATH
    PATH = path
    with _lock:
        _cache["ts"], _cache["params"] = 0.0, {}


def _load() -> Dict[str, Any]:
    now = time.time()
    with _lock:
        if now - _cache["ts"] < TTL_S:
            return _cache["params"]
    params: Dict[str, Any] = {}
    try:
        if os.path.exists(PATH):
            with open(PATH, "r", encoding="utf-8") as fh:
                params = (json.load(fh) or {}).get("params", {}) or {}
    except Exception:
        params = {}
    with _lock:
        _cache["ts"], _cache["params"] = now, params
    return params


def invalidate() -> None:
    with _lock:
        _cache["ts"] = 0.0


def get(name: str, default: Any = None) -> Any:
    v = _load().get(name, default)
    if name in BOUNDS:
        try:
            lo, hi = BOUNDS[name]
            return max(lo, min(hi, float(v)))
        except (TypeError, ValueError):
            return default
    if name in CHOICES and v not in CHOICES[name]:
        return default
    return v


def get_cell_adj() -> Dict[str, float]:
    """Tahta öğrenicisinin hücre puan ayarları ('boyut=dilim' -> puan). Bozuk/sınır dışı değer yok sayılır; hata = boş."""
    raw = _load().get("cell_adj") or {}
    out: Dict[str, float] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            if f == f and -6.0 <= f <= 4.0:
                out[str(k)] = f
    return out
