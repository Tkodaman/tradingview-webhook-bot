"""
Piyasa kimliği, sembol normalizasyonu ve piyasa bazlı profiller (TEK DOĞRU KAYNAK).

Neden var?
  Önceki sürümde "bu sembol kripto mu?" sorusu en az 6 farklı yerde 6 farklı şekilde
  cevaplanıyordu (ör. içinde "BTC" geçen her şey kripto sayılıyordu -> GBTC gibi bir
  NASDAQ/NYSE hissesi kripto kabul edilip spread kontrolünden muaf kalıyordu).
  Artık tüm modüller classify_market() / normalize_symbol() kullanır.

Üç piyasa BİRBİRİNDEN AYRI değerlendirilir (maliyet, spread, R:R, kota, ATR varsayımı):
  CRYPTO  -> Binance (7/24, yüksek volatilite, yüksek maliyet)
  NASDAQ  -> Alpaca  (seans/tatil bağımlı, düşük maliyet, gap riski)
  BIST    -> Yalnızca simülasyon (gerçek emir yok)
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

# --- Sembol sözlükleri -------------------------------------------------------
BIST_SYMBOLS = {
    "THYAO", "ASELS", "BIMAS", "EREGL", "GARAN", "KCHOL", "TUPRS", "SISE",
    "AKBNK", "YKBNK", "ISCTR", "FROTO", "SAHOL", "PGSUS", "TOASO", "ENKAI",
    "PETKM", "KOZAL", "SASA", "HEKTS", "EKGYO", "TCELL", "TAVHL", "VESTL", "MGROS",
}

# Çıplak taban kripto kodları (TradingView bazen "BTC" yollar)
CRYPTO_BASES = {"BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "DOGE", "AVAX", "DOT", "LINK"}

# Kripto kotasyon varlıkları. NOT: "BTC"/"ETH" kotasyonu bilerek YOK (GBTC, ETHE gibi
# hisse/ETF sembolleri yanlışlıkla kripto sayılmasın diye).
CRYPTO_QUOTES = ("USDT", "USDC", "FDUSD", "BUSD", "TUSD", "TRY")

# Majör kripto (daha dar spread, daha yüksek pozisyon tavanı)
MAJOR_CRYPTO = {"BTCUSDT", "ETHUSDT", "SOLUSDT", "BTCTRY", "ETHTRY", "SOLTRY", "BTCUSD", "ETHUSD", "SOLUSD"}

_PREFIXES = ("BINANCEUS:", "BINANCE:", "CRYPTO:", "COINBASE:", "BYBIT:", "OKX:",
             "NASDAQ:", "NYSE:", "AMEX:", "ARCA:", "BATS:", "CBOE:", "OTC:")

_VALID_SYMBOL_RE = re.compile(r"^[A-Z0-9]{1,24}(\.IS)?$")


def normalize_symbol(raw: str) -> str:
    """
    TradingView / kullanıcı formatlarını tek biçime indirger.

      "BINANCE:BTCUSDT.P" -> "BTCUSDT"      "BTC/USDT" -> "BTCUSDT"
      "NASDAQ:AAPL"        -> "AAPL"          "BIST:THYAO" -> "THYAO.IS"
      "btc-usdt"           -> "BTCUSDT"       "BTC_TRY"    -> "BTCTRY"

    Geçersizse ValueError fırlatır (webhook şeması 422 döner).
    """
    if raw is None:
        raise ValueError("Sembol boş olamaz.")
    s = str(raw).strip().upper()
    if not s:
        raise ValueError("Sembol boş olamaz.")

    is_bist = False
    if s.startswith("BIST:") or s.startswith("BIST_DLY:"):
        is_bist = True
        s = s.split(":", 1)[1]
    else:
        for p in _PREFIXES:
            if s.startswith(p):
                s = s[len(p):]
                break
        else:
            # bilinmeyen "BORSA:SEMBOL" biçimi -> borsa kısmını at
            if ":" in s:
                s = s.split(":", 1)[1]

    if s.endswith(".IS"):
        is_bist = True
        s = s[:-3]
    # TradingView sürekli vadeli kripto eki
    if s.endswith(".P"):
        s = s[:-2]

    # Sınıf hisseleri: BRK.B / BRK-B / BF.B  -> "BRK.B" (eskiden '-' silinip "BRKB" yanlış sembole dönüyordu).
    m_cls = re.fullmatch(r"([A-Z]{1,5})[.\-]([A-Z])", s)
    if m_cls and not is_bist:
        return f"{m_cls.group(1)}.{m_cls.group(2)}"

    s = s.replace("/", "").replace("-", "").replace("_", "")
    s = s.replace(" ", "")

    if is_bist:
        s = f"{s}.IS"

    if not _VALID_SYMBOL_RE.match(s) or len(s) < 2:
        raise ValueError(f"Geçersiz sembol: {raw!r}. Normalleştirilmiş değer: {s!r}")
    return s


def _strip_bist(s: str) -> str:
    return s[:-3] if s.endswith(".IS") else s


def classify_market(symbol: str) -> str:
    """'CRYPTO' | 'NASDAQ' | 'BIST'. Bilinmeyenler NASDAQ (ABD hissesi) kabul edilir."""
    if not symbol:
        return "NASDAQ"
    s = str(symbol).strip().upper()
    if s in ("BIST", "NASDAQ", "CRYPTO"):
        return s
    try:
        s = normalize_symbol(s)
    except ValueError:
        s = s.replace(":", "").replace("/", "").replace("-", "").replace("_", "")

    if s.endswith(".IS") or _strip_bist(s) in BIST_SYMBOLS:
        return "BIST"
    if s in CRYPTO_BASES:
        return "CRYPTO"
    for q in CRYPTO_QUOTES:
        if s.endswith(q) and len(s) > len(q):
            return "CRYPTO"
    if s.endswith("USD") and len(s) > 3 and s != "USD":
        # BTCUSD, ETHUSD (Alpaca kripto formatı). Hiçbir ABD hissesi "USD" ile bitmez.
        return "CRYPTO"
    return "NASDAQ"


def is_crypto(symbol: str) -> bool:
    return classify_market(symbol) == "CRYPTO"


def is_bist(symbol: str) -> bool:
    return classify_market(symbol) == "BIST"


def is_major_crypto(symbol: str) -> bool:
    try:
        s = normalize_symbol(symbol)
    except ValueError:
        return False
    return s in MAJOR_CRYPTO or s in {"BTC", "ETH", "SOL"}


# --- Piyasa profilleri -------------------------------------------------------
@dataclass(frozen=True)
class MarketProfile:
    name: str
    round_trip_cost_pct: float   # komisyon + tahmini kayma (gidiş-dönüş, % olarak)
    max_spread_pct: float        # girişte izin verilen en yüksek bid-ask makası (%)
    min_rr: float                # NET (maliyet sonrası) minimum ödül/risk
    default_atr_pct: float       # ATR bilinmiyorsa varsayım (%)
    quota: int                   # eşzamanlı gerçek pozisyon kotası


def get_profile(symbol_or_market: str) -> MarketProfile:
    """Piyasa profilini ayarlardan (lazy import) üretir; her piyasa ayrı değerlendirilir."""
    from core.config import settings

    m = symbol_or_market.upper()
    if m not in ("CRYPTO", "NASDAQ", "BIST"):
        m = classify_market(symbol_or_market)

    if m == "CRYPTO":
        return MarketProfile(
            "CRYPTO",
            round_trip_cost_pct=float(settings.crypto_round_trip_cost_pct),
            max_spread_pct=float(settings.crypto_max_spread_pct),
            min_rr=float(settings.crypto_min_rr),
            default_atr_pct=2.5,
            quota=int(settings.quota_crypto),
        )
    if m == "BIST":
        return MarketProfile(
            "BIST", round_trip_cost_pct=0.30, max_spread_pct=0.30, min_rr=1.2,
            default_atr_pct=1.8, quota=int(settings.quota_bist),
        )
    return MarketProfile(
        "NASDAQ",
        round_trip_cost_pct=float(settings.stock_round_trip_cost_pct),
        max_spread_pct=float(settings.stock_max_spread_pct),
        min_rr=float(settings.stock_min_rr),
        default_atr_pct=1.6,
        quota=int(settings.quota_nasdaq),
    )


def spread_limit_for(symbol: str) -> float:
    """Sembole özel makas limiti: majör kripto daha sıkı, altcoin daha geniş."""
    prof = get_profile(symbol)
    if prof.name == "CRYPTO" and is_major_crypto(symbol):
        return min(prof.max_spread_pct, 0.10)
    return prof.max_spread_pct


def net_rr(tp_pct: float, sl_pct: float, cost_pct: float) -> float:
    """Maliyet sonrası ödül/risk: (TP - maliyet) / (SL + maliyet)."""
    denom = sl_pct + cost_pct
    if denom <= 0:
        return 0.0
    return (tp_pct - cost_pct) / denom


def enforce_min_rr(tp_pct: float, sl_pct: float, cost_pct: float, min_rr: float,
                   max_tp_pct: Optional[float] = None) -> float:
    """
    Net R:R >= min_rr olacak en küçük TP'yi döndürür (TP sadece büyütülür, SL'e dokunulmaz).
    max_tp_pct verilirse ve gerekli TP onu aşıyorsa yine gerekli TP döner; çağıran taraf
    (ör. "gerçekçi olmayan hedef") reddetmeye karar verir.
    """
    required_tp = min_rr * (sl_pct + cost_pct) + cost_pct
    return max(tp_pct, round(required_tp, 4))
