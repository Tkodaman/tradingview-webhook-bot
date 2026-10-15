from typing import Dict, Any, List, Optional
import time

class OpportunityRotationEngine:
    """
    Otonom Rotasyon Motoru (Fırsat Maliyeti Yöneticisi)
    Amacı: Kasa dolu olduğunda veya dışarıda devasa bir fırsat belirdiğinde,
    içerideki en zayıf/doymuş varlığı kapatıp yeni varlığa geçiş kararı almaktır.
    """
    
    def __init__(self):
        self.PORTFOLIO_LIMIT = 4 # Maksimum tutulacak varlık sayısı
        # ÇOK NADİR VE MUAZZAM FIRSAT KİLİTLERİ (ACIMASIZ ROTASYON İÇİN)
        self.MIN_SCORE_FOR_NEW_ASSET = 95.0 # Yeni varlığın güven skoru minimum 95 olmalı! (Kesin Fırsat)
        self.MIN_SCORE_GAP_FOR_ROTATION = 20 # Eski varlık ile arasında en az 20 puanlık UÇURUM olmalı.
        self.MIN_VOLUME_FOR_ROTATION = 3.5 # Yeni varlığa devasa hacim (En az 3.5x) girmeli!
        
    def evaluate_rotation(self, new_symbol: str, new_score: int, new_data: Dict[str, Any], active_positions: List[Any]) -> Dict[str, Any]:
        """
        Dışarıdaki yeni bir fırsat (new_symbol) için rotasyon (değiştirme) yapılıp yapılmayacağını hesaplar.
        """
        new_vol = new_data.get("volume_ratio", 0.0)
        
        # 1. Aşama: Yeni Varlık Rotasyona Değer mi? (Çelik Kapı Kontrolü)
        if new_score < self.MIN_SCORE_FOR_NEW_ASSET:
            return {"rotate": False, "reason": f"Dışarıdaki varlık ({new_symbol}) muazzam bir fırsat değil (Skor: {new_score}). Otonom Rotasyon için %{self.MIN_SCORE_FOR_NEW_ASSET} skor şarttır."}
            
        if new_vol < self.MIN_VOLUME_FOR_ROTATION:
            return {"rotate": False, "reason": f"Yeni varlık ({new_symbol}) hacmi yetersiz ({new_vol}x). Acımasız rotasyon için en az {self.MIN_VOLUME_FOR_ROTATION}x devasa hacim şarttır."}
            
        if len(active_positions) < self.PORTFOLIO_LIMIT:
            # Kasa dolmamış, rotasyona gerek yok, direkt alınabilir
            return {"rotate": False, "reason": "Kasa henüz dolmamış, doğrudan alım yapılabilir."}
            
        # 2. Aşama: SIFIR ZARAR TOLERANSI (ASLA ZARAR ETMİYORUZ)
        # Rotasyon için sadece kârda olan (veya başa-baş) pozisyonlar kâr kilidi ile hasat edilebilir!
        profitable_positions = [pos for pos in active_positions if getattr(pos, 'unrealized_pnl_pct', 0.0) >= 0.0]
        if not profitable_positions:
            return {"rotate": False, "reason": "SIFIR ZARAR KURALI: Mevcut pozisyonlar henüz kâra geçmedi. Zararla rotasyon yapılması yasaktır."}
            
        weakest_position = None
        weakest_score = 999
        
        for pos in profitable_positions:
            pnl_pct = getattr(pos, 'unrealized_pnl_pct', 0.0)
            # En çok kâr etmiş veya doygunluğa ulaşmış varlığı seç (Kâr cebe atılarak rotasyon yapılır)
            pos_score = 10
            if pnl_pct >= 4.0:
                pos_score = 2  # Kâr doygunluğu yüksek, güvenle hasat edilir
            elif pnl_pct >= 1.5:
                pos_score = 5  # Kârda, yer açılabilir
            else:
                pos_score = 8  # Henüz koşunun başında
                
            if pos_score < weakest_score:
                weakest_score = pos_score
                weakest_position = pos
                
        if not weakest_position:
            return {"rotate": False, "reason": "Rotasyona uygun kârlı pozisyon bulunamadı."}
            
        # 3. Aşama: Olasılık Matrisini Çarpıştır (Cross-Probability)
        if (new_score - weakest_score) >= self.MIN_SCORE_GAP_FOR_ROTATION:
            weak_sym = getattr(weakest_position, 'symbol', "Bilinmiyor")
            weak_pnl = getattr(weakest_position, 'unrealized_pnl_pct', 0.0)
            return {
                "rotate": True,
                "target_to_close": weak_sym,
                "target_to_open": new_symbol,
                "reason": f"[SIFIR ZARARLI OTONOM ROTASYON]: Dışarıda {new_symbol} (Skor: {new_score}, Hacim: {new_vol}x) adında MUAZZAM bir fırsat belirdi! İçerideki kârlı {weak_sym} (+%{weak_pnl:.2f}) kârı kilitlenerek sermaye bu yeni rokete aktarılıyor."
            }
            
        return {"rotate": False, "reason": f"Puan farkı ({new_score} vs {weakest_score}) rotasyon riskini göze alacak kadar yüksek değil."}

    STALL_MIN_T, STALL_MAX_P = 0.5, 0.25      # süresinin yarısı geçti ve hedefe ilerlemesi %25'in altında
    STALL_MIN_TIER = 3                        # taze aday en az 'taze erken kırılım' rütbesinde olmalı

    def evaluate_stall_rotation(self, new_symbol: str, new_row: Optional[Dict[str, Any]], active_positions: List[Any]) -> Dict[str, Any]:
        """FIRSAT MALİYETİ: durağan pozisyon sermayeyi bağlıyor. SIFIR ZARAR doktrini korunur: yalnız kârda/başabaş (>=0) durağan pozisyon kapatılır.
        Aday: router köprüsünden TAZE satır, rütbe>=3, podyum uygun, piyasa kapısı açık, katalizör çürümemiş."""
        r = new_row or {}
        if not r:
            return {"rotate": False, "reason": "aday için taze köprü satırı yok"}
        if int(r.get("tier") or 0) < self.STALL_MIN_TIER or not r.get("podium_eligible") or r.get("tape_block") or r.get("catalyst") is False:
            return {"rotate": False, "reason": f"{new_symbol} durağan pozisyonun yerini almaya yetecek kanıtta değil"}
        stalled = [p for p in active_positions
                   if getattr(p, "dx_t", None) is not None and p.dx_t >= self.STALL_MIN_T
                   and (getattr(p, "dx_p", 1.0) or 0.0) < self.STALL_MAX_P and getattr(p, "unrealized_pnl_pct", -1.0) >= 0.0]
        if not stalled:
            return {"rotate": False, "reason": "kârda/başabaş durağan pozisyon yok (zararla rotasyon yasak)"}
        worst = min(stalled, key=lambda p: (getattr(p, "dx_p", 0.0) or 0.0, -(getattr(p, "dx_t", 0.0) or 0.0)))
        return {"rotate": True, "target_to_close": worst.symbol, "target_to_open": new_symbol,
                "reason": f"{worst.symbol} durağan (süre %{round(worst.dx_t * 100)}, hedefe ilerleme %{round((worst.dx_p or 0) * 100)}, "
                          f"PnL %{getattr(worst, 'unrealized_pnl_pct', 0.0):+.2f}); yerine kanıtlı aday {new_symbol} (rütbe {r.get('tier')})."}


rotation_engine = OpportunityRotationEngine()
