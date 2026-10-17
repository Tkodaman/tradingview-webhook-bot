import asyncio
import re
import time
import urllib.request
import json
import random
from functools import partial
from datetime import datetime
from core.logger import logger
from services.market_feed.live_stream import live_trade_manager

class AIVoiceEngine:
    def __init__(self):
        self.current_alarm = "Otonom sistem başlatıldı. Kripto piyasası (21-MA / 50-MA) destek kırılımları izleniyor..."
        self.current_thought = "[Zeka Motoru]: Admin ile senkronizasyon sağlandı. Piyasa verileri taranıyor, ML modeli aktif."
        self.last_update = datetime.now()
        self._last_offline_log = 0.0       # LLM yanıtsızlık uyarısı saatte bir
        self._last_empty_log = 0.0         # 'hatta alıma yakın varlık yok' bilgisi saatte bir (ayrı sayaç)

    async def generate_voice(self):
        """Piyasa verilerini alıp LLM'e sorarak dış ses üretir"""
        try:
            # 1. Sistemin derin canlı verilerini topla (Gerçeklik katmanı)
            from services.engine.experience_memory_engine import experience_memory_engine
            from services.engine.auto_runner import tv_auto_runner, bot_thought_stream
            
            mem_summary = experience_memory_engine.get_summary()
            win_rate = getattr(mem_summary, "win_rate_pct", 0)
            pnl = getattr(mem_summary, "net_pnl_usd", 0)
            insights = getattr(mem_summary, "learned_rules_and_insights", [])
            last_insight = insights[-1] if insights else "Henüz bir ders çıkarılmadı."
            
            # Portföy durumu
            open_positions = len([p for p in live_trade_manager.positions.values() if p.status == "OPEN"])
            port_status = f"Açık Pozisyon: {open_positions} (Max Kapasite: 14)"
            is_full = open_positions >= 14
            
            # RADAR = FIRSAT OLGUNLAŞMA HATTI (DYL ile aynı satırlar, yalnız açık piyasa ve ölçülmüş veri).
            # Eskiden market_prices'tan 'xr < 0.5' ile seçiliyordu: ölçülmemiş XR=0 olan KAPALI NASDAQ hisseleri (NVDA/AAPL/MSFT,
            # hacim 0.00x, değişim %0.00) 'hedef' sayılıp LLM'e sıfırlar yorumlatılıyordu (18 Eki ekranı).
            from services.engine import opportunity_pipeline as _opm
            snap = _opm.opportunity_pipeline.get()
            fresh = bool(snap.get("ts")) and time.time() - float(snap["ts"]) < 600
            near = [a for a in (snap.get("items") or []) if a["stage"] != "İZLEMEDE"][:3] if fresh else []
            if not near:
                now_ts = time.time()
                if now_ts - self._last_empty_log > 3600:
                    self._last_empty_log = now_ts
                    logger.info("[Voice Engine] Hatta alıma yakın varlık yok ya da matris bayat; LLM yorumu üretilmedi (uydurma yok).")
                return
            radar_info = "FIRSAT HATTI (botun kendi giriş kapıları; yalnız ölçülmüş veri):\n" + "\n".join(
                f"- {a['symbol']} [{a['stage']}] alıma yakınlık %{a['proximity']} | yol (dirence kadar) "
                f"{('%' + str(a['runway'])) if a['runway'] is not None else 'ölçülemedi'} | güven "
                f"{('%' + format(a['confidence'], '.0f')) if a['confidence'] is not None else '-'} | gün "
                f"{('%' + format(a['change_pct'], '+.2f')) if a['change_pct'] is not None else '-'} | eksik: {'; '.join(a['missing']) or 'yok'}"
                for a in near)
                
            # Sanal İzleme Listesi (Özgüven verisi)
            virtuals = getattr(tv_auto_runner, "virtual_paper_trades", {})
            virtual_info = f"Arka planda {len(virtuals)} varlık sanal olarak izleniyor."
            
            # Son teknik thought
            last_thought = bot_thought_stream._log[0]["message"] if bot_thought_stream._log else "Yok"

            prompt = f"""
Sen 'Yüce Divan', bu botun piyasa yorumcususun. Admin, bir varlığın ALIMA ne kadar yakın olduğunu ve ne eksik olduğunu bilmek istiyor.

GERÇEK SİSTEM VERİLERİ (yalnız bunlar; başka sayı yok):
{radar_info}
Portföy: {port_status}

Görev: "thought" alanında, yukarıdaki her varlık için şu biçimde yaz:
🎯 [SEMBOL] — [AŞAMA] (alıma yakınlık %X)
• Ne hazır: geçen koşulları tek cümleyle.
• Ne eksik: eksik koşul(lar) ve hangi sayının değişmesi gerektiği (örn. "geri çekilme", "yol %4'ün üstüne çıkmalı").
• Ne izlenmeli: bu eksik giderilirse ne olur; giderilmezse neden beklenir.

Kurallar:
1. YALNIZ verilen sayıları kullan; verilmeyen (hacim, XR, CMF vb.) hiçbir değeri yazma, tahmin etme.
2. Sakin, net ve kanıta dayalı yaz; abartı, askeri dil ve "infaz/kesin/muazzam" gibi kesinlik iddiası yok.
3. Al-sat emri verme: aşamayı ve eksiği anlat. Gerçek Binance TR alımı kanıt kapısıyla kapalıdır.

Lütfen tam olarak aşağıdaki JSON formatında cevap ver:
{{
    "alarm": "En yakın varlığı ve tek eksiğini söyleyen 1 cümle.",
    "thought": "Yukarıdaki biçimde, her varlık için 3 madde."
}}
"""
            # LLM zinciri (Claude -> Gemini) llm_master_agent üzerinden
            from services.ai.llm_master_agent import llm_master_agent
            
            try:
                content = await asyncio.to_thread(partial(llm_master_agent.chat, prompt, max_tokens=2048))
                if not content or str(content).startswith("["):
                    # '[LLM_OFFLINE]' / '[LLM_ERROR]': tüm sağlayıcılar yanıt vermedi -> JSON ayrıştırma hatası DEĞİL, bağlantı sorunu
                    now_ts = time.time()
                    if now_ts - self._last_offline_log > 3600:
                        self._last_offline_log = now_ts
                        logger.warning(f"[Voice Engine] LLM yanıt vermedi ({str(content)[:80]}); dış ses güncellenmedi (saatte bir loglanır).")
                    return
                # Markdown bloklarını temizle; ilk '{' ile son '}' arasını al
                if "```json" in content:
                    content = content.split("```json")[1].split("```")[0].strip()
                elif "```" in content:
                    content = content.split("```")[1].strip()
                _m = re.search(r"\{.*\}", content, re.DOTALL)
                parsed = json.loads(_m.group(0) if _m else content)
                
                if "alarm" in parsed and "thought" in parsed:
                    self.current_alarm = parsed["alarm"]
                    self.current_thought = "[YZ Dış Sesi]: " + parsed["thought"]
                    self.last_update = datetime.now()
                    
                    # YENİ: LLM düşüncelerini (Dış Ses) doğrudan teknik akışın (İç Ses) arasına serpiştir. 
                    # Böylece hem sade kalmaz hem de diğer otonom ajanların loglarıyla birlikte akar.
                    bot_thought_stream.add("🤖 Yüce Divan (Yapay Zeka)", "SISTEM", parsed["thought"], "INFO")
                    
                    logger.info("[Voice Engine] Dış ses başarıyla güncellendi ve akışa eklendi.")
            except Exception as e:
                logger.error(f"[Voice Engine] LLM bağlantı veya parse hatası: {e}")
                
        except Exception as e:
            logger.error(f"[Voice Engine] Dış ses üretimi sırasında genel hata: {e}")

    async def start_voice_loop(self):
        """Başlangıçta hemen bir kez üretir, sonra her 300 saniyede günceller"""
        await self.generate_voice()  # İlk çalıştırmada hemen üret — marquee'de 'başlatılıyor' mesajı kalmasın
        while True:
            await asyncio.sleep(300)
            await self.generate_voice()

ai_voice_engine = AIVoiceEngine()
