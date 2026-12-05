"""
İNCE LİKİDİTE KATMANI — $2M-$5M günlük hacimli varlıklar yarış havuzuna denetimle girer
======================================================================================
Ana havuz kapısı $5M kalır (gainers + hacim devleri aynen). $2M-$5M arası çiftler ayrı, KÜÇÜK bir kotaya ve ayrıca sıçrama
yuvalarına aday olur; yalnız aşağıdaki ölçülmüş denetimleri geçenler. Giriş kapıları (geç kalma, karantina, podyum) DEĞİŞMEZ;
katman yalnız havuza görünürlük verir, yarışta diğer satırlarla aynı puanla yarışır.

Neden denetim: ince tahtada maliyet (makas + kayma) %0.4 gidiş-dönüş varsayımını aşar. Makas ve işlem sayısı Binance 24 sa
ticker'ında ölçülür; ölçülemeyen satır elenir (uydurma yok).
"""
from __future__ import annotations

import math
import statistics
from typing import Any, Callable, Dict, Iterable, List, Sequence, Tuple

MAIN_MIN_QV = 5_000_000.0      # ana havuz barajı (değişmedi)
THIN_MIN_QV = 2_000_000.0      # ince katman tabanı
THIN_MAX_SPREAD_PCT = 0.15     # (ask-bid)/orta fiyat, % — üstü: maliyet gidiş-dönüş varsayımını aşar
THIN_MIN_TRADES = 2000         # 24 sa işlem sayısı — altı: hacim birkaç tek emirden ibaret olabilir
THIN_MAX_SLOTS = 6             # 80'lik havuzda ince katmana ayrılan en çok yuva
THIN_CHG_RANGE = (0.8, 8.5)    # ana havuzdaki "taze kırılım" koridoruyla aynı


def spread_pct(item: Dict[str, Any]) -> float | None:
    """24 sa ticker satırından makas yüzdesi; ölçülemezse None."""
    try:
        bid, ask = float(item["bidPrice"]), float(item["askPrice"])
    except (KeyError, TypeError, ValueError):
        return None
    if bid <= 0 or ask <= 0 or ask < bid:
        return None
    return (ask - bid) / ((ask + bid) / 2.0) * 100.0


# Son 24 sa ticker taramasındaki makaslar (ölçüm: gerçek maliyet, rapor önerisi C3). Davranışı değiştirmez; yalnız kayda geçer.
_LAST_SPREAD: Dict[str, float] = {}
_LAST_SPREAD_TS: float = 0.0
SPREAD_MAX_AGE_S = 3600.0


def spread_of(symbol: str, now: float | None = None) -> float | None:
    """Sembolün son ölçülen makası (%); yoksa ya da 1 saatten eskiyse None."""
    import time as _t
    if not _LAST_SPREAD or ((now or _t.time()) - _LAST_SPREAD_TS) > SPREAD_MAX_AGE_S:
        return None
    s = str(symbol or "").upper().replace("BINANCE:", "").replace("/", "").replace("_", "")
    for k in (s, s + "T" if s.endswith("USD") else None):
        if k and k in _LAST_SPREAD:
            return _LAST_SPREAD[k]
    return None


def audit_thin(item: Dict[str, Any]) -> Tuple[bool, str]:
    """İnce katman adayı (24 sa ticker satırı) için denetim: (geçti mi, neden kodu: makas_olculemedi | makas_genis | islem_az | ok)."""
    sp = spread_pct(item)
    if sp is None:
        return False, "makas_olculemedi"
    if sp > THIN_MAX_SPREAD_PCT:
        return False, "makas_genis"
    try:
        n = int(item.get("count") or 0)
    except (TypeError, ValueError):
        n = 0
    if n < THIN_MIN_TRADES:
        return False, "islem_az"
    return True, "ok"


def split_pairs(rows: Iterable[Dict[str, Any]], is_junk: Callable[[str], bool]) -> Dict[str, Any]:
    """24 sa ticker satırlarını ana ($5M+) ve denetimden geçmiş ince ($2M-$5M) çiftlere ayırır.
    Dönen: {'main': [...], 'thin': [...], 'thin_rejected': {neden: adet}}; her çift {'symbol','chg','vol'} (+ince için 'spread')."""
    main: List[Dict[str, Any]] = []
    thin: List[Dict[str, Any]] = []
    rejected: Dict[str, int] = {}
    spreads: Dict[str, float] = {}
    for item in rows:
        sym = item.get("symbol", "")
        if is_junk(sym):
            continue
        try:
            q_vol = float(item.get("quoteVolume", 0) or 0)
            chg = float(item.get("priceChangePercent", 0) or 0)
        except (TypeError, ValueError):
            continue
        _sp = spread_pct(item)
        if _sp is not None and q_vol >= THIN_MIN_QV:
            spreads[str(sym).upper()] = round(_sp, 4)
        if q_vol >= MAIN_MIN_QV:
            main.append({"symbol": sym, "chg": chg, "vol": q_vol})
        elif q_vol >= THIN_MIN_QV:
            ok, why = audit_thin(item)
            if ok:
                thin.append({"symbol": sym, "chg": chg, "vol": q_vol, "spread": round(spread_pct(item) or 0.0, 3)})
            else:
                rejected[why] = rejected.get(why, 0) + 1
    if spreads:
        global _LAST_SPREAD, _LAST_SPREAD_TS
        import time as _t
        _LAST_SPREAD, _LAST_SPREAD_TS = spreads, _t.time()
    return {"main": main, "thin": thin, "thin_rejected": rejected}


def pick_thin(thin_pairs: Iterable[Dict[str, Any]], k: int = THIN_MAX_SLOTS) -> List[Dict[str, Any]]:
    """Denetimi geçmiş ince çiftlerden taze kırılım koridorundakiler; ana havuzdaki gainers ile aynı sıralama formülü."""
    lo, hi = THIN_CHG_RANGE
    hits = [p for p in thin_pairs if lo <= p["chg"] <= hi]
    hits.sort(key=lambda p: p["vol"] * (1.0 + p["chg"] / 10.0), reverse=True)
    return hits[:k]


# Kanıta bağlı yuva sayısı: ince katman işlemlerinin (gölge arena, maliyet düşülmüş net %) ölçümü. Aynı döngüdeki satırlar
# birbirine bağlı olduğundan (küme düzeltmesi yok) eşikler bilerek sıkı tutulur; n<30 iken temel kota.
EVIDENCE_MIN_N = 30
SLOTS_FLOOR, SLOTS_CEIL = 3, 12
SLOT_STEPS = ((3.3, 12), (2.6, 10), (2.0, 8))   # (t eşiği, yuva)
T_BAD = -2.0


def slots_for(nets: Sequence[float], base: int = THIN_MAX_SLOTS) -> int:
    """Net getiri örneklerinden (ince katman, %) yuva sayısı: yeterli kanıt yoksa temel; anlamlı pozitifse artar, anlamlı negatifse tabana iner."""
    xs = [float(x) for x in nets if x is not None]
    n = len(xs)
    if n < EVIDENCE_MIN_N:
        return base
    sd = statistics.stdev(xs)
    if sd <= 0:
        return base
    t = statistics.fmean(xs) / (sd / math.sqrt(n))
    if t <= T_BAD:
        return SLOTS_FLOOR
    for thr, slots in SLOT_STEPS:
        if t >= thr:
            return min(SLOTS_CEIL, max(base, slots))
    return base
