import asyncio
import time
from typing import List, Dict, Any
from core.logger import logger

def generate_deterministic_sitrep(symbol: str, price: float, tp1: float, tp2: float, sl: float, action: str = "BUY") -> str:
    tp1_pct = abs((tp1 - price) / price * 100) if price > 0 else 0
    tp2_pct = abs((tp2 - price) / price * 100) if price > 0 else 0
    sl_pct = abs((price - sl) / price * 100) if price > 0 else 0
    rr_ratio = (tp1_pct / sl_pct) if sl_pct > 0 else 2.0
    
    return f"""🎯 HAREKAT PLANI: {symbol} ({action} @ {price:.4f})
⏱ ZAMAN ÖNGÖRÜSÜ: TP1 (+%{tp1_pct:.2f} | {tp1:.4f}) için 1-4 saatlik volatilite döngüsü; TP2 (+%{tp2_pct:.2f} | {tp2:.4f}) için trend takip döngüsü hedeflendi.
🌐 İSTİHBARAT & KANTİTATİF ANALİZ: Risk/Ödül: 1:{rr_ratio:.2f} | Koruyucu Stop: -%{sl_pct:.2f} ({sl:.4f}). Darwin volatilite adaptörü ve likidite radarı pozisyonu onayladı.
🧠 KONSEYİN NİHAİ KARARI: Kuantitatif Konsey teyitli. Dinamik koruma devrede, hedefe kilitlenildi."""

def generate_deterministic_reject_report(symbol: str, error_msg: str) -> str:
    err = str(error_msg or "").upper()
    
    if "GRID_UNPROFITABLE" in err or "COMMISSION" in err:
        reason = "Yatay Rejimde Komisyon Koruması (GRID_UNPROFITABLE_DUE_TO_COMMISSION)"
        desc = "Fiyat aralığı (oynaklık) dar olduğu için beklenen kazanç borsa komisyonunu ve makası kurtarmıyor."
        sol = "Müdahale gerekmez. Volatilite (ATR) arttığında veya net bir trend başladığında bot otomatik işleme girecektir."
    elif "KNIFE" in err or "GUARDIAN_DROP" in err:
        reason = "Serbest Düşüş Koruması (Düşen Bıçak)"
        desc = "Varlık gün içinde sert düştüğü için sermayeyi korumak amacıyla alım veto edildi."
        sol = "Düşüş durulup toparlanma teyidi geldiğinde radar yeniden açılacaktır."
    elif "SPREAD" in err:
        reason = "Yüksek Alış-Satış Makası (Spread Koruması)"
        desc = "Borsa tahtasındaki alış-satış makası izin verilen limitin üzerinde; kayma (slippage) yememek için engellendi."
        sol = "Tahtada likidite normale döndüğünde işlem açılabilir."
    elif "INSUFFICIENT" in err or "BALANCE" in err or "BAKIYE" in err:
        reason = "Yetersiz Bakiye / Bütçe Kotası"
        desc = "Piyasa için ayrılan nakit veya bütçe kotası dolu."
        sol = "Borsa nakit bakiyesini veya tahsis edilen bütçe limitlerini kontrol edin."
    elif "API" in err or "PERMISSION" in err or "IP" in err:
        reason = f"Borsa API Hatası ({error_msg})"
        desc = "Borsa API bağlantısı veya yetkilendirme yanıt vermedi."
        sol = "Borsa API anahtarlarınızı, IP kısıtlamalarını ve Spot yetkilerini kontrol edin."
    else:
        reason = f"Risk/Broker Koruması ({error_msg or 'Kural İptali'})"
        desc = "Sistem sermaye güvenliğini sağlamak için işlemi veto etti."
        sol = "Piyasa koşulları ve risk filtreleri uygun olduğunda yeni fırsatlar değerlendirilecektir."

    return f"""🚨 OPERASYON İPTAL EDİLDİ: [{symbol}]
⚠️ RED SEBEBİ: {reason}
💡 AÇIKLAMA: {desc}
🛠️ DURUM: {sol}"""

async def ask_gemini(prompt: str) -> str:
    """Eski ad korundu; artık LLM zinciri (Claude -> Gemini). Yanıt yoksa None (çağıran deterministik rapora düşer)."""
    try:
        from services.ai.llm_gateway import llm_chat
        text = (await asyncio.to_thread(llm_chat, [{"role": "user", "content": prompt}], 700)).strip()
        return text or None
    except Exception as e:
        logger.warning(f"LLM zinciri yanıt vermedi (deterministik rapora düşülüyor): {e}")
        return None

class ActiveTradeReporter:
    def __init__(self, max_history=10):
        self.reports: List[Dict[str, Any]] = []
        self.max_history = max_history

    async def generate_and_store_report(self, symbol: str, price: float, tp1: float, tp2: float, sl: float, action: str = "BUY", status: str = "SUCCESS", error_msg: str = None):
        """
        İşlem açıldığı anda arka planda çalışarak Yüce Divan komite tartışması eşliğinde
        4 adım ötesini düşünen net bir harekat raporu üretir. Gemini kotası biterse kusursuz kuant fallback çalışır.
        """
        try:
            ai_response = None
            if status == "SUCCESS":
                prompt = f"""
Komutanın emriyle az önce {symbol} varlığında {price} fiyatından {action} pozisyonu başarıyla açıldı!
Hedefler -> TP1: {tp1:.4f}, TP2: {tp2:.4f}, SL (Zarar Kes): {sl:.4f}.

SENİN GÖREVİN: 3 farklı profesyonel ajan (Makro Stratejist, Kantitatif Algoritma Uzmanı ve Kriz Yöneticisi) olarak kendi içinizde bu işlemi masaya yatırmak ve Komutana tek bir KUSURSUZ "HAREKAT RAPORU" sunmak.

Şartlar ve İçerik:
1. Kesinlik ve Netlik: Yuvarlak kelimeler kullanma. "Çıkabilir" yerine "Hedef vurulacaktır çünkü..." de. Kararlı ve askeri bir üslup kullan.
2. Zaman Öngörüsü: "TP1 hedefine yaklaşık X saat içinde varılması, TP2 için ise Y günlük bir tutma süresi öngörülüyor" şeklinde mantıksal zamanlama tahmini ver.
3. Haber ve Dış Etkenler (Kritik): FED, faiz kararları, regülasyonlar veya global piyasa takvimi gibi dış etkenleri katarak 4 adım ötesini düşün.
4. Kendi İçinizde Tartışın: Ajanlar arası fikir ayrılıklarını sentezleyip en kusursuz ve risksiz ortak kararı sunun.

Raporu şu formatta hazırla (Kısa, vurucu ve okunabilir Markdown formatında):

🎯 HAREKAT PLANI: [Varlık]
⏱ ZAMAN ÖNGÖRÜSÜ: [TP1 ve TP2 için saat/gün tahmini]
🌐 İSTİHBARAT & HABER AĞI: [Dış etkenler, FED, Balina hareketleri vs.]
🧠 KONSEYİN NİHAİ KARARI: [Net, kesin ve cesur bir kapanış cümlesi]
"""
                ai_response = await ask_gemini(prompt)
                if not ai_response:
                    ai_response = generate_deterministic_sitrep(symbol, price, tp1, tp2, sl, action)
            else:
                prompt = f"""
Komutanın emriyle az önce {symbol} varlığına planlanan otonom operasyon risk/filtre motoru tarafından VETO EDİLDİ!
Red Detayı / Hata: {error_msg}

SENİN GÖREVİN: Yüce Divan Kriz Yöneticisi olarak komutana bu durumu kısa, net ve vurucu şekilde raporlamak.
ÖNEMLİ: Hata sebebi GRID_UNPROFITABLE veya komisyon/oynaklık ise, 'API yetkisi arızası' gibi yanlış ifadeler kullanma; yatay piyasada komisyon kaybını önleme amacıyla emrin bilinçli durdurulduğunu açıkla.
Raporu şu formatta hazırla:
🚨 OPERASYON İPTAL EDİLDİ: [{symbol}]
⚠️ RED SEBEBİ: [Hatanın senin gözünden analizi]
💡 AÇIKLAMA: [Risk/Komisyon açıklaması]
🛠️ ÇÖZÜM ÖNERİSİ / DURUM: [Durum değerlendirmesi]
"""
                ai_response = await ask_gemini(prompt)
                if not ai_response:
                    ai_response = generate_deterministic_reject_report(symbol, error_msg)
            
            report = {
                "id": str(int(time.time())),
                "timestamp": time.time(),
                "symbol": symbol,
                "action": action,
                "price": price,
                "status": status,
                "content": ai_response,
                "is_new": True
            }
            
            self.reports.insert(0, report)
            # Sınırı aşanları temizle
            if len(self.reports) > self.max_history:
                self.reports.pop()
                
            logger.info(f"[ACTIVE REPORTER] {symbol} için rapor başarıyla oluşturuldu ve sisteme eklendi.")
        
        except Exception as e:
            logger.error(f"[ACTIVE REPORTER] Rapor oluşturulurken hata: {e}")

    async def seed_from_live_trades(self, live_trade_manager):
        """
        Sistem yeniden başladığında RAM temizlense bile, mevcut AÇIK POZİSYONLAR için
        harekat raporları üretir.
        """
        if not live_trade_manager or not hasattr(live_trade_manager, "positions"): return
        
        open_positions = list(live_trade_manager.positions.values())[:3]
        for pos in open_positions:
            try:
                if any(r.get('symbol') == pos.symbol for r in self.reports): continue
                
                entry_pr = float(pos.entry_price)
                curr_pr = float(pos.current_price) if pos.current_price else entry_pr
                pnl_pct = ((curr_pr - entry_pr) / entry_pr) * 100 if pos.side == "BUY" else ((entry_pr - curr_pr) / entry_pr) * 100
                
                prompt = f"""
Komutanım, sistem yeniden başlatıldı ve radarımızda hala AÇIK OLAN BİR OPERASYON tespit ettik:
Varlık: {pos.symbol}
Giriş Fiyatı: {entry_pr:.4f}
Güncel Fiyat: {curr_pr:.4f}
Anlık Kâr/Zarar: %{pnl_pct:.2f}
Hedef (TP): {pos.target_profit_price:.4f}
Zarar Kes (SL): {pos.stop_loss_price:.4f}

Format:
🎯 GÜNCEL DURUM: [{pos.symbol} için devam eden harekat analizi]
⏱ ZAMAN/HEDEF ÖNGÖRÜSÜ: [Kalan TP hedefine dair askeri yorum]
🧠 KONSEYİN NİHAİ KARARI: [Savaşmaya devam mı, yoksa stop loss mu yaklaştırılmalı?]
"""
                ai_response = await ask_gemini(prompt)
                if not ai_response:
                    ai_response = f"""🎯 GÜNCEL DURUM: {pos.symbol} pozisyonu sürdürülüyor (Giriş: {entry_pr:.4f}, Anlık: {curr_pr:.4f}, K/Z: %{pnl_pct:.2f}).
⏱ ZAMAN/HEDEF ÖNGÖRÜSÜ: TP hedefi ({pos.target_profit_price:.4f}) doğrultusunda swing momentum takibi devrede.
🧠 KONSEYİN NİHAİ KARARI: Pozisyon kural tabanlı stop ({pos.stop_loss_price:.4f}) ve dinamik trailing koruması altındadır."""
                
                report = {
                    "id": str(int(time.time())) + "_seed",
                    "timestamp": time.time(),
                    "symbol": pos.symbol,
                    "action": pos.side,
                    "price": entry_pr,
                    "content": ai_response,
                    "is_new": False
                }
                self.reports.append(report)
                await asyncio.sleep(1)
            except Exception as e:
                logger.error(f"[ACTIVE REPORTER] Açık pozisyon seed hatası: {e}")

    def get_latest_reports(self) -> List[Dict[str, Any]]:
        return self.reports

active_trade_reporter = ActiveTradeReporter(max_history=10)
