from pydantic import BaseModel, Field, field_validator, model_validator
from typing import Optional, Dict, Any, List
from datetime import datetime, timezone

from core.markets import normalize_symbol

class WebhookSignal(BaseModel):
    passphrase: Optional[str] = None
    security_token: Optional[str] = None
    timestamp_ms: int = Field(..., description="Milisaniye cinsinden TradingView çıkış zamanı")
    action: str = Field(..., description="BUY, SELL, CLOSE, HOLD")
    symbol: str = Field(..., min_length=2, description="İşlem paritesi")
    quantity: float = Field(default=1.0, gt=0, allow_inf_nan=False, description="Dinamik lot/kontrat")
    # Çıkışlarda (SELL/CLOSE) fiyat zorunlu değil: eksik/0 fiyat yüzünden 422 alan çıkış sinyali kaybolurdu.
    price: float = Field(default=0.0, ge=0, allow_inf_nan=False, description="Emir tetiklenme fiyatı (girişte zorunlu)")
    stop_loss: Optional[float] = Field(default=None, allow_inf_nan=False)
    take_profit: Optional[float] = Field(default=None, allow_inf_nan=False)
    account_equity: Optional[float] = Field(default=None)
    market_position: Optional[str] = Field(default=None)
    market_position_size: Optional[float] = Field(default=None)
    order_id: Optional[str] = Field(default=None)
    timeframe: Optional[str] = "15m"
    micro_tf: Optional[str] = Field(default=None)
    macro_tf: Optional[str] = Field(default=None)
    strategy_name: Optional[str] = "TradingView_Strategy"
    indicators: Optional[Dict[str, float]] = Field(default_factory=dict)
    macro_tags: Optional[List[str]] = Field(default_factory=list)

    @field_validator('timestamp_ms', mode='before')
    @classmethod
    def coerce_timestamp(cls, v):
        """ms int | saniye int | ISO-8601 string -> milisaniye (TradingView farklı biçimler yollayabilir)."""
        if isinstance(v, str):
            t = v.strip()
            if t.replace(".", "", 1).isdigit():
                v = float(t)
            else:
                try:
                    dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    return int(dt.timestamp() * 1000)
                except ValueError:
                    raise ValueError(f"timestamp_ms çözümlenemedi: {v!r}")
        if isinstance(v, (int, float)):
            if v != v or v in (float("inf"), float("-inf")):
                raise ValueError("timestamp_ms sonlu bir sayı olmalı.")
            v = int(v)
            if 0 < v < 100_000_000_000:   # saniye cinsinden gelmiş (10 hane) -> ms
                v *= 1000
        return v

    @field_validator('indicators', mode='before')
    @classmethod
    def coerce_indicators(cls, v):
        """Sayısal olmayan / null göstergeler 422 ile TÜM sinyali düşürmesin (TradingView yeniden denemez)."""
        if v is None:
            return {}
        if not isinstance(v, dict):
            return {}
        out: Dict[str, float] = {}
        for k, val in v.items():
            if val is None:
                continue
            if isinstance(val, bool):
                out[str(k)] = 1.0 if val else 0.0
                continue
            try:
                f = float(val)
            except (TypeError, ValueError):
                continue
            if f != f or f in (float("inf"), float("-inf")):   # NaN / Inf
                continue
            out[str(k)] = f
        return out

    @field_validator('macro_tags', mode='before')
    @classmethod
    def coerce_macro_tags(cls, v):
        # Açık null -> [] (order_router .append() çağırıyor; None olursa AttributeError çöküyordu)
        if v is None:
            return []
        if isinstance(v, str):
            return [v]
        return list(v)

    @field_validator('action')
    @classmethod
    def validate_action(cls, v: str) -> str:
        valid_actions = ["BUY", "SELL", "CLOSE", "HOLD"]
        aliases = {"LONG": "BUY", "FLAT": "CLOSE", "EXIT": "CLOSE"}
        upper_v = v.upper().strip() if v else ""
        upper_v = aliases.get(upper_v, upper_v)
        if upper_v not in valid_actions:
            raise ValueError(f"Geçersiz aksiyon (Action): {v}. Beklenen: {valid_actions}")
        return upper_v

    @field_validator('symbol')
    @classmethod
    def validate_symbol(cls, v: str) -> str:
        # Eski kural `isalnum()` idi: "BINANCE:BTCUSDT", "BTC/USDT", "THYAO.IS", "BTCUSDT.P" gibi
        # TradingView'in gerçek biçimlerinin hepsi 422 ile reddediliyordu ve BIST/".IS" kodu hiç çalışmıyordu.
        return normalize_symbol(v)

    @model_validator(mode='after')
    def validate_vital_data(self) -> 'WebhookSignal':
        if not self.timestamp_ms:
            raise ValueError("timestamp_ms eksik! Gecikme ölçümü yapılamaz.")
        if self.action in ("BUY",) and self.price <= 0:
            raise ValueError("Tetikleme fiyatı (price) giriş sinyallerinde 0'dan büyük olmalıdır.")
        return self

class RiskAnalysisResult(BaseModel):
    symbol: str
    action: str
    raw_risk_score: float # 0 - 100
    risk_level: str # LOW, MODERATE, HIGH, CRITICAL
    passed_hard_rules: bool
    rejection_reasons: List[str] = []
    adjusted_quantity: float
    confidence_score: float # -100 to +100
    technical_score: float
    macro_score: float
    sentiment_score: float
    hard_rule_triggers: List[str] = []
    timestamp: str
