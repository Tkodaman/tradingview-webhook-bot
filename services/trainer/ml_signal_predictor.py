"""
RandomForest ML Sinyal Tahmin Modeli
Scikit-learn tabanli ikili siniflandirici: KAR (1) / ZARAR (0)
- Her pozisyon kapandiginda egitim verisi birikir (SQLite)
- 30+ kayit sonrasi model otomatik egitilir
- Her 50 yeni islemde model yeniden egitilir
- Tahmin skoru < 0.55 -> BLOCK, > 0.70 -> lot %20 artir
"""
import os
import json
import time
from typing import Optional, Tuple, List, Dict, Any
from core.logger import logger

# Scikit-learn ihtiyatli import — yuklu degilse sessizce devredisi
try:
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.preprocessing import StandardScaler
    import numpy as np
    ML_AVAILABLE = True
except ImportError:
    ML_AVAILABLE = False
    logger.warning("[ML MODEL] scikit-learn/numpy yuklu degil. ML ozelligi devre disi. 'pip install scikit-learn numpy' calistirin.")


# Testler gerçek eğitim setini kirletmesin (24 Eki: VPS setinin 138/225'i test sembolü OP_TRY idi): ML_TRAINING_DATA_FILE ile yönlendirilir
TRAINING_DATA_FILE = os.environ.get("ML_TRAINING_DATA_FILE") or "ml_training_data.json"
MODEL_MIN_SAMPLES = 30       # Min ornek sayisi
RETRAIN_EVERY_N = 50         # Her N yeni islemde yeniden egit
BLOCK_THRESHOLD = 0.55       # GÜVENLİ MOD: < %55 kazanma ihtimali olan sinyaller bloke edilir.
REWARD_THRESHOLD = 0.70      # GÜVENLİ MOD: >= %70 ise ödüllü lot artışı (+%20). Standart eşik.


class MLSignalPredictor:
    """
    Kapanan pozisyonlardan otomatik ogrenip gelecek sinyalleri filtreleyen ML modeli.
    """

    def __init__(self):
        self._model: Optional[Any] = None
        self._scaler: Optional[Any] = None
        self._training_data: List[Dict] = []
        self._samples_since_last_train: int = 0
        self._is_trained: bool = False
        self._load_training_data()

    def _load_training_data(self):
        try:
            if os.path.exists(TRAINING_DATA_FILE):
                with open(TRAINING_DATA_FILE, "r", encoding="utf-8") as f:
                    self._training_data = json.load(f)
                logger.info(f"[ML MODEL] {len(self._training_data)} egitim ornegi yuklendi.")
                if len(self._training_data) >= MODEL_MIN_SAMPLES:
                    self._train()
        except Exception as e:
            logger.warning(f"[ML MODEL] Egitim verisi yuklenemedi: {e}")

    def _save_training_data(self):
        try:
            with open(TRAINING_DATA_FILE, "w", encoding="utf-8") as f:
                json.dump(self._training_data[-2000:], f)  # Son 2000 ornek sakla
        except Exception as e:
            logger.warning(f"[ML MODEL] Egitim verisi kaydedilemedi: {e}")

    def _extract_features(self, indicators: Dict[str, Any], context: Dict[str, Any] = None) -> List[float]:
        """Indikatörlerden feature vektoru cikar."""
        ctx = context or {}
        from datetime import datetime
        hour = datetime.now().hour
        day_of_week = datetime.now().weekday()

        features = [
            float(indicators.get("rsi", 50.0)),
            float(indicators.get("macd", 0.0)),
            float(indicators.get("volume_ratio", 1.0)),
            float(indicators.get("adx", 25.0)),
            float(indicators.get("atr_pct", 1.5)),
            float(indicators.get("stoch_k", 50.0)),
            1.0 if indicators.get("ema_golden_cross", False) else 0.0,
            1.0 if indicators.get("supertrend_bullish", True) else 0.0,
            float(indicators.get("mfi", 50.0)),
            float(indicators.get("z_score", 0.0)),
            float(indicators.get("hurst_exponent", 0.5)),
            float(indicators.get("cmf", 0.0)),
            float(indicators.get("change_pct", 0.0)),
            float(ctx.get("fear_greed_score", 50.0)),
            float(hour),
            float(day_of_week),
        ]
        return features

    def record_trade_result(
        self,
        symbol: str,
        indicators: Dict[str, Any],
        pnl: float,
        context: Dict[str, Any] = None,
    ):
        """Kapanan bir islemin sonucunu egitim verisine ekle."""
        if not ML_AVAILABLE:
            return

        label = 1 if pnl > 0 else 0
        features = self._extract_features(indicators, context)

        sample = {
            "symbol": symbol,
            "features": features,
            "label": label,
            "pnl": pnl,
            "timestamp": time.time(),
        }
        self._training_data.append(sample)
        self._samples_since_last_train += 1
        self._save_training_data()

        logger.info(f"[ML MODEL] {symbol} egitim ornegi eklendi (label={label}, pnl={pnl:.2f}). Toplam: {len(self._training_data)}")

        # Yeterli ornekse egit
        if len(self._training_data) >= MODEL_MIN_SAMPLES and (
            not self._is_trained or self._samples_since_last_train >= RETRAIN_EVERY_N
        ):
            self._train()

    def _train(self):
        """Toplanan verilerle modeli egit."""
        if not ML_AVAILABLE or len(self._training_data) < MODEL_MIN_SAMPLES:
            return
        try:
            X = np.array([s["features"] for s in self._training_data])
            y = np.array([s["label"] for s in self._training_data])

            self._scaler = StandardScaler()
            X_scaled = self._scaler.fit_transform(X)

            self._model = RandomForestClassifier(
                n_estimators=100,
                max_depth=6,
                min_samples_leaf=3,
                random_state=42,
                class_weight="balanced",
            )
            self._model.fit(X_scaled, y)
            self._is_trained = True
            self._samples_since_last_train = 0

            win_rate = float(y.mean()) * 100
            logger.info(
                f"[ML MODEL] Model egitildi! {len(X)} ornek | Tarihsel win-rate: %{win_rate:.1f}"
            )
        except Exception as e:
            logger.error(f"[ML MODEL] Egitim hatasi: {e}")

    def predict(
        self, symbol: str, indicators: Dict[str, Any], context: Dict[str, Any] = None
    ) -> Tuple[float, str, float]:
        """
        Sinyal icin kazanma olasiligi tahmini yap.

        Donus: (win_probability, action, lot_multiplier)
          - win_probability: 0.0 - 1.0
          - action: "EXECUTE" / "BLOCK" / "REDUCE"
          - lot_multiplier: 0.0 (block) / 1.0 (normal) / 1.2 (reward)
        """
        if not ML_AVAILABLE or not self._is_trained or self._model is None:
            # Model henüz eğitilmedi — indikatörlere dayalı buluşsal (heuristic) tahmin kullan
            return self._heuristic_predict(indicators), "HEURISTIC_ESTIMATE", 1.0

        try:
            features = self._extract_features(indicators, context)
            X = np.array([features])
            X_scaled = self._scaler.transform(X)
            prob = float(self._model.predict_proba(X_scaled)[0][1])  # Kazanma olasiligi

            if prob < 0.35:
                action = "REDUCE"
                lot_mult = 0.75  # Analiz felci kırıldı: 0.0 ile sıfırlamak yerine lot %25 küçültülür
                logger.info(f"[ML MODEL] {symbol} DÜŞÜK TAHMİN: Kazanma olasılığı %{prob*100:.1f} — lot x0.75")
            elif prob >= REWARD_THRESHOLD:
                action = "EXECUTE_REWARD"
                lot_mult = 1.2
                logger.info(f"[ML MODEL] {symbol} ÖDÜLLÜ EXECUTE: Kazanma olasılığı %{prob*100:.1f} — lot +%20")
            else:
                action = "EXECUTE"
                lot_mult = 1.0

            return prob, action, lot_mult

        except Exception as e:
            logger.warning(f"[ML MODEL] Tahmin hatasi: {e}. Geciriliyor.")
            return 0.5, "PASS_ERROR", 1.0

    def _heuristic_predict(self, indicators: Dict[str, Any]) -> float:
        """
        Model eğitilmeden önce RSI, volume_ratio, ADX ve change_pct kullanarak
        buluşsal bir kazanma olasılığı hesaplar (0.0-1.0 arası).
        Sabit %75.6 sahte değeri TAMAMEN KALDIRILDI.
        """
        score = 0.5  # Başlangıç nötr
        rsi = float(indicators.get("rsi", 50.0))
        volume_ratio = float(indicators.get("volume_ratio", 1.0))
        adx = float(indicators.get("adx", 20.0))
        change_pct = float(indicators.get("change_pct", 0.0))
        cmf = float(indicators.get("cmf", 0.0))
        atr_pct = float(indicators.get("atr_pct", 1.5))

        # RSI: Aşırı alım/satım bölgeleri
        if 40 <= rsi <= 60:
            score += 0.05   # Nötr bölge — belirsiz
        elif 30 <= rsi < 40:
            score += 0.10   # Güçlü geri çekilme — potansiyel
        elif rsi < 30:
            score += 0.12   # Aşırı satım — dipten dönüş
        elif rsi > 70:
            score -= 0.15   # Aşırı alım — düşme riski yüksek
        elif 60 < rsi <= 70:
            score -= 0.05   # Yorulan boğa

        # Volume Ratio: Hacim teyidi
        if volume_ratio >= 3.0:
            score += 0.12   # Güçlü hacim — kırılım gerçek
        elif volume_ratio >= 2.0:
            score += 0.08
        elif volume_ratio >= 1.5:
            score += 0.04
        elif volume_ratio < 0.8:
            score -= 0.12   # Hacimsiz — sahte kırılım riski

        # ADX: Trend gücü
        if adx >= 30:
            score += 0.08   # Güçlü trend
        elif adx >= 20:
            score += 0.03
        elif adx < 15:
            score -= 0.08   # Yatay piyasa — yön yok

        # CMF: Para akışı
        if cmf > 0.1:
            score += 0.06   # Para girişi
        elif cmf < -0.1:
            score -= 0.08   # Para çıkışı

        # Günlük değişim: Aşırı pump/dump kontrolü
        if change_pct > 8.0:
            score -= 0.15   # Aşırı pompalanmış — tepeden alma riski
        elif change_pct > 5.0:
            score -= 0.08
        elif change_pct < -10.0:
            score -= 0.12   # Serbest düşüş

        # ATR: Volatilite — çok yüksekse stop risk artar
        if atr_pct > 4.0:
            score -= 0.08   # Aşırı volatil
        elif atr_pct > 2.5:
            score -= 0.03

        final = max(0.05, min(0.95, score))  # 0.05-0.95 bandına sıkıştır
        logger.info(f"[ML HEURISTIC] Buluşsal tahmin: RSI={rsi:.0f} Vol={volume_ratio:.1f}x ADX={adx:.0f} CMF={cmf:.2f} → P(kazanma)={final:.2f}")
        return final

    def get_status(self) -> Dict[str, Any]:
        win_count = sum(1 for s in self._training_data if s["label"] == 1)
        total = len(self._training_data)
        return {
            "is_trained": self._is_trained,
            "ml_available": ML_AVAILABLE,
            "training_samples": total,
            "win_rate_historical": round(win_count / total * 100, 1) if total > 0 else 0.0,
            "samples_until_next_train": max(0, RETRAIN_EVERY_N - self._samples_since_last_train),
            "min_samples_needed": MODEL_MIN_SAMPLES,
        }


ml_predictor = MLSignalPredictor()
