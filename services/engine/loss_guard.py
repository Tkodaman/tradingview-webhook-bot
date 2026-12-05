"""
KAYIP KORUMASI (Darwinist, veriye dayalı) — gölge arena girişlerini geçmiş sonuçlara göre uyarlar
================================================================================================
Canlı VPS arşivinden (131 gölge işlem, 13-14.10.2026) çıkan kanıtlar:
  * Girişlerin %68'i PANIC_CRASH/DEFENSE rejiminde açılmış: 89 işlem, isabet %47, toplam -%20.8. TRENDING_BULL'da 35 işlem,
    isabet %74, +%6.0; MEGA_BULL %86.   -> kötü rejimde aynı gevşek giriş kapısı sistematik kayıp üretiyordu.
  * 15 stop-out toplam -%19.0 (ort -%1.27): kazançlar (ort +%0.45) bunu karşılamıyor (getiri/risk 0.58).
  * Aynı sembole art arda giriş: SUI 5 kez (-%3.9), RUNE 5, ALGO 4 (-%2.1), NEAR 4 (-%2.2); yeniden giriş kısıtı yalnız 15-30 dk.
  * 'is_win' = çıkış>=giriş: işlem maliyeti hesaba katılmıyor, 0 getiri "kazanç" sayılıyordu.

Burada: (1) rejim bazlı beklenti (maliyet düşülmüş) -> giriş kapısı sıkılaşır/gevşer, (2) art arda kayıpta artan karantina,
(3) maliyet-duyarlı kazanç tanımı. Keşif (exploration) korunur: kapı hiçbir zaman tamamen kapanmaz (VCP/füze + yüksek skor girer).
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Dict, List, Optional

CRASH_REGIMES = {"PANIC_CRASH", "CRASH", "CAPITULATION"}
WINDOW_S = 7 * 86400
MIN_SAMPLES = 15
BAD_EXPECTANCY = -0.05        # % (maliyet düşülmüş ort. net getiri) altı: defansif
GOOD_EXPECTANCY = 0.10
# Gölge arena bir LABORATUVAR: kötü rejimde/bağlamda tamamen durmaz (öğrenme için örnek gerekir), "PROBE" = düşük maruziyetle
# keşif (piyasa başına en fazla 1 açık, skor>=75). Gerçek para korunması ayrı katmanda (market_sniffer.size_mult, makro radar).
DEFENSIVE = {"min_tier": 2, "min_score": 75.0, "max_open_per_market": 1}
PROBE = DEFENSIVE
NORMAL = {"min_tier": 2, "min_score": 70.0, "max_open_per_market": 4}
COOLDOWN_BASE_S = 1800        # ilk kayıptan sonra 30 dk
COOLDOWN_MAX_S = 4 * 3600
STREAK_WINDOW_S = 6 * 3600


def _parse_ts(s: Any) -> Optional[float]:
    return _parse_ts_str(str(s or ""))


@lru_cache(maxsize=65536)     # aynı zaman damgası metni tekrar tekrar ayrıştırılmasın (strptime pahalı)
def _parse_ts_str(s: str) -> Optional[float]:
    for fmt in ("%Y-%m-%d %H:%M:%S UTC", "%Y-%m-%d %H:%M UTC", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s.strip(), fmt).replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
    return None


def round_trip_cost_pct(market: str) -> float:
    try:
        from core.markets import get_profile
        return float(get_profile(market).round_trip_cost_pct)
    except Exception:
        return {"CRYPTO": 0.2, "NASDAQ": 0.1, "BIST": 0.3}.get(str(market).upper(), 0.2)


def net_pct(row: Dict[str, Any]) -> float:
    """Arşiv satırı için maliyet düşülmüş getiri (%)."""
    return float(row.get("pnl_pct") or 0.0) - round_trip_cost_pct(row.get("market_group", "CRYPTO"))


def is_net_win(pnl_pct: float, market: str) -> bool:
    """Maliyet-duyarlı kazanç: brüt getiri gidiş-dönüş maliyetini aşmalı (0 getiri artık kazanç sayılmaz)."""
    return pnl_pct - round_trip_cost_pct(market) > 0.0


def regime_stats(rows: List[Dict[str, Any]], regime: str, now: Optional[float] = None) -> Dict[str, Any]:
    now = now or time.time()
    sel = []
    for r in rows:
        if (r.get("market_conditions") or {}).get("regime") != regime:
            continue
        ts = _parse_ts(r.get("closed_at"))
        if ts is not None and now - ts > WINDOW_S:
            continue
        sel.append(r)
    n = len(sel)
    if not n:
        return {"n": 0, "hit": None, "avg_net": None, "total_net": 0.0}
    nets = [net_pct(r) for r in sel]
    return {"n": n, "hit": round(100.0 * sum(1 for x in nets if x > 0) / n, 1), "avg_net": round(sum(nets) / n, 3),
            "total_net": round(sum(nets), 2)}


def admission_policy(regime: str, stats: Dict[str, Any]) -> Dict[str, Any]:
    """Rejim beklentisine göre giriş kapısı. Veri azsa kriz rejimlerinde ihtiyatlı önsel, diğerlerinde normal."""
    if stats["n"] >= MIN_SAMPLES:
        if stats["avg_net"] < BAD_EXPECTANCY:
            return dict(DEFENSIVE, mode="PROBE", why=f"{regime}: n={stats['n']} ort net {stats['avg_net']:+.2f}% < {BAD_EXPECTANCY}% -> düşük maruziyetle keşif")
        return dict(NORMAL, mode="NORMAL", why=f"{regime}: n={stats['n']} ort net {stats['avg_net']:+.2f}%")
    if regime in CRASH_REGIMES:
        return dict(DEFENSIVE, mode="PROBE", why=f"{regime}: örnek az (n={stats['n']}), kriz rejimi: düşük maruziyetle keşif")
    return dict(NORMAL, mode="NORMAL", why=f"{regime}: örnek az (n={stats['n']}), normal")


def may_enter(policy: Dict[str, Any], tier: int, score: float, open_in_market: int) -> bool:
    return tier >= policy["min_tier"] and score >= policy["min_score"] and open_in_market < policy["max_open_per_market"]


def loss_streak_cooldown(symbol: str, rows: List[Dict[str, Any]], now: Optional[float] = None) -> float:
    """Aynı sembolde son 6 saatteki ART ARDA zararlı kapanışlara göre artan karantina (sn). 0 = yok."""
    now = now or time.time()
    mine = []
    for r in rows:
        if r.get("symbol", "").upper() != symbol.upper():
            continue
        ts = _parse_ts(r.get("closed_at"))
        if ts is not None and now - ts <= STREAK_WINDOW_S:
            mine.append((ts, net_pct(r)))
    mine.sort(reverse=True)
    streak, last_ts = 0, None
    for ts, v in mine:
        if v >= 0:
            break
        streak += 1
        last_ts = last_ts or ts
    if streak == 0:
        return 0.0
    dur = min(COOLDOWN_MAX_S, COOLDOWN_BASE_S * (2 ** (streak - 1)))
    return max(0.0, (last_ts + dur) - now)


def current_regime() -> str:
    try:
        from services.engine.autonomous_council import autonomous_council
        return str((autonomous_council.current_state or {}).get("active_regime") or "UNKNOWN")
    except Exception:
        return "UNKNOWN"


_cache: Dict[str, Any] = {"k": None, "v": None}


def policy_now(rows: List[Dict[str, Any]], now: Optional[float] = None) -> Dict[str, Any]:
    """Güncel rejim için giriş politikası (30 sn önbellekli: matris başına yüzlerce çağrı olur)."""
    now = now or time.time()
    reg = current_regime()
    key = (reg, len(rows), int(now // 30))
    if _cache["k"] == key:
        return _cache["v"]
    val = dict(admission_policy(reg, regime_stats(rows, reg, now)), regime=reg)
    _cache["k"], _cache["v"] = key, val
    return val
