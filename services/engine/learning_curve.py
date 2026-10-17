"""Recorded-history statistics; never generate preview performance.

Gölge arena arşivi (kapanmış otonom işlemler, maliyet düşülmüş NET sonuç) varsa eğri ondan çizilir; yoksa kayıtlı işlem geçmişinden.
Eğri KAYAN PENCERELİDİR (son WINDOW işlem): ilk işlemden kümülatif oran yüzlerce işlemden sonra düzleşir ve son günlerdeki
değişimi gizler. Kayıt yoksa boş döner (eskiden sahte bir 'Darwin simülasyonu' eğrisi üretiliyordu).
"""
import math
from collections.abc import Mapping

WINDOW = 50
MIN_ARENA = 10


def _point(ts, window):
    wins = sum(1 for p in window if p > 0)
    profit = sum(p for p in window if p > 0)
    loss = -sum(p for p in window if p < 0)
    return {
        "date": ts[:16],
        "win_rate": round(wins / len(window) * 100, 1),
        "profit_factor": round(profit / loss, 2) if loss else None,
        "net_avg": round(sum(window) / len(window), 3),
        "n": len(window),
    }


def _rolling(valid, window=WINDOW):
    valid.sort(key=lambda item: item[0])
    pnls = [p for _, p in valid]
    return [_point(ts, pnls[max(0, i + 1 - window): i + 1]) for i, (ts, _) in enumerate(valid)]


def _empty():
    return {"status": "success", "data_source": "NO_DATA", "provenance_verified": False, "is_synthetic": False,
            "sample_count": 0, "window": WINDOW, "learning_curve": []}


def build_learning_curve(trades):
    valid = []
    for trade in trades:
        row = dict(trade) if isinstance(trade, Mapping) else trade.model_dump()
        if row.get("is_synthetic") or row.get("data_source") == "SYNTHETIC_PREVIEW":
            continue
        pnl = row.get("pnl_pct")
        timestamp = row.get("timestamp")
        if isinstance(pnl, bool) or not isinstance(pnl, (int, float)):
            continue
        if not math.isfinite(pnl) or not isinstance(timestamp, str) or not timestamp:
            continue
        valid.append((timestamp, float(pnl)))
    if not valid:
        return _empty()
    return {
        "status": "success",
        "data_source": "RECORDED_TRADE_HISTORY",
        "provenance_verified": False,
        "is_synthetic": False,
        "sample_count": len(valid),
        "window": WINDOW,
        "learning_curve": _rolling(valid),
    }


def build_arena_curve(rows, fallback_trades=()):
    """Gölge arena arşivinden NET (maliyet düşülmüş) kayan pencereli eğri; arşiv küçükse kayıtlı işlem geçmişine düşer."""
    from services.engine.loss_guard import net_pct
    valid = []
    for r in rows or []:
        ts = r.get("closed_at") or r.get("opened_at")
        if not isinstance(ts, str) or not ts or r.get("pnl_pct") is None:
            continue
        try:
            p = net_pct(r)
        except (TypeError, ValueError):
            continue
        if math.isfinite(p):
            valid.append((ts, p))
    if len(valid) < MIN_ARENA:
        return build_learning_curve(fallback_trades)
    return {
        "status": "success",
        "data_source": "SHADOW_ARENA_NET",
        "provenance_verified": True,
        "is_synthetic": False,
        "sample_count": len(valid),
        "window": WINDOW,
        "learning_curve": _rolling(valid),
    }
