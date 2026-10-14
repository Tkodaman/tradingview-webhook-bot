"""
ZAMANSAL / DÖNGÜSEL ÇARPANLAR — ARTIK ÖLÇÜLMÜŞ VERİYLE (folklor kuralları kaldırıldı)
======================================================================================
Eski sürüm ölçüm yapmadan sabit kurallarla canlı skora puan ve lot çarpanı ekliyordu ("Kanlı Pazartesi" -1, "Salı/Çarşamba
trend günü" +2, "NASDAQ pre-market front-running" +2, "Cuma kapanış" -3 ...). Bu kuralların hiçbiri bu sistemde ölçülmemişti.

Yeni davranış: Piyasa Koklama Laboratuvarı (market_sniffer) gölge arena sonuçlarından bağlam bazlı (seans x rejim) MALİYET
DÜŞÜLMÜŞ beklentiyi öğrenir. Burada yalnız o ölçüm kullanılır:
  * yeterli örnek (n >= 8) yoksa tüm çarpanlar NÖTR (puan 0, lot 1.0) ve neden "ölçüm yok" yazar,
  * puan = büzülmüş beklentinin ölçeklenmiş hâli, [-3, +2] ile sınırlı,
  * lot çarpanı yalnız n >= 30 iken [0.6, 1.15] (market_sniffer.advice).
Dönüş sözleşmesi eskisiyle aynı (score_bonus, sl_tighten_pct, lot_multiplier, temporal_reason) -> auto_runner değişmeden çalışır.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

_MAP = {"CRYPTO": "CRYPTO", "BIST": "BIST", "NASDAQ": "NASDAQ", "US_STOCK": "NASDAQ", "STOCK": "NASDAQ"}


class TemporalCyclicalEngine:
    def get_temporal_modifiers(self, symbol: str, market_type: str = "CRYPTO", current_time: Optional[datetime] = None) -> Dict[str, Any]:
        mods: Dict[str, Any] = {"score_bonus": 0, "sl_tighten_pct": 1.0, "lot_multiplier": 1.0,
                                "temporal_reason": "Bu seans/rejim bağlamı için yeterli ölçüm yok (nötr)."}
        try:
            from services.engine.market_sniffer import market_sniffer
            adv = market_sniffer.advice(_MAP.get(str(market_type).upper(), "CRYPTO"))
        except Exception:
            return mods
        e = adv["edge"]
        if not e.get("level"):
            return mods
        bonus = max(-3.0, min(2.0, e["shrunk"] * 6.0))
        mods["score_bonus"] = int(round(bonus))
        mods["lot_multiplier"] = adv["size_mult"]
        mods["temporal_reason"] = "ÖLÇÜLMÜŞ bağlam: " + adv["notes"][0]
        return mods


temporal_cyclical_engine = TemporalCyclicalEngine()
