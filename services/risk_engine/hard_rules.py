from typing import Dict, Any, Tuple, List
from core.config import settings
from core.logger import logger
from schemas.webhook import WebhookSignal
from services.risk_engine.market_hours import market_hours_validator

class HardRuleEngine:
    """
    Dereceli Sayısal Sert Kural Denetleyicisi & Devre Kesici (Hard-Rule Circuit Breakers)
    Bu katmandaki kurallar gevşetilemez; ihlal halinde emir doğrudan bloke edilir veya yeniden boyutlandırılır.
    """

    @staticmethod
    def evaluate_hard_rules(
        signal: WebhookSignal,
        raw_risk_score: float,
        market_analysis: Dict[str, Any],
        macro_analysis: Dict[str, Any]
    ) -> Tuple[bool, List[str], List[str], float]:
        """
        Dönüş:
        - passed: bool (Emrin işleme alınıp alınamayacağı)
        - rejection_reasons: List[str] (Varsa ret gerekçeleri)
        - triggered_rules: List[str] (Tetiklenen sert kural bildirimleri)
        - adjusted_quantity: float (Risk skoruna göre hesaplanan nihai lot miktarı)
        """
        rejection_reasons = []
        triggered_rules = []
        base_qty = signal.quantity

        # ÇIKIŞ HİÇBİR RİSK KURALINA TAKILMAZ: pozisyonu kapatmak riski azaltır, artırmaz.
        # (Eskiden SELL/CLOSE da piyasa saati ve diğer kapılardan geçiyor, kapanış korumasında
        #  veya yüksek volatilitede çıkış engellenebiliyordu.)
        if str(signal.action).upper() in ("SELL", "CLOSE", "HOLD"):
            return True, [], ["RULE_EXIT_PASSTHROUGH"], base_qty

        # Kural 0: Piyasa Çalışma Saatleri & Seans Denetimi (Market Hours Gatekeeper)
        is_open, mkt_msg, mkt_info = market_hours_validator.is_market_open(signal.symbol)
        if not is_open:
            rejection_reasons.append(mkt_msg)
            triggered_rules.append(f"RULE_MARKET_CLOSED_{mkt_info.get('market', 'UNKNOWN')}")

        # Kural 1: Maksimum Sert Risk Skoru Sınırı (Hard Risk Ceiling)
        # NaN karşılaştırmalarda hep False döner (kapı açık kalırdı): NaN/Inf de ret sayılır.
        if (raw_risk_score != raw_risk_score) or raw_risk_score > settings.max_risk_score_allowed:
            msg = f"SERT STOP: Toplam risk skoru ({raw_risk_score:.1f}) izin verilen tavanı ({settings.max_risk_score_allowed:.1f}) aştı."
            # YENİDEN AKTİF: tavan moda göre ayarlanır (AGGRESSIVE=100 => fiilen kapalı). Eskiden bu satır
            # yorumdaydı ve max_risk_score_allowed ayarı hiçbir şeyi etkilemeyen ölü bir değerdi.
            rejection_reasons.append(msg)
            triggered_rules.append("RULE_MAX_RISK_EXCEEDED")

        # Kural 2: Flash Crash / Aşırı Volatilite Devre Kesicisi
        volatility = market_analysis.get("volatility", 0.0)
        if (volatility != volatility) or volatility >= settings.flash_crash_volatility_limit:
            msg = f"DEVRE KESİCİ: Volatilite (%{volatility:.2f}) kritik eşiğin (%{settings.flash_crash_volatility_limit:.2f}) üzerinde. Piyasa aşırı çalkantılı."
            # YENİDEN AKTİF: gerçek flash-crash / aşırı oynaklık devre kesicisi (yalnızca yeni girişleri durdurur).
            rejection_reasons.append(msg)
            triggered_rules.append("RULE_EXTREME_VOLATILITY_LOCK")

        # Kural 2.5: TARİHSEL DENEYİM (EXPERIENCE MEMORY) KURALI
        from services.engine.experience_memory_engine import experience_memory_engine
        memory_result = experience_memory_engine.evaluate_signal_against_memory(
            symbol=signal.symbol,
            action=signal.action,
            indicators=signal.indicators,
            market_regime=market_analysis.get("regime", "BİLİNMİYOR")
        )
        memory_unsafe_scale = 1.0
        if not memory_result["is_safe"]:
            # Engellemek yerine YARIYA indirerek giriş (kullanıcının "analiz felci olmasın" kararı korunur,
            # ama geçmişte zarar ettirmiş kalıp tam boyutla taşınmaz).
            memory_unsafe_scale = 0.5
            triggered_rules.append("RULE_EXPERIENCE_MEMORY_DOWNSCALE_X0.5")
        else:
            # Modify risk score based on memory confidence
            raw_risk_score -= (memory_result["confidence_modifier"] * 10) # Decrease risk if confident
            # KULLANICI ÖDÜL SİSTEMİ (%20 Lot Artışı)
            qty_mult = memory_result.get("qty_multiplier", 1.0)
            if qty_mult > 1.0:
                base_qty = base_qty * qty_mult
                triggered_rules.append(f"RULE_EXPERIENCE_REWARD_LOT_BOOST_X{qty_mult}")

        # Kural 3: Düşük Hacimli Sahte Kırılım (False Breakout) Filtresi — Eşik: Vol.Ratio < 1.2
        # Veri GERÇEKTEN sinyalde yoksa ceza verme (market_feed eksik hacmi 1.2 varsayıyor; sıkı modlarda
        # eşik 1.5-2.0 olduğundan "veri yok" yanlışlıkla "düşük hacim" sayılıyordu).
        volume_ratio = market_analysis.get("volume_ratio") if "volume_ratio" in (signal.indicators or {}) else None
        vol_threshold = getattr(settings, "volume_anomaly_ratio_threshold", 1.2)
        volume_scale = 1.0

        if settings.volume_anomalies_filter and volume_ratio is not None and volume_ratio < vol_threshold:
            # Hacimsiz kırılım: bloklamak yerine yarım boyut (eski "BLOK" kararı analiz felcine yol açıyordu).
            volume_scale = 0.5
            triggered_rules.append(f"RULE_LOW_VOLUME_DOWNSCALE_X0.5 (ratio={volume_ratio:.2f} < threshold={vol_threshold:.1f})")

        if not macro_analysis.get("data_available", True):
            # rejection_reasons.append("MAKRO VERİSİ YOK: Güncel makro/haber verisi doğrulanamadı.") # CURETKAR
            triggered_rules.append("RULE_MACRO_DATA_UNAVAILABLE")


        # Kural 4: Kritik Makro / Jeopolitik Şok Blokajı
        macro_alerts = macro_analysis.get("high_risk_alerts", [])
        if macro_alerts and macro_analysis.get("macro_risk_score", 0) > 85.0:
            msg = f"MAKRO ŞOK BLOKAJI: Aktif kritik jeopolitik/faiz riski tespit edildi: {macro_alerts[0]}"
            # YENİDEN AKTİF: yalnızca skor > 85 VE aktif kritik uyarı varken (kara kuğu koruması).
            rejection_reasons.append(msg)
            triggered_rules.append("RULE_MACRO_SHOCK_FREEZE")

        # Kural 5: Dinamik Pozisyon Boyutlandırma (Risk-Adjusted Position Sizing)
        base_qty = round(base_qty * memory_unsafe_scale * volume_scale, 4)
        adjusted_qty = base_qty
        if not rejection_reasons:
            if raw_risk_score >= settings.high_risk_threshold:
                # Yüksek riskte pozisyonu %60 küçült
                adjusted_qty = round(base_qty * 0.40, 4)
                triggered_rules.append(f"RULE_POSITION_DOWNSCALE_HIGH_RISK (Qty: {base_qty} -> {adjusted_qty})")
            elif raw_risk_score >= settings.moderate_risk_threshold:
                # Orta riskte pozisyonu %25 küçült
                adjusted_qty = round(base_qty * 0.75, 4)
                triggered_rules.append(f"RULE_POSITION_DOWNSCALE_MODERATE_RISK (Qty: {base_qty} -> {adjusted_qty})")
            else:
                # Düşük riskte tam boyut
                triggered_rules.append("RULE_FULL_POSITION_APPROVED")

        passed = len(rejection_reasons) == 0
        if not passed:
            logger.warning(f"[HARD RULES REJECTED] Symbol: {signal.symbol} | Reasons: {rejection_reasons}")
        else:
            logger.info(f"[HARD RULES PASSED] Symbol: {signal.symbol} | Adjusted Qty: {adjusted_qty} | Rules: {triggered_rules}")

        return passed, rejection_reasons, triggered_rules, adjusted_qty
