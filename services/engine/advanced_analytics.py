"""
Advanced Analytics Engine (Consolidated)
Bu modül, önceki dağınık makine öğrenimi ve kantitatif motorların (DevGohil ML, 
OmerFaruk Hybrid, ITB, Seasonal LLM) mantığını tek çatı altında birleştirir.
"""

from typing import Dict, Any, List, Optional
from datetime import datetime, timezone
from services.risk_engine.market_hours import market_hours_validator

class AdvancedAnalyticsEngine:
    def __init__(self):
        self.min_confidence_threshold = 70.0
        self.target_sharpe_threshold = 1.85

    def scan_active_universe(self) -> List[Dict[str, Any]]:
        """
        Canli akisin GERCEK alanlari. Eski surum sabit yazili ornek fiyat/RSI/'llm_score' ile sahte 'onayli giris'
        uretiyordu; gercek kazanma olasiligi modeli bu sistemde yok -> olasilik/onay UYDURULMAZ.
        """
        try:
            from services.market_feed.live_stream import live_trade_manager
            ticks = dict(getattr(live_trade_manager, "market_ticks", {}) or {})
        except Exception:
            ticks = {}
        results = []
        for key, t in ticks.items():
            if not isinstance(t, dict) or not t.get("price"):
                continue
            sym = str(t.get("symbol") or key).upper()
            is_open, _msg, _ = market_hours_validator.is_market_open(sym)
            if not is_open:
                continue
            results.append({
                "symbol": sym, "price": t.get("price"), "win_probability": None, "is_approved": None,
                "verdict": "NO_MODEL",
                "indicators": {"rsi": t.get("rsi"), "volatility": t.get("atr_pct"), "volume_ratio": t.get("volume_ratio")},
            })
        return results[:50]

    def get_seasonal_evaluation(self) -> Dict[str, Any]:
        """Rejim canli konsey durumundan gelir (yoksa None); sabit yazili anlati kaldirildi."""
        regime = None
        try:
            from services.engine.autonomous_council import autonomous_council
            regime = (getattr(autonomous_council, "current_state", {}) or {}).get("active_regime")
        except Exception:
            pass
        return {"timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                "regime": regime, "narrative": None}

    def evaluate_symbol(self, symbol: str, price: Optional[float] = None) -> Dict[str, Any]:
        """Gercek fiyat (verilmediyse canli akistan) ve seans durumu. Skor/onay UYDURULMAZ
        (eski surum her varlik icin sabit 'hybrid_score 85.5' ve 'ML ile onaylandi' donuyordu)."""
        is_open, mkt_msg, _ = market_hours_validator.is_market_open(symbol)
        if price is None:
            try:
                from services.market_feed.live_stream import live_trade_manager
                t = (getattr(live_trade_manager, "market_ticks", {}) or {}).get(symbol.upper())
                price = float(t.get("price")) if isinstance(t, dict) and t.get("price") else None
            except Exception:
                price = None
        return {"symbol": symbol.upper(), "price": price, "market_open": is_open, "hybrid_score": None,
                "verdict": "NO_MODEL" if is_open else "MARKET_CLOSED",
                "message": "Bagli bir ML/hibrit skor modeli yok; skor uretilmedi." if is_open else mkt_msg}

    def check_macro_correction_risk(self, market_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Global kâr/zarar korelasyonları ve piyasa volatilitesini analiz ederek
        olası bir 'Piyasa Düzeltmesi (Market Correction)' ön sezisi oluşturur.
        Eğer risk yüksekse (örn. kilit varlıklarda eşzamanlı sert satışlar),
        sistemi 'Standby' (bekleme) moduna alır.
        """
        risk_score = 0.0
        details = []

        # Basit korelasyon simülasyonu (Gerçek uygulamada çapraz korelasyon matrisi hesaplanır)
        selloff_count = sum(1 for d in market_data.values() if d.get('change_pct', 0) < -2.0)
        
        if selloff_count >= 3:
            risk_score += 40.0
            details.append(f"{selloff_count} majör varlıkta sert satış (Korelasyonlu Düşüş)")

        # BTC ve QQQ (Tech) ikisi de eksideyse risk çarpanı artar
        btc_change = market_data.get("BTCUSDT", {}).get("change_pct", 0)
        qqq_change = market_data.get("QQQ", {}).get("change_pct", 0)
        
        if btc_change < -1.5 and qqq_change < -1.0:
            risk_score += 35.0
            details.append("Kripto ve Teknoloji (Risk-On) eş zamanlı negatif uyum içinde.")

        is_standby_required = risk_score >= 70.0

        return {
            "risk_score": min(100.0, risk_score),
            "is_standby_required": is_standby_required,
            "details": details,
            "action": "HALT_TRADING_KEEP_CASH" if is_standby_required else "PROCEED",
            "message": "⚠️ MAKRO RİSK UYARISI: Kasayı serbest bakiyede bekleterek riskten kaçınılıyor." if is_standby_required else "Makro Görünüm Stabil."
        }

advanced_analytics_engine = AdvancedAnalyticsEngine()
