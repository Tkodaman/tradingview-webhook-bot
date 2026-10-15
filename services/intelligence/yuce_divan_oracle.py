import time
from typing import Dict, Any

class YuceDivanOracle:
    """
    Yüce Divan: son kural kontrolü (3 kural: RSI>75 aşırı alım, hacim<0.8x katılım yok, RSI<30 + zayıf skor = düşen bıçak).
    DÜRÜSTLÜK: Bu bir LLM konseyi veya 7 ayrı ajan DEĞİLDİR; kural tabanlıdır. Mesajlar ölçülen değeri ve kuralı söyler,
    ölçülmeyen şeyi ('karanlık havuz', 'keskin nişancı füzesi') iddia etmez.
    """
    def __init__(self):
        self.decision_cache = {}
        self.CACHE_TTL = 300  # 5 dakika önbellek (Sistemi yormamak için)

    async def get_council_decision(self, symbol: str, current_score: float, rsi: float, volume_ratio: float) -> Dict[str, Any]:
        """
        Gelen parametrelere göre 7'li Divan'ın sentez kararını döndürür.
        """
        now = time.time()
        # Cache (Donukluğu / Performans yorgunluğunu önleme)
        if symbol in self.decision_cache:
            cache_entry = self.decision_cache[symbol]
            if now - cache_entry['timestamp'] < self.CACHE_TTL:
                return cache_entry['result']

        # KURAL TABANLI SON KONTROL
        approved = True
        veto_reason = ""
        veto_agent = ""
        
        # Skor ölçeği normalizasyonu (auto_runner skoru 0-15 iken 0-100 ölçeğine çekilir)
        score_100 = (current_score * 10.0) if current_score <= 20.0 else current_score

        # 1. Savcı İncelemesi (Aşırı Şişme veya Tuzak)
        if rsi > 75:
            approved = False
            veto_agent = "Aşırı alım kuralı"
            veto_reason = f"RSI {rsi:.1f} > 75: tepeden alım riski."
            
        # 2. Makro Stratejist & Gölge Avcısı İncelemesi (Hacimsiz Yükseliş)
        elif volume_ratio < 0.8:
            approved = False
            veto_agent = "Katılım kuralı"
            veto_reason = f"Hacim {volume_ratio:.2f}x < 0.80x: harekete katılım teyidi yok."
            
        # 3. Kriz Mühendisi İncelemesi (Bıçak Yakalama)
        elif rsi < 30 and score_100 < 45.0:
            approved = False
            veto_agent = "Düşen bıçak kuralı"
            veto_reason = f"RSI {rsi:.1f} < 30 ve skor {score_100:.1f} < 45: dönüş teyidi yok."

        if approved:
            admin_msg = f"{symbol}: son kural kontrolü geçti (RSI {rsi:.1f}, hacim {volume_ratio:.2f}x, skor {current_score:.1f}); emir gönderim aşamasına geçiliyor."
        else:
            admin_msg = f"{symbol}: giriş iptal — {veto_agent}: {veto_reason}"

        result = {
            "approved": approved,
            "admin_msg": admin_msg
        }
        
        self.decision_cache[symbol] = {
            "timestamp": now,
            "result": result
        }
        
        return result

yuce_divan = YuceDivanOracle()
