"""
ÇIKTI ETİKETLEME — 'net +%X hedefe, stopa gitmeden ulaştı mı?' (saf, ağ/IO'suz)
================================================================================
Amaç (kullanıcı hedefi): yükselecek NET %4-5 aday. Etiket yol-bağımlıdır: sonraki mumlarda önce TP mi SL mi görüldü?
Aynı mumda ikisi birden görülürse MUHAFAZAKÂR davranılır: SL sayılır (sıra bilinemez; iyimser etiket kandırır).
Maliyet düşülür: TP için brüt hedef = net hedef + gidiş-dönüş maliyet; SL için net = -(SL + maliyet).
"""
from __future__ import annotations

import math
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

Candle = Tuple[int, float, float, float, float]      # (açılış_ms, o, h, l, c)


def label_path(entry: float, candles: Sequence[Candle], target_net_pct: float = 4.0, sl_pct: float = 2.0,
               cost_pct: float = 0.2, hold_min: float = 180.0, bar_min: float = 5.0) -> Optional[Dict[str, Any]]:
    """candles: girişten SONRAKİ mumlar (zaman sıralı). Dönen: {outcome TP|SL|TIMEOUT, net_pct, minutes, mfe_pct, mae_pct, ambiguous}.
    Yeterli mum yoksa (hold süresinin yarısından azı) None: etiketlenemez, uydurma yok."""
    if entry <= 0 or not candles:
        return None
    n_max = max(1, int(round(hold_min / bar_min)))
    bars = list(candles)[:n_max]
    if len(bars) < max(1, n_max // 2):
        return None
    tp_px = entry * (1.0 + (target_net_pct + cost_pct) / 100.0)
    sl_px = entry * (1.0 - sl_pct / 100.0)
    mfe = mae = 0.0
    for i, (_, _o, h, l, _c) in enumerate(bars):
        mfe = max(mfe, (h / entry - 1.0) * 100.0)
        mae = min(mae, (l / entry - 1.0) * 100.0)
        hit_tp, hit_sl = h >= tp_px, l <= sl_px
        if hit_sl:        # aynı mumda ikisi de görüldüyse SL (ambiguous=True)
            return {"outcome": "SL", "net_pct": round(-(sl_pct + cost_pct), 3), "minutes": (i + 1) * bar_min,
                    "mfe_pct": round(mfe, 3), "mae_pct": round(mae, 3), "ambiguous": bool(hit_tp)}
        if hit_tp:
            return {"outcome": "TP", "net_pct": round(target_net_pct, 3), "minutes": (i + 1) * bar_min,
                    "mfe_pct": round(mfe, 3), "mae_pct": round(mae, 3), "ambiguous": False}
    last = bars[-1][4]
    return {"outcome": "TIMEOUT", "net_pct": round((last / entry - 1.0) * 100.0 - cost_pct, 3), "minutes": len(bars) * bar_min,
            "mfe_pct": round(mfe, 3), "mae_pct": round(mae, 3), "ambiguous": False}


def breakeven_hit_rate(target_net_pct: float = 4.0, sl_pct: float = 2.0, cost_pct: float = 0.2) -> float:
    """Zaman aşımı ~0 net varsayımıyla başabaş TP isabet oranı (0-1): kayıp/(kazanç+kayıp)."""
    loss = sl_pct + cost_pct
    return loss / (target_net_pct + loss)


def wilson_lower(wins: int, n: int, z: float = 1.645) -> Optional[float]:
    """İsabet oranının Wilson alt sınırı (tek yönlü %95). Küçük örnekte şişirilmiş oranı törpüler."""
    if n <= 0:
        return None
    p = wins / n
    den = 1.0 + z * z / n
    centre = p + z * z / (2 * n)
    adj = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)
    return max(0.0, (centre - adj) / den)


def aggregate(rows: Iterable[Dict[str, Any]], key: Callable[[Dict[str, Any]], Any]) -> Dict[Any, Dict[str, Any]]:
    """rows: etiketli kayıtlar ({outcome, net_pct, ...}). key -> {n, tp, sl, timeout, hit_pct, hit_lo_pct, avg_net_pct}."""
    groups: Dict[Any, List[Dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(key(r), []).append(r)
    out: Dict[Any, Dict[str, Any]] = {}
    for k, lst in groups.items():
        n = len(lst)
        tp = sum(1 for r in lst if r["outcome"] == "TP")
        lo = wilson_lower(tp, n)
        out[k] = {"n": n, "tp": tp, "sl": sum(1 for r in lst if r["outcome"] == "SL"),
                  "timeout": sum(1 for r in lst if r["outcome"] == "TIMEOUT"),
                  "hit_pct": round(100.0 * tp / n, 1), "hit_lo_pct": None if lo is None else round(100.0 * lo, 1),
                  "avg_net_pct": round(sum(r["net_pct"] for r in lst) / n, 3)}
    return out


def thin(rows: Iterable[Dict[str, Any]], min_gap_s: float = 1800.0) -> List[Dict[str, Any]]:
    """Aynı (sembol, faz) için örtüşen örnekleri seyrelt: ardışık turlar bağımsız değildir, isabet oranı şişer. İlk örnek kalır."""
    last: Dict[Tuple[str, Any], float] = {}
    out = []
    for r in sorted(rows, key=lambda x: x["ts"]):
        k = (r["symbol"], r.get("phase"))
        if k in last and r["ts"] - last[k] < min_gap_s:
            continue
        last[k] = r["ts"]
        out.append(r)
    return out


# ── ızgara etiketi: aynı fiyat yolu, birçok (hedef, stop) çifti (çıkış çifti seçimi için) ─────────────────────────────
GRID_TP = (3.0, 4.0, 5.0, 6.0)
GRID_SL = (1.5, 2.0, 2.5)
BASE_PAIR = (4.0, 2.0)


def pair_key(tp: float, sl: float) -> str:
    return f"{tp:g}_{sl:g}"


def label_grid(entry: float, candles: Sequence[Candle], cost_pct: float = 0.2, hold_min: float = 180.0, bar_min: float = 5.0,
               tps: Sequence[float] = GRID_TP, sls: Sequence[float] = GRID_SL) -> Optional[Dict[str, List[Any]]]:
    """{'4_2': ['TP'|'SL'|'TO', net_pct], ...}. Etiketlenemiyorsa (yetersiz mum) None."""
    out: Dict[str, List[Any]] = {}
    for tp in tps:
        for sl in sls:
            r = label_path(entry, candles, tp, sl, cost_pct, hold_min, bar_min)
            if r is None:
                return None
            out[pair_key(tp, sl)] = [{"TIMEOUT": "TO"}.get(r["outcome"], r["outcome"]), r["net_pct"]]
    return out
