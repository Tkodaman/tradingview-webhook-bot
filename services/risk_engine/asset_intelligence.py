"""
Asset Intelligence & Autonomous Risk Profiling Engine (Otonom Varlık Zekası ve Risk Profili Motoru)
---------------------------------------------------------------------------------------------------
Kullanıcı Direktifleri:
1. "binance tr deki near +2 kara geçmeden başa baş alınmamalı"
   - Kripto varlıklarda (özellikle NEAR ve L1/yüksek beta kriptolarda), +%2.0 kâra ulaşmadan
     ASLA başa-baş stopuna çekilmez (Erken silkeleme / whipsaw koruması).
2. "dinamik bireysel varlık grup tür ve bireysel izlenimine göre tp,sl belirlenmeli otonom yüksek zekasıyla"
   - Varlık Grubu (CRYPTO, BIST, NASDAQ) ve Bireysel Arketip (L1 Majör, Meme/High-Beta, BIST Lokomotif vb.)
     ayrımı yapılarak her varlığa özel nefes payı, yapısal stop-loss, başa-baş eşiği ve kâr hedefi belirlenir.
"""

from typing import Dict, Any, Optional
from pydantic import BaseModel
from core.logger import logger


class AssetIntelligenceProfile(BaseModel):
    symbol: str
    market: str
    archetype: str
    min_be_profit_pct: float       # Başa-başa çekilmek için gereken ASGARİ net kâr (%)
    structural_sl_pct: float       # Varlığın nefes alma payı (Erken stop önleyici SL %)
    target_profit_pct: float       # 1. Kâr Al (TP) Hedefi (%)
    safe_be_buffer_pct: float      # Başa-baş kilitlendiğinde giriş fiyatı üzerine eklenecek komisyon zırhı (%)
    trailing_activation_pct: float # Trailing stopun devreye gireceği kâr eşiği (%)
    trailing_distance_pct: float   # Zirveden dinamik takip mesafesi (%)
    partial_tp_ratio: float = 0.50 # TP1'de realize edilecek pay (%50)
    be_trigger_price: float = 0.0  # Tetikleyici fiyat (TL veya $)
    stop_loss_price: float = 0.0   # Başlangıç geniş SL fiyatı
    target_profit_price: float = 0.0 # Hedef satış fiyatı
    safe_be_stop_price: float = 0.0  # Başa-baş zırh stop fiyatı


class AssetIntelligenceEngine:
    """
    Otonom Varlık Zekası: Varlık türü, piyasa rejimi ve anlık oynaklığa (ATR)
    göre dinamik koruma profilleri oluşturur.
    """

    # 1. Kripto Katman-1 / Majör Trend Varlıkları
    CRYPTO_L1_MAJORS = {
        "NEAR", "BTC", "ETH", "SOL", "AVAX", "BNB", "ADA", "DOT",
        "LINK", "POL", "MATIC", "TRX", "XRP", "ATOM"
    }

    # 2. Kripto Yüksek Beta / Meme / AI Varlıkları (Yüksek dalgalanma, geniş nefes payı şart)
    CRYPTO_HIGH_BETA = {
        "DOGE", "SHIB", "PEPE", "SUI", "APT", "FET", "RENDER", "INJ",
        "TIA", "SEI", "FLOKI", "BONK", "WIF", "AR", "CAKE", "TAO",
        "ZEC", "MEME", "WLD", "ENA", "RUNE", "FLOW", "GALA", "SAND"
    }

    # 3. BIST 30 Lokomotif Kurumsal Hisseler (Derin tahta, düşük gün içi gürültü)
    BIST_BLUECHIPS = {
        "THYAO", "ASELS", "TUPRS", "KCHOL", "BIMAS", "AKBNK", "ISCTR",
        "SAHOL", "EREGL", "SISE", "FROTO", "GARAN", "YKBNK", "ENKAI",
        "BIST30", "PGSUS", "TOASO", "TCELL", "HALKB", "VAKBN"
    }

    # 4. NASDAQ Mega-Cap Teknoloji
    NASDAQ_MEGA_TECH = {
        "AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "TSLA", "NFLX"
    }

    # 5. NASDAQ Yüksek Beta / Büyüme
    NASDAQ_HIGH_BETA = {
        "SMCI", "AMD", "COIN", "MSTR", "MARA", "PLTR", "ARM", "AI",
        "IONQ", "CRWD", "PANW", "MRVL", "DKNG", "HOOD"
    }

    @classmethod
    def get_asset_profile(
        cls,
        symbol: str,
        market: str = "CRYPTO",
        entry_price: float = 0.0,
        atr_value: float = 0.0,
        volume_spike: float = 1.0
    ) -> AssetIntelligenceProfile:
        """
        Varlığın sembolü, piyasası, ATR oynaklığı ve geçmiş hafızasına göre
        asimetrik, yüksek zekalı TP/SL ve Başa-Baş parametrelerini türetir.
        """
        sym_clean = symbol.upper().replace("BINANCE:", "").replace("CRYPTO:", "").replace("ALPACA:", "")
        base_sym = sym_clean.replace("USDT", "").replace("TRY", "").replace("USD", "").replace("_TRY", "").replace("_", "")

        is_crypto = market == "CRYPTO" or "USDT" in sym_clean or "TRY" in sym_clean or sym_clean.endswith("USD")
        
        # ATR Oynaklık Yüzdesi Hesabı
        atr_pct = 0.0
        if atr_value > 0 and entry_price > 0:
            atr_pct = (atr_value / entry_price) * 100.0

        # Stop-Hunt geçmişi denetimi
        stop_hunt_mult = 1.0
        try:
            from services.risk_engine.stop_hunt_evader import stop_hunt_evader
            sh_profile = stop_hunt_evader.analyze_asset(sym_clean)
            if sh_profile.get("is_hunted"):
                stop_hunt_mult = float(sh_profile.get("sl_multiplier", 1.25))
        except Exception:
            stop_hunt_mult = 1.0

        # =====================================================================
        # 1. ARKETİP VE BİREYSEL VARLIK PROFİLİ OLUŞTURMA
        # =====================================================================
        if is_crypto:
            if base_sym in cls.CRYPTO_L1_MAJORS or "NEAR" in base_sym:
                archetype = "CRYPTO_L1_MAJOR"
                # KULLANICI KESİN EMRİ: NEAR ve L1 Majörler +%2.0 kâra ulaşmadan başa-baş ALINMAZ!
                # Dinamik esnek geniş SL: -%5.0 nefes payı ile balina silkelemelerine karşı tam koruma
                min_be_profit_pct = 2.00
                structural_sl_pct = 5.00 * stop_hunt_mult
                target_profit_pct = 6.50
                safe_be_buffer_pct = 0.18  # %0.18 komisyon + ufak kazanç kalkanı
                trailing_activation_pct = 3.50
                trailing_distance_pct = 2.20
            elif base_sym in cls.CRYPTO_HIGH_BETA:
                archetype = "CRYPTO_HIGH_BETA"
                # Yüksek beta kriptolarda silkeleme iğneleri %2-%2.5 olabildiği için başa-baş min %2.5 olmalıdır!
                min_be_profit_pct = 2.50
                structural_sl_pct = 4.20 * stop_hunt_mult
                target_profit_pct = 9.00
                safe_be_buffer_pct = 0.20
                trailing_activation_pct = 4.50
                trailing_distance_pct = 2.80
            else:
                archetype = "CRYPTO_ALTCOIN_STANDARD"
                min_be_profit_pct = 2.00  # Kripto taban kuralı: Asla %2.0 altı başa-baş yok!
                structural_sl_pct = 3.50 * stop_hunt_mult
                target_profit_pct = 7.00
                safe_be_buffer_pct = 0.20
                trailing_activation_pct = 3.80
                trailing_distance_pct = 2.40

            # Kriptoda dinamik ATR koruması: Oynaklık yüksekse başa-baş ve SL nefes payını genişlet
            if atr_pct > 2.0:
                min_be_profit_pct = max(min_be_profit_pct, round(atr_pct * 0.75, 2))
                structural_sl_pct = max(structural_sl_pct, round(atr_pct * 1.6, 2))

            # Kesin sınır: Kriptoda başa-baş tetikleyici kâr ASLA %2.0'nin altına indirilemez!
            min_be_profit_pct = max(2.00, min_be_profit_pct)

        elif market == "BIST" or "TRY" in sym_clean:
            if base_sym in cls.BIST_BLUECHIPS:
                archetype = "BIST_BLUECHIP"
                min_be_profit_pct = 1.30
                structural_sl_pct = 1.90 * stop_hunt_mult
                target_profit_pct = 4.50
                safe_be_buffer_pct = 0.25  # BIST onbinde komisyonları + BSMV zırhı
                trailing_activation_pct = 2.50
                trailing_distance_pct = 1.50
            else:
                archetype = "BIST_GROWTH_MIDCAP"
                min_be_profit_pct = 1.80
                structural_sl_pct = 2.80 * stop_hunt_mult
                target_profit_pct = 6.00
                safe_be_buffer_pct = 0.25
                trailing_activation_pct = 3.00
                trailing_distance_pct = 2.00

            if atr_pct > 1.5:
                structural_sl_pct = max(structural_sl_pct, round(atr_pct * 1.4, 2))

        else:
            # NASDAQ / US Market
            if base_sym in cls.NASDAQ_MEGA_TECH:
                archetype = "NASDAQ_MEGA_TECH"
                min_be_profit_pct = 1.20
                structural_sl_pct = 1.80 * stop_hunt_mult
                target_profit_pct = 4.50
                safe_be_buffer_pct = 0.12
                trailing_activation_pct = 2.40
                trailing_distance_pct = 1.40
            elif base_sym in cls.NASDAQ_HIGH_BETA:
                archetype = "NASDAQ_HIGH_BETA"
                min_be_profit_pct = 2.00
                structural_sl_pct = 3.00 * stop_hunt_mult
                target_profit_pct = 7.00
                safe_be_buffer_pct = 0.15
                trailing_activation_pct = 3.50
                trailing_distance_pct = 2.20
            else:
                archetype = "NASDAQ_STANDARD"
                min_be_profit_pct = 1.50
                structural_sl_pct = 2.00 * stop_hunt_mult
                target_profit_pct = 5.00
                safe_be_buffer_pct = 0.12
                trailing_activation_pct = 2.60
                trailing_distance_pct = 1.60

            if atr_pct > 1.8:
                structural_sl_pct = max(structural_sl_pct, round(atr_pct * 1.5, 2))

        # Hacim patlamasında kâr hedefini dinamik genişlet
        if volume_spike and volume_spike >= 2.0:
            target_profit_pct = round(target_profit_pct * 1.25, 2)

        # Fiyat Seviyelerini Hesapla (Hassasiyet Koruması)
        # Hassasiyet fiyat büyüklüğüne göre: sabit 2/6 hane, BE eşiğini (+%2 kuralı) yuvarlamayla gevşetiyor
        # (1-10 aralığında +%1.6'ya, 1e-5 fiyatta +%0'a düşüyordu).
        import math as _m
        if entry_price >= 100.0:
            decimals = 2
        elif entry_price >= 1.0:
            decimals = 4
        elif entry_price > 0:
            decimals = min(14, int(-_m.floor(_m.log10(entry_price))) + 4)
        else:
            decimals = 6
        be_trigger_price = 0.0
        stop_loss_price = 0.0
        target_profit_price = 0.0
        safe_be_stop_price = 0.0

        if entry_price > 0:
            be_trigger_price = round(entry_price * (1.0 + (min_be_profit_pct / 100.0)), decimals)
            stop_loss_price = round(entry_price * (1.0 - (structural_sl_pct / 100.0)), decimals)
            target_profit_price = round(entry_price * (1.0 + (target_profit_pct / 100.0)), decimals)
            safe_be_stop_price = round(entry_price * (1.0 + (safe_be_buffer_pct / 100.0)), decimals)

        # Başa-baş kilidi, gidiş-dönüş maliyetini (komisyon+kayma) KARŞILAMALI; yoksa "başa-baş" stop net zarar yazar.
        try:
            from core.markets import get_profile as _gp
            safe_be_buffer_pct = max(safe_be_buffer_pct, _gp("CRYPTO" if is_crypto else ("BIST" if market == "BIST" else "NASDAQ")).round_trip_cost_pct)
            if entry_price > 0:
                safe_be_stop_price = round(entry_price * (1.0 + (safe_be_buffer_pct / 100.0)), decimals)
        except Exception:
            pass

        profile = AssetIntelligenceProfile(
            symbol=symbol,
            market=market,
            archetype=archetype,
            min_be_profit_pct=round(min_be_profit_pct, 2),
            structural_sl_pct=round(structural_sl_pct, 2),
            target_profit_pct=round(target_profit_pct, 2),
            safe_be_buffer_pct=round(safe_be_buffer_pct, 2),
            trailing_activation_pct=round(trailing_activation_pct, 2),
            trailing_distance_pct=round(trailing_distance_pct, 2),
            be_trigger_price=be_trigger_price,
            stop_loss_price=stop_loss_price,
            target_profit_price=target_profit_price,
            safe_be_stop_price=safe_be_stop_price
        )

        return profile


asset_intelligence_engine = AssetIntelligenceEngine()
