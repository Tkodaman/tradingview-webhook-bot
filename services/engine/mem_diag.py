"""
BELLEK TEŞHİSİ (25 Eki 2026): tv-bot RSS'i 3 saatte ~413 MB -> ~825 MB büyüdü. Tahmin yerine ölçüm:
süreç RSS'i, en çok bulunan nesne türleri ve modül/tekil nesnelerdeki en büyük kaplar (dict/list/set/deque).
İki çağrı arasındaki fark neyin büyüdüğünü gösterir. Yalnız okur; hiçbir işlemi/durumu değiştirmez.
(Ders: OpenTerminal cache.ts — dış girdiyle büyüyen kaplar sınırlı olmalı.)
"""
from __future__ import annotations

import collections
import gc
import sys
import time
from typing import Any, Dict, List, Tuple

CONTAINERS = (dict, list, set, collections.deque, collections.OrderedDict, collections.defaultdict)
PREFIXES = ("services.", "routers.", "core.", "main")
_last: Dict[str, Any] = {}


def rss_mb() -> float:
    try:
        with open("/proc/self/status", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
    except OSError:
        pass
    return -1.0


def _size(v: Any) -> int:
    try:
        return len(v)
    except Exception:
        return 0


def big_containers(top: int = 25) -> List[Tuple[str, int]]:
    """SAF olmayan ama yalnız okuyan: modül globalleri ve onların tekil nesnelerinin __dict__ alanlarındaki kapların uzunluğu."""
    out: Dict[str, int] = {}
    for mname, mod in list(sys.modules.items()):
        if not mname.startswith(PREFIXES) or mod is None:
            continue
        for k, v in list(vars(mod).items()):
            if k.startswith("__"):
                continue
            if isinstance(v, CONTAINERS):
                out[f"{mname}.{k}"] = _size(v)
            elif hasattr(v, "__dict__") and type(v).__module__ == mname:      # modüldeki tekil nesne (örn. live_trade_manager)
                for ak, av in list(vars(v).items()):
                    if isinstance(av, CONTAINERS):
                        out[f"{mname}.{k}.{ak}"] = _size(av)
    return sorted(out.items(), key=lambda x: -x[1])[:top]


def type_counts(top: int = 15) -> List[Tuple[str, int]]:
    c = collections.Counter(type(o).__name__ for o in gc.get_objects())
    return c.most_common(top)


def report() -> Dict[str, Any]:
    t0 = time.time()
    rss = rss_mb()
    conts = big_containers()
    types = type_counts()
    prev = _last.copy()
    delta = {}
    if prev.get("conts"):
        pc = dict(prev["conts"])
        delta = {k: v - pc.get(k, 0) for k, v in conts if v - pc.get(k, 0) != 0}
    _last.update(ts=t0, rss=rss, conts=conts)
    return {"rss_mb": rss, "since_last_s": round(t0 - prev["ts"], 0) if prev.get("ts") else None,
            "rss_delta_mb": round(rss - prev["rss"], 1) if prev.get("rss") else None,
            "largest_containers": conts, "container_delta_since_last": delta, "object_types": types,
            "took_s": round(time.time() - t0, 2), "mode": "SALT OKUMA (teşhis)"}
