"""
ADİL SIRALAMA YARDIMCILARI — Dinamik Hedef Liste (muazzam fırsat) yarışı için SAF fonksiyonlar
=============================================================================================
Amaç (kullanıcı ilkesi): "Yükselmemiş, yükselmeye EN YAKIN aday öne geçsin; yüksekten / iğne öncesi
alınmasın." Bu modül market_router'daki skorlamanın mantık sapmalarını düzeltir ve ağ/IO gerektirmez
(tek başına test edilebilir).

Düzeltilen sapmalar:
  F1  Veri-bloklu (DATA_BLOCKED) varlık semantik olarak tier 4 çıkıp skoru 0 iken podyumun 1.si olabiliyordu.
  F2  Skor 5-95 aralığına kırpıldığı için üst uçta eşitlik oluyor, gerçek lider histerezis/sıra şansına kalıyordu
      -> kırpılmamış `rank_key` ile sıralama.
  F3  Eksik RSI verisi 50.0 varsayılıyor ve İDEAL bölge (tam puan) alıyordu -> eksik veri nötr (0.40) puan alır.
  F4  Yay-gerilmiş (spring) dip adayı RSI 40-46'da yalnızca 0.40 alıyordu; oysa "henüz yükselmemiş" en saf
      adaydır -> alt bantta 0.80 tabanı.
  F5  Podyuma (ilk 4) tier<2 (geç kalınmış / izlemede) varlıklar, ilk 4 dolmadığında giriyordu ve
      Darwin podyum izleyicisi onları 'seçim' sayıyordu -> yalnızca podyum-uygun adaylar.
  F6  Darwin bonusu FOMO tavanlarından SONRA ekleniyordu (tavan delinirdi) ve sınırsızdı -> sınırlı + tavan öncesi.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List

TIER_BLOCKED = -1          # veri bloklu: her zaman en sonda
PODIUM_MIN_TIER = 2        # ilk 4'e girebilmek için asgari rütbe (BİRİKİM / GÖRECELİ GÜÇ / FÜZE / VCP)
DARWIN_BOOST_MIN, DARWIN_BOOST_MAX = -8.0, 5.0
LATE_PHASES = {"LATE_MOMENTUM", "TRAP_DISTRIBUTION", "PANIC_DUMP"}


def rsi_raw_value(rsi: float, has_rsi: bool = True) -> float:
    """RSI diliminin ham (0-1) değeri. Eksik RSI nötr (0.40) puan alır, ideal bölge gibi ödüllendirilmez."""
    if not has_rsi:
        return 0.40
    if rsi < 35:
        return 0.05
    if rsi < 46:
        return 0.40
    if rsi <= 58:
        return 1.00
    if rsi <= 64:
        return 0.70
    if rsi <= 70:
        return 0.25
    return 0.00


def spring_floor(rsi_raw: float, rsi: float, is_spring_setup: bool, has_rsi: bool = True) -> float:
    """Yay-gerilmiş (sıkışmış, CMF/XR ≥ nötr, yeşil mum) dip adayı için 40-46 RSI alt bandında taban."""
    if has_rsi and is_spring_setup and 40.0 <= rsi < 46.0:
        return max(rsi_raw, 0.80)
    return rsi_raw


def gate_tier(tier: int, decision_gate: str) -> int:
    """Veri kapısı kapalıysa rütbe ne olursa olsun en sona."""
    return TIER_BLOCKED if decision_gate == "DATA_BLOCKED" else int(tier)


def clamp_darwin_boost(boost: float) -> float:
    return max(DARWIN_BOOST_MIN, min(DARWIN_BOOST_MAX, float(boost or 0.0)))


def apply_fomo_caps(score: float, chg_pct: float) -> float:
    """Aşırı primli varlıkların tavanı (Darwin bonusu EKLENDİKTEN SONRA uygulanır -> delinmez)."""
    if chg_pct > 15.0:
        return min(score, 35.0)
    if chg_pct > 8.0:
        return min(score, 50.0)
    return score


def podium_eligible(item: Dict[str, Any]) -> bool:
    return (
        int(item.get("tier", 0) or 0) >= PODIUM_MIN_TIER
        and item.get("decision_gate", "ALLOW_ENTRY") == "ALLOW_ENTRY"
        and item.get("momentum_phase") not in LATE_PHASES
    )


def podium(items: Iterable[Dict[str, Any]], n: int = 4) -> List[Dict[str, Any]]:
    """Sıralı listeden yalnızca podyum-uygun ilk n kayıt (sıra korunur)."""
    out = []
    for it in items:
        if podium_eligible(it):
            out.append(it)
            if len(out) >= n:
                break
    return out


def sort_key(item: Dict[str, Any], prev_rank: int = 999, hysteresis: float = 2.5):
    """(tier, kırpılmamış skor + histerezis). Rütbe kapıdır; rütbe İÇİNDE gerçek skor farkı belirler."""
    tier = int(item.get("tier", 1))
    score = item.get("rank_key")
    if score is None:
        score = item.get("confidence_score", 0.0)
    score = float(score or 0.0)
    pk_dd = float(item.get("peak_drawdown_pct", 0.0) or 0.0)
    if tier == 2 and prev_rank <= 4 and pk_dd <= 2.0:
        score += hysteresis
    runway = float(item.get("runway_pct") or 0.0)
    return (tier, score, runway)      # eşitlikte önünde daha çok temiz yol olan öne


# ── Toksik (meme / stablecoin) filtre: alt-string eşleşmesi meşru varlıkları eliyordu ─────────────────────
# Örn. 'BBBUSDT' içinde 'BUSD', 'REACTUSDT' içinde 'ACT', NASDAQ 'CAT' içinde 'CAT' -> haksız engel.
import re as _re

TOXIC_KEYWORDS = [
    "PAXG", "USDTUSD", "USDC", "TUSD", "BUSD", "DAI", "FDUSD", "XAUT", "EURUSD", "GBPUSD",
    "DOGE", "SHIB", "PEPE", "WIF", "BONK", "FLOKI", "MEME", "BOME", "PEOPLE", "TURBO",
    "NEIRO", "BABYDOGE", "POPCAT", "BRETT", "MEW", "TRUMP", "MUBARAK", "1000SATS", "1000RATS",
    "MYRO", "ACT", "PNUT", "GOAT", "PONKE", "GIGA", "SPX", "CAT", "DOGS",
    "RLUSD", "PYUSD", "USDE", "USD0", "USDD", "GUSD", "LUSD", "USDX", "FRAX", "EURA", "EURR", "UUSDT", "XUSD",
]
_QUOTES = ("USDT", "USDC", "FDUSD", "BUSD", "TUSD", "USD")
_MULT = _re.compile(r"^(1000000|100000|10000|1000|1M)")


def _crypto_like(sym: str, market: str = "") -> bool:
    if market:
        return market.upper() == "CRYPTO"
    return sym.endswith(_QUOTES)


def is_toxic_crypto_symbol(symbol: str, market: str = "") -> bool:
    """Kısa (≤4) anahtarlar yalnızca TABAN varlık adıyla birebir; uzun anahtarlar taban adda alt-string.
    NASDAQ/BIST sembolleri bu filtreye girmez."""
    sym = str(symbol or "").upper().replace("BINANCE:", "").replace("CRYPTO:", "")
    if not sym or not _crypto_like(sym, market):
        return False
    if sym in TOXIC_KEYWORDS:
        return True
    base = sym
    for q in _QUOTES:
        if base.endswith(q) and len(base) > len(q):
            base = base[: -len(q)]
            break
    base = _MULT.sub("", base) or base
    # Sabit/sentetik USD tabanlı varlıklar (RWUSD, AUSD, USD1...): fiyatı sabit, "yükselme adayı" olamaz
    if (len(base) > 3 and base.endswith("USD")) or (base.startswith("USD") and base[3:4].isdigit()):
        return True
    for k in TOXIC_KEYWORDS:
        if len(k) <= 4:
            if base == k:
                return True
        elif k in base or k in sym:
            return True
    return False


def sanitize_xray(v):
    """Taker X-Ray oranı: None/NaN/≤0 (ör. -1.0 'yükleniyor/ban' sentinel'i) -> None (eksik veri).
    Eskiden -1.0 doğrudan 'satıcı baskısı' sanılıp ölümcül-tuzak (tier 0) tetikleyebiliyordu."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f <= 0.0:
        return None
    return f
