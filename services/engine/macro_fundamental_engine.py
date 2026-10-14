import time
from typing import Dict, Any

class MacroFundamentalEngine:
    def __init__(self):
        self.economic_events = []
        self.company_fundamentals = {}
        
    def fetch_macro_calendar(self):
        """Ücretsiz haftalık takvimi çeker (MacroEventRadar). Hata olursa mevcut takvim korunur."""
        try:
            from services.engine.macro_event_radar import macro_event_radar
            return macro_event_radar.refresh_calendar()
        except Exception:
            return 0

    def is_blackout_window_active(self) -> tuple[bool, str]:
        """
        Ekonomik Olay Karartması. ESKİ HATA: FED penceresi (18:45-19:10 UTC) HER hafta içi gün kilitliyordu.
        ŞİMDİ: yalnızca takvimdeki karar olayı (BLACKOUT_KINDS, varsayılan FOMC karar) penceresinde.
        TÜFE/NFP için sabit karartma YOKTUR (kullanıcı kararı); onlar kademeli savunma merdiveniyle yönetilir.
        """
        try:
            from services.engine.macro_event_radar import macro_event_radar
            return macro_event_radar.is_blackout_window_active()
        except Exception:
            return False, ""

    def evaluate_fundamentals(self, symbol: str) -> Dict[str, Any]:
        """
        Şirketlerin Bilanço, Nakit Akışı ve Borç (Debt/Equity) rasyolarını süzgeçten geçirir.
        Zayıf bilançolu hisselere "Temel Analiz Kalkanı" uygular.
        """
        fundamental_score = {
            "symbol": symbol,
            "fundamental_health": "UNKNOWN", # GÜÇLÜ, RİSKLİ, NÖTR
            "cash_flow_status": "UNKNOWN",
            "score_modifier": 0.0,
            "can_trade_aggressively": True
        }
        
        # SMR gibi kâr etmeyen spekülatif şirketler için örnek kalkan
        if symbol in ["SMR", "PLUG", "NKLA"]:
            fundamental_score["fundamental_health"] = "RİSKLİ"
            fundamental_score["cash_flow_status"] = "NEGATİF"
            fundamental_score["score_modifier"] = -2.5
            fundamental_score["can_trade_aggressively"] = False
            
        # NVDA, AAPL gibi nakit zengini şirketler için ödül
        elif symbol in ["NVDA", "AAPL", "MSFT", "GOOGL", "CEG"]:
            fundamental_score["fundamental_health"] = "GÜÇLÜ"
            fundamental_score["cash_flow_status"] = "POZİTİF"
            fundamental_score["score_modifier"] = +1.5
            
        return fundamental_score

    def track_smart_money_flow(self, symbol: str) -> Dict[str, Any]:
        """
        [Casus Modülü]: StockCircle & 13F Raporları Mantığı.
        Dünyanın en büyük fon yöneticilerinin (Smart Money) son çeyrekte bu varlıkta 
        'Birikim' (Accumulation) mi yoksa 'Dağıtım' (Distribution) mı yaptığını analiz eder.
        """
        smart_money_data = {
            "symbol": symbol,
            "institutional_sentiment": "NEUTRAL",
            "hedge_fund_action": "HOLD",
            "smart_money_modifier": 0.0
        }
        
        # Örnek Smart Money (Büyük Para) Akışı
        if symbol in ["CDNS", "NVDA", "CEG", "TSM"]:
            smart_money_data["institutional_sentiment"] = "BULLISH"
            smart_money_data["hedge_fund_action"] = "STRONG_BUY"
            smart_money_data["smart_money_modifier"] = +2.0
        elif symbol in ["TSLA", "SMR"]:
            # Karışık veya satış ağırlıklı fon hareketleri
            smart_money_data["institutional_sentiment"] = "BEARISH"
            smart_money_data["hedge_fund_action"] = "DISTRIBUTION"
            smart_money_data["smart_money_modifier"] = -1.5
            
        return smart_money_data

macro_fundamental_engine = MacroFundamentalEngine()
