"""
Binance TR GERÇEK giriş kapısı (kullanıcı kararı 2026-10-15; global Binance açılana kadar geçerli).

Politika
  * Gerçek emir YALNIZ: ölçülmüş 'muazzam' tetik + varlığın Binance TR'de TRY çifti var + net hedef >= %4 + çöküş rejimi yok
    + hafıza karantinası ve Darwin duruşu izin veriyor + tam skor barajı (şeridin -2 gevşetmesi gerçek parada YOK).
  * Toplam bütçe settings.tr_live_budget_try TL, eşzamanlı en çok settings.tr_live_max_positions varlık (varlık başına bütçe/adet).
  * Bu kapıdan geçmeyen her şey KÂĞIT defterinde (crypto_paper_budget $, crypto_max_positions) kalır; kâğıt işlemler gerçek kotayı tüketmez.

Tüm karar mantığı SAF fonksiyonlardadır (decide / capacity): test edilebilir, borsaya bağımlı değildir.
"""
from __future__ import annotations

import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core.config import settings
from core.logger import logger

ACTIVE_STATUSES = ("OPEN", "PENDING_BROKER", "PENDING_CLOSE")
PANIC_REGIMES = ("PANIC_CRASH", "CRASH", "CAPITULATION")
WEAK_REGIMES = ("SIDEWAYS", "BEAR", "CRASH")        # kripto rejim kalkanı: bu rejimlerde skor barajı +0.5 yükselir
MIN_ORDER_TRY = 150.0                                # bundan küçük TL tutarında gerçek emir verilmez (borsa asgari tutarı + komisyon payı)
_STABLES = {"USDT", "USDC", "TRY", "BUSD", "TUSD", "FDUSD", "DAI"}

_listed_cache: Dict[str, Tuple[float, bool]] = {}
_rate_cache = {"rate": 0.0, "ts": 0.0}


def base_asset(symbol: str) -> str:
    s = str(symbol or "").upper().split(":")[-1].replace("/", "").replace("-", "")
    for suf in ("_TRY", "_USDT", "TRY", "USDT", "USD"):
        if s.endswith(suf) and len(s) > len(suf):
            return s[: -len(suf)]
    return s


def live_positions(positions: Iterable[Any]) -> List[Any]:
    """Botun KENDİ gerçek TR girişleri (tr_live=True). Kullanıcının elle aldığı/senkronla sahiplenilen bakiyeler sayılmaz."""
    return [p for p in positions
            if str(getattr(p, "market", "")).upper() == "CRYPTO" and not getattr(p, "is_paper", False)
            and bool(getattr(p, "tr_live", False)) and getattr(p, "status", "") in ACTIVE_STATUSES]


def capacity(positions: Iterable[Any], usdtry: float) -> Dict[str, Any]:
    """Gerçek TR bütçe/kota durumu. nominal_value USD tutulur; TL'ye güncel USDT/TRY ile çevrilir."""
    live = live_positions(positions)
    max_pos = max(1, int(settings.tr_live_max_positions))
    budget = float(settings.tr_live_budget_try)
    used_try = sum(float(getattr(p, "nominal_value", 0.0) or 0.0) for p in live) * float(usdtry or 0.0)
    remaining = max(0.0, budget - used_try)
    slots_left = max(0, max_pos - len(live))
    per_pos = budget / max_pos
    alloc = min(per_pos, remaining) if slots_left > 0 else 0.0
    return {"count": len(live), "max_positions": max_pos, "budget_try": budget, "used_try": round(used_try, 2),
            "remaining_try": round(remaining, 2), "slots_left": slots_left, "per_position_try": round(per_pos, 2),
            "alloc_try": round(alloc, 2)}


def decide(*, enabled: bool, listed: bool, mem_safe: bool, darwin_ok: bool, regime: str, score: float, required_score: float,
           tp_pct: float, cost_pct: float, caps: Dict[str, Any], usdtry: float, min_net_tp: float = 4.0,
           darwin_regime: str = "") -> Tuple[bool, str]:
    """Gerçek TR girişine izin var mı? (ok, neden). Tüm koşullar VE'lenir; ilk başarısız koşulun nedeni döner."""
    if not enabled:
        return False, "TR_LIVE_KAPALI"
    if not (usdtry and usdtry > 0):
        return False, "USDTRY_YOK"
    if not listed:
        return False, "BINANCE_TR_DE_YOK"
    if str(regime or "").upper() in PANIC_REGIMES or str(darwin_regime or "").upper() in PANIC_REGIMES:
        return False, "COKUS_REJIMI"
    if not mem_safe:
        return False, "HAFIZA_KARANTINASI"
    if not darwin_ok:
        return False, "DARWIN_DEFANS"
    need = float(required_score) + (0.5 if str(regime or "").upper() in WEAK_REGIMES else 0.0)
    if float(score) < need:
        return False, f"SKOR_YETERSIZ({score}<{need})"
    net_tp = float(tp_pct) - float(cost_pct)
    if net_tp < float(min_net_tp):
        return False, f"NET_HEDEF_DUSUK(%{net_tp:.2f}<%{min_net_tp})"
    if caps.get("slots_left", 0) <= 0:
        return False, f"KOTA_DOLU({caps.get('count')}/{caps.get('max_positions')})"
    if caps.get("alloc_try", 0.0) < MIN_ORDER_TRY:
        return False, f"BUTCE_YETERSIZ({caps.get('alloc_try')} TL)"
    return True, "OK"


# ── Borsa/ağ bağımlı yardımcılar (kararı vermez, veri getirir) ─────────────────────────────────────────────
def usdt_try_rate() -> float:
    """USDT/TRY (30 sn önbellek). Alınamazsa 0 -> kapı kapalı kalır (sabit kur uydurulmaz)."""
    if _rate_cache["rate"] > 0 and time.time() - _rate_cache["ts"] < 30:
        return _rate_cache["rate"]
    try:
        from services.broker.factory import get_broker
        b = get_broker("BINANCE")
        c = getattr(b, "public_client", None) or getattr(b, "client", None)
        if c is not None:
            r = float(c.get_symbol_ticker(symbol="USDTTRY").get("price", 0) or 0)
            if r > 0:
                _rate_cache.update(rate=r, ts=time.time())
                return r
    except Exception as e:
        logger.debug(f"[TR LIVE] USDT/TRY alınamadı: {e}")
    return 0.0


def is_listed_on_tr(symbol: str, broker: Optional[Any] = None) -> bool:
    """Varlığın Binance TR'de TRY çifti var mı? (10 dk önbellek; hata = False: fail-closed)"""
    base = base_asset(symbol)
    if not base or base in _STABLES:
        return False
    hit = _listed_cache.get(base)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    ok = False
    try:
        if broker is None:
            from services.broker.factory import get_broker
            broker = get_broker("BINANCE")
        info = broker.client.get_symbol_info(f"{base}_TRY") if getattr(broker, "client", None) else {}
        ok = bool(info) and str(info.get("quoteAsset", "TRY")).upper() == "TRY"
    except Exception as e:
        logger.debug(f"[TR LIVE] {base}_TRY liste kontrolü başarısız: {e}")
        ok = False
    _listed_cache[base] = (time.time(), ok)
    return ok


def authorize(symbol: str, tp_pct: float, cost_pct: float, positions: Iterable[Any], regime: str = "",
              broker: Optional[Any] = None) -> Dict[str, Any]:
    """Router'ın SAVUNMA katmanı: auto_runner'ın bayrağına güvenmeden bütçe/kota/liste/hedefi yeniden doğrular.
    (hafıza/Darwin/skor kapıları çağıran auto_runner'da çalışmıştır; burada bütçe ve borsa gerçekleri yeniden kontrol edilir.)"""
    usdtry = usdt_try_rate()
    caps = capacity(positions, usdtry)
    ok, why = decide(enabled=bool(settings.tr_live_entries), listed=is_listed_on_tr(symbol, broker), mem_safe=True,
                     darwin_ok=True, regime=regime, score=10.0, required_score=0.0, tp_pct=tp_pct, cost_pct=cost_pct,
                     caps=caps, usdtry=usdtry, min_net_tp=float(settings.tr_live_min_net_tp_pct))
    return {"ok": ok, "reason": why, "caps": caps, "usdtry": usdtry}
