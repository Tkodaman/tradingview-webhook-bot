"""BTC GÜNLÜK TREND DURUMU (salt okuma göstergesi — hiçbir giriş/çıkış kararına BAĞLI DEĞİL).

Kanıt (Ar-Ge 25 Eki, scratch/arge2510/wf_trend_report.txt; 2020-2026 yürüyen ileri test, maliyet %0,25):
  * Getiriyi ARTIRMIYOR: WF seçimli kural al-tutun yıllık 27-43 puan gerisinde (t -1,4 .. -2,1; baraj 3,41).
  * Düşüşü KISIYOR: BTC en büyük düşüş -77% -> -54%, en kötü gün -39% -> -11%; ALT sepeti (BTC sinyaliyle) -77% -> -41%.
  * Seçicilik ılımlı: çöküş günü maruziyeti / ortalama maruziyet 0,69-0,85. Kazanç çoğunlukla uzun ayı dönemlerinde dışarıda kalmaktan.
  * Ayı yıllarında (2022, 2025, 2026) al-tutu geçti; boğa yıllarında ciddi geride.
Bu yüzden yalnız DEFANS bağlamı olarak gösterilir. Kapı olarak bağlamak admin kararıdır.

Kurallar (WF'nin en sık seçtikleri): MA120 (kapanış > 120 günlük ortalama), MA60, TS30 (30 günlük getiri > 0), oynaklık30 (yıllık).
"""
import json
import math
import subprocess
import time
from typing import Any, Dict, List, Optional

from core.logger import logger

KLINES_URL = "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1d&limit=200"
REFRESH_S = 6 * 3600
EVIDENCE = "scratch/arge2510/wf_trend_report.txt"


def compute(closes: List[float]) -> Dict[str, Any]:
    """SAF: KAPANMIŞ günlük kapanışlardan (eskiden yeniye) durum. Yetersiz veri -> alan None."""
    out: Dict[str, Any] = {"n_days": len(closes)}
    last = closes[-1] if closes else None
    out["close"] = last

    def ma(L):
        return sum(closes[-L:]) / L if len(closes) >= L else None
    for L in (60, 120):
        m = ma(L)
        out[f"ma{L}"] = round(m, 2) if m else None
        out[f"above_ma{L}"] = (last > m) if m else None
    out["ret30_pct"] = round((last / closes[-31] - 1) * 100, 2) if len(closes) >= 31 else None
    out["ts30_up"] = (out["ret30_pct"] > 0) if out["ret30_pct"] is not None else None
    if len(closes) >= 31:
        rs = [closes[i] / closes[i - 1] - 1 for i in range(len(closes) - 30, len(closes))]
        mu = sum(rs) / len(rs)
        out["vol30_ann_pct"] = round(math.sqrt(sum((r - mu) ** 2 for r in rs) / (len(rs) - 1)) * math.sqrt(365) * 100, 1)
    else:
        out["vol30_ann_pct"] = None
    votes = [v for v in (out["above_ma120"], out["above_ma60"], out["ts30_up"]) if v is not None]
    out["up_votes"] = f"{sum(votes)}/{len(votes)}"
    out["state"] = None if not votes else ("YUKARI" if all(votes) else "ASAGI" if not any(votes) else "KARISIK")
    return out


class BtcDailyTrend:
    def __init__(self):
        self.cache: Optional[Dict[str, Any]] = None
        self.fetched_at = 0.0

    def _fetch(self) -> List[float]:
        raw = subprocess.run(["curl", "-s", "-m", "20", KLINES_URL], capture_output=True, check=True, timeout=30).stdout
        rows = json.loads(raw)
        now_ms = time.time() * 1000
        return [float(k[4]) for k in rows if float(k[6]) < now_ms]   # yalnız kapanmış günler (ileriye bakma yok)

    def state(self) -> Dict[str, Any]:
        if self.cache is None or time.time() - self.fetched_at > REFRESH_S:
            try:
                self.cache = compute(self._fetch())
                self.fetched_at = time.time()
            except Exception as e:
                logger.warning(f"[BTC GÜNLÜK TREND] veri alınamadı: {e}")
                if self.cache is None:
                    return {"state": None, "error": str(e)}
        return dict(self.cache, fetched_at=round(self.fetched_at), wired_to_decisions=False, evidence=EVIDENCE)


btc_daily_trend = BtcDailyTrend()
