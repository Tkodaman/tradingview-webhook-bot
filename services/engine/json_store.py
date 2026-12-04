"""Paylaşılan JSON dosyaları için atomik yazma + süreç içi kilitli oku-değiştir-yaz.

data/darwin_genetics.json üç motor tarafından (arena rotasyonu, turnuva, evrim) yazılıyor. Düz open("w") ile
yazım yarıda kesilirse dosya boş/bozuk kalıyor, eşzamanlı oku-değiştir-yaz ise birinin eklediği anahtarları
siliyordu. Burada: geçici dosya + os.replace (atomik) ve dosya başına kilit.
"""
import json
import os
import tempfile
import threading
from typing import Any, Callable, Dict

_LOCKS: Dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: str) -> threading.RLock:
    key = os.path.abspath(path)
    with _LOCKS_GUARD:
        lk = _LOCKS.get(key)
        if lk is None:
            lk = _LOCKS[key] = threading.RLock()
        return lk


def atomic_write_json(path: str, data: Any, indent: int = 2) -> None:
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=indent, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: str, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def update_json(path: str, mutate: Callable[[Dict[str, Any]], Any]) -> Dict[str, Any]:
    """Kilit altında oku -> mutate(dict) -> atomik yaz. Okunamayan/bozuk dosya boş sözlük sayılır.
    mutate False dönerse yazılmaz."""
    with _lock_for(path):
        cur = read_json(path, {})
        if not isinstance(cur, dict):
            cur = {}
        res = mutate(cur)
        if res is not False:
            atomic_write_json(path, cur)
        return cur
