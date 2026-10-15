"""
Binance TR GERÇEK giriş kapısı (kullanıcı kararı 2026-10-15; global Binance açılana kadar geçerli).

Politika
  * Gerçek emir YALNIZ: ölçülmüş 'muazzam' tetik + varlığın Binance TR'de TRY çifti var + net hedef >= %4 + çöküş rejimi yok
    + hafıza karantinası ve Darwin duruşu izin veriyor + tam skor barajı (şeridin -2 gevşetmesi gerçek parada YOK).
  * BÜTÇEYİ BOT YÖNETİR: harcanabilir tutar = min(tavan 10.000 TL - kullanılan, gerçek serbest TRY bakiyesi - %2 komisyon/kayma payı).
    Bakiye azsa ona göre dinamik; bakiye bilinemezse GİRİLMEZ (fail-closed).
  * Kaç varlığa girileceği ve bölüşüm dinamik: her giriş kalan bütçenin 1/min(kalan yuva, 3) payını, fırsat kalitesine göre x0.7..x1.3
    ölçekleyerek alır (iyi fırsata daha çok, zayıfa daha az); tek varlık bütçenin en çok %50'si; sert üst sınır tr_live_max_positions.
  * Bu kapıdan geçmeyen her şey KÂĞIT defterinde (crypto_paper_budget $, crypto_max_positions) kalır; kâğıt işlemler gerçek bütçeyi tüketmez.

Tüm karar mantığı SAF fonksiyonlardadır (decide / capacity / plan_allocation): test edilebilir, borsaya bağımlı değildir.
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
SPLIT_DIVISOR_MAX = 3                                # kalan bütçe en çok 3'e bölünerek paylaştırılır (geometrik azalan paylar)
_STABLES = {"USDT", "USDC", "TRY", "BUSD", "TUSD", "FDUSD", "DAI"}

_listed_cache: Dict[str, Tuple[float, bool]] = {}
_rate_cache = {"rate": 0.0, "ts": 0.0}
_bal_cache = {"bal": 0.0, "ts": 0.0}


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


def quality_from_score(score: float, required_score: float) -> float:
    """Fırsat kalitesi 0..1: skorun barajı ne kadar aştığı (barajın %25'i = tam kalite)."""
    span = max(1.0, float(required_score) * 0.25)
    return max(0.0, min(1.0, (float(score) - float(required_score)) / span))


def plan_allocation(remaining_try: float, slots_left: int, quality: float = 0.5) -> float:
    """Bu giriş için ayrılacak TL (saf). Kalan bütçenin 1/min(yuva,3) payı x(0.7..1.3 kalite); tek varlık tavanı; asgari emir tutarı;
    giriş sonrası kalan artık asgarinin altındaysa artık da bu girişe katılır (küçük, kullanılamaz bakiye bırakılmaz)."""
    remaining_try = float(remaining_try)
    if slots_left <= 0 or remaining_try < MIN_ORDER_TRY:
        return 0.0
    single_cap = float(settings.tr_live_budget_try) * float(settings.tr_live_max_single_pct) / 100.0
    divisor = max(1, min(int(slots_left), SPLIT_DIVISOR_MAX))
    factor = 0.7 + 0.6 * max(0.0, min(1.0, float(quality)))
    alloc = remaining_try / divisor * factor
    alloc = min(alloc, single_cap, remaining_try)
    alloc = max(alloc, MIN_ORDER_TRY)
    if remaining_try - alloc < MIN_ORDER_TRY:                 # artık kullanılamayacak kadar küçük: hepsini (tek varlık tavanına kadar) kat
        alloc = min(remaining_try, single_cap)
    return round(alloc, 2)


def capacity(positions: Iterable[Any], usdtry: float, free_try: float, quality: float = 0.5) -> Dict[str, Any]:
    """Gerçek TR bütçe/kota durumu. nominal_value USD tutulur; TL'ye güncel USDT/TRY ile çevrilir.
    free_try ZORUNLU (gerçek serbest TRY bakiyesi): bilinmiyorsa 0 verilir ve giriş yapılmaz."""
    live = live_positions(positions)
    max_pos = max(1, int(settings.tr_live_max_positions))
    ceiling = float(settings.tr_live_budget_try)
    used_try = sum(float(getattr(p, "nominal_value", 0.0) or 0.0) for p in live) * float(usdtry or 0.0)
    spendable_balance = max(0.0, float(free_try or 0.0) * (1.0 - float(settings.tr_live_reserve_pct) / 100.0))
    remaining = max(0.0, min(ceiling - used_try, spendable_balance))
    slots_left = max(0, max_pos - len(live))
    alloc = plan_allocation(remaining, slots_left, quality)
    return {"count": len(live), "max_positions": max_pos, "budget_try": ceiling, "used_try": round(used_try, 2),
            "free_try": round(float(free_try or 0.0), 2), "spendable_try": round(spendable_balance, 2),
            "remaining_try": round(remaining, 2), "slots_left": slots_left, "alloc_try": alloc}


def decide(*, enabled: bool, listed: bool, mem_safe: bool, darwin_ok: bool, regime: str, score: float, required_score: float,
           tp_pct: float, cost_pct: float, caps: Dict[str, Any], usdtry: float, min_net_tp: float = 4.0,
           darwin_regime: str = "", tr_mode: str = "ACIK", quality: Optional[float] = None) -> Tuple[bool, str]:
    """Gerçek TR girişine izin var mı? (ok, neden). Tüm koşullar VE'lenir; ilk başarısız koşulun nedeni döner.
    tr_mode: senaryo oyun kitabının modu (ACIK / ELIT / KAPALI) — politikayı yalnız daha da KISITLAR."""
    if not enabled:
        return False, "TR_LIVE_KAPALI"
    if not (usdtry and usdtry > 0):
        return False, "USDTRY_YOK"
    if not listed:
        return False, "BINANCE_TR_DE_YOK"
    if str(regime or "").upper() in PANIC_REGIMES or str(darwin_regime or "").upper() in PANIC_REGIMES:
        return False, "COKUS_REJIMI"
    mode = str(tr_mode or "ACIK").upper()
    if mode == "KAPALI":
        return False, "SENARYO_DEFANS(gerçek para kapalı)"
    if mode == "ELIT":
        from services.engine.scenario_playbook import ELITE_QUALITY
        q = quality_from_score(score, required_score) if quality is None else float(quality)
        if q < ELITE_QUALITY:
            return False, f"SENARYO_BEKLE(yalnız elit: kalite {q:.2f}<{ELITE_QUALITY})"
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
        return False, f"BUTCE_YETERSIZ(kalan {caps.get('remaining_try')} TL, serbest {caps.get('free_try')} TL)"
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


def try_balance() -> float:
    """Binance TR serbest TRY bakiyesi (10 sn önbellek). Alınamazsa 0 -> bütçe 0, giriş yapılmaz (fail-closed)."""
    if time.time() - _bal_cache["ts"] < 10:
        return _bal_cache["bal"]
    bal = 0.0
    try:
        from services.broker.factory import get_broker
        b = get_broker("BINANCE")
        c = getattr(b, "client", None)
        if c is not None:
            bal = float((c.get_asset_balance("TRY") or {}).get("free", 0.0) or 0.0)
    except Exception as e:
        logger.debug(f"[TR LIVE] TRY bakiyesi alınamadı: {e}")
        bal = 0.0
    _bal_cache.update(bal=bal, ts=time.time())
    return bal


def live_capacity(positions: Iterable[Any], quality: float = 0.5) -> Dict[str, Any]:
    """Üretim sarmalayıcısı: güncel kur + gerçek TRY bakiyesiyle kapasite; kur/bakiye yoksa bütçe 0 olur."""
    rate = usdt_try_rate()
    caps = capacity(positions, rate, try_balance(), quality)
    caps["usdtry"] = rate
    return caps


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
              broker: Optional[Any] = None, quality: float = 0.5) -> Dict[str, Any]:
    """Router'ın SAVUNMA katmanı: auto_runner'ın bayrağına güvenmeden bütçe/kota/liste/hedefi GERÇEK bakiyeyle yeniden doğrular.
    (hafıza/Darwin/skor kapıları çağıran auto_runner'da çalışmıştır; burada bütçe, borsa gerçekleri ve senaryo modu yeniden kontrol edilir.)"""
    try:
        from services.engine.scenario_playbook import scenario_playbook
        tr_mode, _bonus = scenario_playbook.tr_mode("CRYPTO")
    except Exception:
        tr_mode = "ACIK"                                          # oyun kitabı okunamazsa auto_runner'daki kontrol geçerli kalır
    caps = live_capacity(positions, quality)
    ok, why = decide(enabled=bool(settings.tr_live_entries), listed=is_listed_on_tr(symbol, broker), mem_safe=True,
                     darwin_ok=True, regime=regime, score=10.0, required_score=0.0, tp_pct=tp_pct, cost_pct=cost_pct,
                     caps=caps, usdtry=caps["usdtry"], min_net_tp=float(settings.tr_live_min_net_tp_pct),
                     tr_mode=tr_mode, quality=quality)
    return {"ok": ok, "reason": why, "caps": caps, "usdtry": caps["usdtry"]}
