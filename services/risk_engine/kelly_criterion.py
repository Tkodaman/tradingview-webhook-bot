import math
from typing import Dict, Any, List
from core.logger import logger

class KellyEngine:
    """
    Tier-1 Yükseltmesi: Dinamik "Kelly Kriteri" ve Bileşik Kâr (Re-Balans) Motoru.
    Geçmiş işlem performansına ve anlık win rate'e (Kazanma Oranı) bakarak,
    sermaye koruması ve agresif büyüme arasındaki mükemmel dengeyi hesaplar.
    """
    def __init__(self):
        # Geçmişi olmayan sistem için TUTUCU başlangıç (eski: %55 / 2.0R). Sistemin gerçek net R:R hedefi
        # ~1.2-1.5 olduğundan 2.0R varsayımı Kelly payını şişiriyordu (ilk 5 işlemde %16 kasa).
        self.default_win_rate = 0.50
        self.default_reward_risk = 1.3
        self.fraction = 0.5  # Half-Kelly (Daha güvenli, volatility'i azaltır)
        self.max_allocation_pct = 0.20  # Bir işleme kasanın max %20'si
        self.min_allocation_pct = 0.05  # En az %5

    def calculate_allocation_pct(self, recent_trades: List[Dict[str, Any]] = None, ai_score: float = 0.0) -> float:
        """
        Geçmiş işlemlere göre kazanma oranını hesaplar ve Kelly Formülü ile
        kasadan yatırılacak ideal yüzdeyi döner.
        
        Args:
            recent_trades: Son kapanan işlemler (Win/Loss durumu için)
            ai_score: İşleme girerken yapay zekanın güven skoru (0-100 veya 0-10)
        """
        win_rate = self.default_win_rate
        reward_risk = self.default_reward_risk

        def _pnl(t: Dict[str, Any]) -> float:
            # İşlem günlüğü anahtarı "net_pnl"dir. Eski kod 'pnl' okuyordu -> her değer 0 çıkıyor,
            # 5+ işlemden sonra kazanma oranı %0 sanılıp sistem sonsuza kadar "soğuk seri" (min %5) modunda kalıyordu.
            try:
                return float(t.get("net_pnl", t.get("pnl", 0.0)) or 0.0)
            except (TypeError, ValueError):
                return 0.0

        # Gölge işlemler hariç; sıfır PnL'li işlem ne kazanç ne zarar sayılır.
        real = [t for t in (recent_trades or []) if not t.get("is_shadow")]
        pnls = [_pnl(t) for t in real]
        decided = [p for p in pnls if p != 0.0]

        # Son işlemlere göre dinamik hesaplama (Geçmiş veri varsa)
        if len(decided) >= 5:
            win_list = [p for p in decided if p > 0]
            loss_list = [abs(p) for p in decided if p < 0]
            wins, losses = len(win_list), len(loss_list)

            win_rate = wins / len(decided)

            avg_win = (sum(win_list) / wins) if wins else 0.0
            avg_loss = (sum(loss_list) / losses) if losses else 0.0

            if avg_loss > 0 and avg_win > 0:
                reward_risk = avg_win / avg_loss
            elif avg_loss == 0 and avg_win > 0:
                reward_risk = self.default_reward_risk

        # Hot Streak / Cold Streak Kontrolü
        if win_rate < 0.35:
            logger.warning("📉 [KELLY ENGINE] Soğuk seri (Cold Streak) algılandı. Risk minimize ediliyor.")
            return self.min_allocation_pct
            
        if win_rate > 0.75:
            logger.info("🔥 [KELLY ENGINE] Sıcak seri (Hot Streak) algılandı. Bileşik büyüme agresifleştiriliyor!")
            
        # AI Skoru yüksekse kazanma ihtimalini teorik olarak artır
        # (Örn: AI skoru 10 üzerinden 9 ise win_rate'e ufak bir bonus ekle)
        ai_bonus = 0.0
        if ai_score >= 8.0:
            ai_bonus = 0.05
        elif ai_score <= 4.0:
            ai_bonus = -0.05
            
        adjusted_win_rate = min(0.90, max(0.20, win_rate + ai_bonus))
        
        # Kelly Formula: f* = (p * (b + 1) - 1) / b
        # p: kazanma olasılığı, b: risk-ödül oranı (net odds)
        if reward_risk <= 0:
            return self.min_allocation_pct
            
        f_star = (adjusted_win_rate * (reward_risk + 1) - 1) / reward_risk
        
        # Negatif Kelly çıkarsa (İstatistiksel olarak zarardaysak) minimuma dön
        if f_star <= 0:
            return self.min_allocation_pct
            
        # Half-Kelly ile riski böl (Daha yumuşak bir PnL eğrisi için)
        allocation = f_star * self.fraction
        
        # Sınırları uygula
        final_allocation = min(max(allocation, self.min_allocation_pct), self.max_allocation_pct)
        return round(final_allocation, 3)

kelly_engine = KellyEngine()
