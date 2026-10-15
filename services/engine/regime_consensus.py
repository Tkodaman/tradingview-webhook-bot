"""
REJİM KONSENSÜSÜ — üç ayrı 'rejim beyni'nin TEK okunur kararı
=============================================================
Sistemde rejimi üç modül ayrı ayrı üretir ve birbirine danışmaz:
  * Konsey (autonomous_council.current_state.active_regime) — kayıp koruması istatistiklerini bu etikete göre tutar.
  * Darwin duruşu (darwin_evolution_engine.state.active_stance) — kendi 'koklaması' + rejim motoru; periyodik güncellenir.
  * Rejim motoru (market_regime_engine.regime_engine.current_regimes) — piyasa başına (CRYPTO/NASDAQ/BIST).
Panelde 'Darwin GUARD (çöküş)' ile 'TRENDING_BULL' aynı anda görünüyordu. Bu modül hepsini toplar ve AÇIK kuralla tek karar verir:
  DEFANS: herhangi bir kaynak çöküş/ayı diyorsa (en temkinli kazanır — mevcut giriş kapılarıyla aynı yön, davranış değişmez).
  ATAK  : yalnız TÜM kaynaklar boğa/yükseliş diyorsa.
  NÖTR  : diğer durumlar.
Çelişki ve Darwin kararının yaşı ayrıca raporlanır. Saf (girdi sözlükleri); okuma yardımcıları hata yutar.
"""
from __future__ import annotations

import time
from typing import Any, Dict, Optional

DEFENSIVE = {"PANIC_CRASH", "CRASH", "BEAR", "GUARD", "TRENDING_BEAR", "RISK_OFF"}
BULLISH = {"BULL", "MEGA_BULL", "TRENDING_BULL", "ATTACK", "PARABOLIC_SURF", "RISK_ON"}
STALE_DARWIN_S = 3 * 3600.0


def _cls(label: Optional[str]) -> Optional[str]:
    if not label:
        return None
    u = str(label).upper()
    if u in DEFENSIVE or "CRASH" in u or "BEAR" in u:
        return "DEF"
    if u in BULLISH or "BULL" in u:
        return "ATT"
    return "NEU"


def decide(sources: Dict[str, Optional[str]], darwin_age_s: Optional[float] = None) -> Dict[str, Any]:
    """sources: {ad: etiket}. Dönen: {stance, sources, classes, conflict, why, darwin_stale}."""
    classes = {k: _cls(v) for k, v in sources.items() if v}
    vals = [c for c in classes.values() if c]
    if not vals:
        stance, why = "BİLİNMİYOR", "hiçbir rejim kaynağı okunamadı"
    elif "DEF" in vals:
        stance = "DEFANS"
        why = "en az bir kaynak çöküş/ayı diyor: " + ", ".join(f"{k}={sources[k]}" for k, c in classes.items() if c == "DEF")
    elif all(c == "ATT" for c in vals):
        stance, why = "ATAK", "tüm kaynaklar yükseliş diyor"
    else:
        stance, why = "NÖTR", "kaynaklar karışık/yatay"
    conflict = "DEF" in vals and "ATT" in vals
    stale = darwin_age_s is not None and darwin_age_s > STALE_DARWIN_S
    return {"stance": stance, "sources": {k: v for k, v in sources.items() if v}, "classes": classes, "conflict": conflict,
            "why": why, "darwin_age_min": None if darwin_age_s is None else int(darwin_age_s / 60), "darwin_stale": stale}


def current() -> Dict[str, Any]:
    """Canlı modüllerden oku ve PİYASA BAŞINA karar ver (her kaynak ayrı try: biri okunamazsa diğerleri sürer).
    Darwin duruşu kripto rejiminden türer: yalnız CRYPTO kararına girer (BIST'in ayı rejimi kriptoyu 'defans'a sokmaz)."""
    council = darwin = None
    age = None
    regimes: Dict[str, Any] = {}
    try:
        from services.engine.autonomous_council import autonomous_council
        council = (autonomous_council.current_state or {}).get("active_regime")
    except Exception:
        pass
    try:
        from services.engine.darwin_evolution_engine import darwin_evolution_engine as de
        darwin = de.state.get("active_stance")
        ts = de.state.get("last_analysis_timestamp")
        age = (time.time() - float(ts)) if ts else None
    except Exception:
        pass
    try:
        from services.engine.market_regime_engine import regime_engine
        regimes = {str(k).upper(): v for k, v in (regime_engine.current_regimes or {}).items()}
    except Exception:
        pass
    out = {}
    for mk in ("CRYPTO", "NASDAQ", "BIST"):
        src = {"konsey": council, "rejim_motoru": regimes.get(mk)}
        if mk == "CRYPTO":
            src["darwin"] = darwin
        out[mk] = decide(src, age if mk == "CRYPTO" else None)
    return {"by_market": out}
