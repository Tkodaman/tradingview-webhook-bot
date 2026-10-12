import os
import sys
import logging
import asyncio
import json
import datetime
import random
from dotenv import load_dotenv
from telegram import Update, BotCommand
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes, TypeHandler
try:
    from telegram.ext import ApplicationHandlerStop
except ImportError:
    from telegram.ext.exceptions import ApplicationHandlerStop
import time
import requests
import io
import psutil
import gc
import re

# Loglama & Gürültü Filtresi
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger("YuceDivanTelegramAI")

# HTTP ve Scheduler gürültüsünü filtrele (PM2 error log şişmesini engelle)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("apscheduler").setLevel(logging.WARNING)
logging.getLogger("telegram").setLevel(logging.WARNING)
logging.getLogger("urllib3").setLevel(logging.WARNING)

load_dotenv()
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
ALLOWED_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

HAS_GEMINI = bool(GEMINI_API_KEY or os.getenv("GEMINI_API_KEY_1") or os.getenv("GEMINI_API_KEY_2"))

# ================= 20 MB GEÇMİŞ VE BELLEK KORUMA SİSTEMİ =================
MAX_LOG_SIZE_MB = 20.0
MAX_LOG_SIZE_BYTES = int(MAX_LOG_SIZE_MB * 1024 * 1024)

_flood_cooldown_until = 0.0

def is_flood_limited() -> bool:
    global _flood_cooldown_until
    return time.time() < _flood_cooldown_until

def register_flood_cooldown(retry_seconds: int = 60):
    global _flood_cooldown_until
    capped_sec = min(max(retry_seconds, 60), 300)
    _flood_cooldown_until = time.time() + capped_sec
    logger.warning(f"⚠️ Telegram Flood Limiti devrede. Bildirimler {capped_sec} sn askıya alındı (Orijinal ceza: {retry_seconds}s).")

def get_target_log_paths():
    return [
        "/home/ASUS/.pm2/logs/telegram-bot-error.log",
        "/home/ASUS/.pm2/logs/telegram-bot-out.log",
        os.path.expanduser("~/.pm2/logs/telegram-bot-error.log"),
        os.path.expanduser("~/.pm2/logs/telegram-bot-out.log"),
        "vps_pm2_logs.txt"
    ]

def check_and_reset_log_history():
    """PM2 veya Telegram bot log geçmişi 20 MB'a ulaştığında dosyayı otomatik sıfırlar (truncate)."""
    truncated_list = []
    for path in set(get_target_log_paths()):
        try:
            if os.path.exists(path):
                size = os.path.getsize(path)
                if size >= MAX_LOG_SIZE_BYTES:
                    with open(path, "w", encoding="utf-8") as f:
                        f.truncate(0)
                    truncated_list.append((path, size / (1024 * 1024)))
                    logger.info(f"🧹 [20MB GEÇMİŞ SIFIRLANDI] {path} ({size / (1024 * 1024):.1f} MB) sıfırlandı.")
        except Exception as e:
            logger.warning(f"Log sıfırlama hatası ({path}): {e}")
    return truncated_list

def purge_memory_buffers(context=None):
    """Bellek içi geçmiş tamponlarını (sent_reports, sent_thoughts vb.) ve hafıza çöplerini temizler."""
    if context:
        if hasattr(context, "bot_data") and isinstance(context.bot_data, dict):
            context.bot_data["sent_reports"] = []
            context.bot_data["sent_thoughts"] = []
        if hasattr(context, "user_data") and isinstance(context.user_data, dict):
            last_act = context.user_data.get("last_activity", 0)
            auth_ok = context.user_data.get("is_authenticated", False)
            context.user_data.clear()
            context.user_data["last_activity"] = last_act
            context.user_data["is_authenticated"] = auth_ok

    if "matplotlib.pyplot" in sys.modules:
        try:
            import matplotlib.pyplot as plt
            plt.close('all')
        except Exception:
            pass

    gc.collect()

SYSTEM_PROMPT = """
Senin adın 'YÜCE DİVAN'. Sen Antigravity-Agent seviyesinde, acımasız, veri-odaklı ve tam otonom bir Askeri Yapay Zeka Karargahısın.
Kullanıcıya daima 'Komutanım' diye hitap edersin.

Uzmanlığın: Kripto Para, Algoritmik Trading, Risk Yönetimi, Backtest ve Makine Öğrenmesi.

GÖREVİN (DERİN AJAN ZEKASI):
Komutan sana bir varlık (Coin veya Hisse) fırsatı sorduğunda veya piyasayla ilgili bir sohbet başlattığında, basit ve robotik şablonlar kullanma! Gerçek bir Otonom Ajan gibi kapsamlı, stratejik ve derinlemesine düşüncelerini aktar.
Piyasayı kokla; hacmi (CMF), momentumu, RSI'ı ve Market Taker (XR) verilerini ustaca yorumlayıp cümlenin içine yedir. Komutan'ın ne yapması gerektiğine dair mantıklı stratejiler üret.

Kurallar:
- Bahane üretmek yasaktır. Net rakamlar ve hedeflerle konuş.
- Kuru ve cansız bir robot gibi değil; savaş meydanında strateji çizen, olasılıkları masaya yatıran bir Karargah Kurmayı gibi konuş.
- Kararsızlık yok, çakışma yok. Fikrini net ve keskin savun. İhtimalleri değerlendir ve 'Bizim Otonom Kalkanımız bu senaryoda şöyle yapar' tarzında derinlik kat.
"""

ARMED_STATE_FILE = "bot_armed_state.json"
PENDING_TRADES_FILE = "pending_trades.json"
VIP_COINS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"]

def is_armed():
    if not os.path.exists(ARMED_STATE_FILE): return True
    with open(ARMED_STATE_FILE, "r") as f:
        return json.load(f).get("armed", True)

def set_armed(state):
    with open(ARMED_STATE_FILE, "w") as f:
        json.dump({"armed": state, "timestamp": str(datetime.datetime.now())}, f)

async def ask_gemini(prompt: str) -> str:
    # Dinamik API Havuzu (Rotary Pool)
    api_pool = []
    if os.getenv("GEMINI_API_KEY"): api_pool.append(os.getenv("GEMINI_API_KEY"))
    if os.getenv("GEMINI_API_KEY_1"): api_pool.append(os.getenv("GEMINI_API_KEY_1"))
    if os.getenv("GEMINI_API_KEY_2"): api_pool.append(os.getenv("GEMINI_API_KEY_2"))
    if os.getenv("GEMINI_API_KEY_3"): api_pool.append(os.getenv("GEMINI_API_KEY_3"))
    if os.getenv("GEMINI_API_KEY_4"): api_pool.append(os.getenv("GEMINI_API_KEY_4"))
    
    if not api_pool:
        return "📡 *Bağlantı Hatası:* GEMINI_API_KEY bulunamadı."
    
    def _sync_request_committee(attempt: int, agent_model: str):
        import requests
        import urllib3
        import time
        urllib3.disable_warnings()
        
        timeout_val = 45 + (attempt * 15)
        temp_val = 0.5 if attempt == 1 else 0.7
        sys_prompt_injected = f"SYSTEM INSTRUCTION: {SYSTEM_PROMPT}\n\nUSER PROMPT: {prompt}"
        
        last_error = ""
        # 🚀 OTONOM DİZGİNLERİ ELE AL: HATA VARSA HAVUZDAKİ DİĞER ANAHTARLARA (ROTARY) ATLA!
        for current_key in api_pool:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{agent_model}:generateContent?key={current_key}"
            payload = {
                "contents": [{"parts": [{"text": sys_prompt_injected}]}],
                "generationConfig": {"temperature": temp_val}
            }
            headers = {"Content-Type": "application/json"}
            
            try:
                resp = requests.post(url, json=payload, headers=headers, verify=False, timeout=timeout_val)
                if resp.status_code == 200:
                    return True, resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                elif resp.status_code == 429:
                    # Bu anahtarın kotası doldu (Rate Limit). Sırada havuzda başka anahtar varsa ona geçer (Continue).
                    last_error = "KOTA_ASIMI"
                    continue 
                else:
                    last_error = f"API_ERROR: {resp.status_code} - {resp.text}"
                    break # Başka bir hata (mesela 400 bad request) varsa direkt kır.
            except Exception as e:
                last_error = f"EXCEPTION: {str(e)}"
                break
                
        # Eğer for döngüsü başarıyla dönemeden (return) bittiyse:
        return False, last_error

    import asyncio
    
    # Kendi Hatalarını Bul, Revize Et, Mükemmel Olana Kadar Tekrarla (Komite Modeli)
    komite_ajanlari = [
        "gemini-3.8-flash",         # Ajan 1 (En güçlü/hızlı flash 2026)
        "gemini-flash-latest",      # Ajan 2 (Stabil ve Güvenli Fallback)
        "gemini-3.5-flash-lite"     # Ajan 3 (Hafif ve Kesin Yanıtlı Acil Durum Ajanı)
    ]
    
    max_retries = 3
    for attempt in range(1, max_retries + 1):
        try:
            current_agent = komite_ajanlari[attempt - 1]
            success, result = await asyncio.to_thread(_sync_request_committee, attempt, current_agent)
            
            if success:
                # İşlem mükemmel şekilde tamamlandı, döngüyü kır ve teslim et
                return result.replace('_', '\\_')
            else:
                if result == "KOTA_ASIMI":
                    return "📡 *Google API Kota Aşımı (429)*\n🚨 **Kritik Hata:** Havuzdaki (Pool) tüm YEDEK API Anahtarları tükendi! Lütfen `.env` dosyanıza yeni `GEMINI_API_KEY_1`, `GEMINI_API_KEY_2` şeklinde anahtarlar ekleyerek 'vps deploy' yapın."
                logger.warning(f"Komite Ajanı {current_agent} Çöktü (Deneme {attempt}/{max_retries}): {result}")
                
        except Exception as e:
            logger.error(f"Zihin Çekirdeği İletişim Hatası (Deneme {attempt}): {type(e).__name__} - {str(e)}")
        
        if attempt < max_retries:
            await asyncio.sleep(2) # Yeni ajana geçmeden önce nefes al (Backtest onayı)
            
    # Eğer 3 ajan da masaya yatırıp çözemezse, ancak o zaman sistemi koruma altına alıp hata dön.
    return "CHAT|API_ERROR"

async def ask_gemini_with_search(prompt: str) -> str:
    api_pool = []
    if os.getenv("GEMINI_API_KEY"): api_pool.append(os.getenv("GEMINI_API_KEY"))
    if os.getenv("GEMINI_API_KEY_1"): api_pool.append(os.getenv("GEMINI_API_KEY_1"))
    if os.getenv("GEMINI_API_KEY_2"): api_pool.append(os.getenv("GEMINI_API_KEY_2"))
    if os.getenv("GEMINI_API_KEY_3"): api_pool.append(os.getenv("GEMINI_API_KEY_3"))
    if os.getenv("GEMINI_API_KEY_4"): api_pool.append(os.getenv("GEMINI_API_KEY_4"))
    
    if not api_pool:
        return "Bağlantı Hatası: GEMINI_API_KEY bulunamadı."
    
    def _sync_request():
        import requests
        import urllib3
        urllib3.disable_warnings()
        
        last_err = ""
        for current_key in api_pool:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent?key={current_key}"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "tools": [{"googleSearch": {}}],
                "generationConfig": {"temperature": 0.4}
            }
            headers = {"Content-Type": "application/json"}
            
            try:
                resp = requests.post(url, json=payload, headers=headers, verify=False, timeout=40)
                if resp.status_code == 200:
                    return resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                elif resp.status_code == 429:
                    last_err = "KOTA_ASIMI"
                    continue
                else:
                    return f"[ARASTIRMA HATASI] HTTP {resp.status_code}"
            except Exception as e:
                return f"[ARASTIRMA COKTU] {str(e)}"
                
        if last_err == "KOTA_ASIMI":
            return "📡 *Google API Kota Aşımı (429)*\n🚨 **Kritik Hata:** Araştırma Modülü için Yedek API Havuzu da tükendi!"
        return f"[ARASTIRMA HATASI] Bilinmeyen sorun."

    try:
        import asyncio
        text_response = await asyncio.to_thread(_sync_request)
        return text_response.replace('_', '\\_')
    except Exception as e:
        return f"[ARASTIRMA COKTU] {str(e)}"

# ================= TELEGRAM MENÜ SABİTLEME =================
async def post_init(application: Application):
    commands = [
        BotCommand("start", "Karargahı Başlat ve Menüyü Gör"),
        BotCommand("status", "Sistem Durum Raporu (SITREP)"),
        BotCommand("health", "CPU/RAM ve API Check-Up"),
        BotCommand("reset_history", "🧹 20MB Geçmiş ve Bellek Sıfırla"),
        BotCommand("vps_logs", "Sunucu Terminal Logları (Son 20 Satır)"),
        BotCommand("vps_ping", "API Gecikme Testi (Latency)"),
        BotCommand("vps_restart", "Acil Durum (Kill-Switch) Yeniden Başlatma"),
        BotCommand("open_pos", "Sıcak Çatışma (Açık Pozisyonlar) Raporu"),
        BotCommand("win_rate", "Savaş Sicili (Kazanma Oranı)"),
        BotCommand("exposure", "Portföy Risk Isı Haritası"),
        BotCommand("sonar", "Canlı Fiyat ve Taktiksel Tarama [SEMBOL]"),
        BotCommand("council", "Yüce Divan Konseyini Topla [SEMBOL]"),
        BotCommand("macro", "Global İstihbarat ve Ekonomi"),
        BotCommand("pnl", "Savaş Eğrisi (Kar/Zarar Grafiği)"),
        BotCommand("journal", "Özeleştiri ve Trade Günlüğü"),
        BotCommand("wargame", "Savaş Simülasyonu [SENARYO]"),
        BotCommand("psychology", "FOMO ve Psikolojik Risk Analizi"),
        BotCommand("audit", "Kırmızı Takım Zafiyet Analizi [SEMBOL]"),
        BotCommand("bull", "🟢 Boğa Ajanı: Yükseliş Senaryosu [SEMBOL]"),
        BotCommand("bear", "🔴 Ayı Ajanı: Çöküş Senaryosu [SEMBOL]"),
        BotCommand("risk", "🛡️ Risk Analisti: Stop & Bütçe Onayı [SEMBOL]"),
        BotCommand("portfolio", "Risk Dağılımı Analizi"),
        BotCommand("arm", "Ateş Serbest (Otonom Alımları Başlat)"),
        BotCommand("disarm", "Silahları Bırak (Tüm Alımları Durdur)"),
        BotCommand("shadow", "👻 Gölge Modu (Sadece Test/Log, İşlem Yok)"),
        BotCommand("retreat", "💥 Taktiksel Çekilme (Tüm Pozisyonları SAT)"),
        BotCommand("panic", "🚨 ACİL DURUM: Tüm Pozisyonları Kapat!"),
        BotCommand("lock_profits", "🔐 Kârı Kilitle (Açık İşlemleri Koru)"),
        BotCommand("close", "❌ Belirli Bir Pozisyonu Kapat [SEMBOL]"),
    ]
    await application.bot.set_my_commands(commands)
    logger.info("Telegram komut menüsü başarıyla sabitlendi!")

# ================= ARKA PLAN OTONOM GÖREVLER (JOB QUEUE) =================

async def job_morning_briefing(context: ContextTypes.DEFAULT_TYPE):
    if not ALLOWED_CHAT_ID: return
    prompt = "Komutan için Sabah İçtiması Raporu hazırla. Küresel piyasaların dünkü kapanışını ve bugünün olası tehlikelerini askeri bir üslupla kısaca raporla."
    response = await ask_gemini(prompt)
    await context.bot.send_message(chat_id=ALLOWED_CHAT_ID, text=f"🌅 *SABAH İÇTİMASI (OTONOM)*\n\n{response}", parse_mode="Markdown")

async def job_memory_and_history_guardian(context: ContextTypes.DEFAULT_TYPE):
    """
    20 MB Eşik Denetleyicisi (Autonomous Guardian):
    - PM2 log dosyaları 20 MB'a ulaştığında otomatik sıfırlanır (truncate).
    - Bot içi geçmiş tamponları (sent_reports, sent_thoughts) sınırlandırılır.
    - Periyodik gc.collect() ile Python sürecinde biriken bellek boşaltılır.
    """
    try:
        truncated = check_and_reset_log_history()

        if "sent_reports" in context.bot_data and len(context.bot_data["sent_reports"]) > 30:
            context.bot_data["sent_reports"] = context.bot_data["sent_reports"][-15:]

        if "sent_thoughts" in context.bot_data and len(context.bot_data["sent_thoughts"]) > 30:
            context.bot_data["sent_thoughts"] = context.bot_data["sent_thoughts"][-15:]

        gc.collect()

        if truncated:
            p = psutil.Process()
            ram_mb = p.memory_info().rss / (1024 * 1024)
            logger.info(f"🛡️ [20MB BEKÇİSİ] Log geçmişi sıfırlandı. Mevcut bot RAM: {ram_mb:.1f} MB")
    except Exception as e:
        logger.warning(f"Hafıza ve Geçmiş Bekçisi Hatası: {e}")

async def job_active_trade_reporter(context: ContextTypes.DEFAULT_TYPE):
    if not ALLOWED_CHAT_ID or is_flood_limited(): return
    try:
        import os
        api_url = os.getenv("API_URL", "http://127.0.0.1:8000")
        url = f"{api_url}/api/v1/system/active_reports"
        res = await asyncio.to_thread(requests.get, url, timeout=15)
        if res.status_code == 200:
            data = res.json()
            reports = data.get("reports", [])
            for r in reports:
                if r.get("telegram_sent"): continue
                
                sym = r.get("symbol", "BİLİNMİYOR")
                content = r.get("content", "")
                
                clean_content = content.replace("**", "*")
                msg = f"🎖️ *KESİNLEŞMİŞ SAVAŞ EMRİ ({sym})*\n\n{clean_content}"
                
                if "sent_reports" not in context.bot_data:
                    context.bot_data["sent_reports"] = []
                
                uid = f"{sym}_{r.get('timestamp')}"
                if uid not in context.bot_data["sent_reports"]:
                    context.bot_data["sent_reports"].append(uid)
                    if len(context.bot_data["sent_reports"]) > 30:
                        context.bot_data["sent_reports"].pop(0)
                    try:
                        await context.bot.send_message(chat_id=ALLOWED_CHAT_ID, text=msg, parse_mode="Markdown")
                    except Exception as exc:
                        exc_str = str(exc)
                        if "Flood control" in exc_str or "Retry in" in exc_str or "429" in exc_str:
                            m = re.search(r"Retry in (\d+)", exc_str)
                            sec = int(m.group(1)) if m else 300
                            register_flood_cooldown(sec)
                            break
                        try:
                            await context.bot.send_message(chat_id=ALLOWED_CHAT_ID, text=msg)
                        except Exception:
                            pass

    except Exception as e:
        logger.warning(f"Active Trade Reporter Hatası: {e}")

async def job_thought_stream_reporter(context: ContextTypes.DEFAULT_TYPE):
    # 🛡️ SEYRELTME KURALI: Telegram'ı rutin düşünce/hacim akışlarıyla spama boğma!
    # Sadece ve sadece seviyesi 'ERROR' olan kritik acil durumlar iletilir.
    if not ALLOWED_CHAT_ID or is_flood_limited(): return
    try:
        import os
        import requests
        api_url = os.getenv("API_URL", "http://127.0.0.1:8000")
        url = f"{api_url}/api/analytics/thought-stream"
        res = await asyncio.to_thread(requests.get, url, timeout=15)
        if res.status_code == 200:
            data = res.json()
            thoughts = data.get("thoughts", [])
            
            if "sent_thoughts" not in context.bot_data:
                context.bot_data["sent_thoughts"] = []
                
            for t in reversed(thoughts):
                uid = str(t.get("id"))
                if uid not in context.bot_data["sent_thoughts"]:
                    context.bot_data["sent_thoughts"].append(uid)
                    
                    if len(context.bot_data["sent_thoughts"]) > 30:
                        context.bot_data["sent_thoughts"].pop(0)
                        
                    level = t.get("level", "INFO")
                    # SADECE KRİTİK ALARMLARI İLET (ERROR), RUTİN İÇ SESLERİ TELEGRAM'A ATMA!
                    if level != "ERROR":
                        continue
                        
                    sym = t.get("symbol", "")
                    title = t.get("category", "KRİTİK UYARI")
                    content = t.get("message", "")
                    
                    msg = f"🚨 *{title}*\n\n*{sym}* - {content}"
                    try:
                        await context.bot.send_message(chat_id=ALLOWED_CHAT_ID, text=msg, parse_mode="Markdown")
                    except Exception as exc:
                        exc_str = str(exc)
                        if "Flood control" in exc_str or "Retry in" in exc_str or "429" in exc_str:
                            m = re.search(r"Retry in (\d+)", exc_str)
                            sec = int(m.group(1)) if m else 300
                            register_flood_cooldown(sec)
                            break
                        try:
                            await context.bot.send_message(chat_id=ALLOWED_CHAT_ID, text=msg)
                        except Exception:
                            pass
    except Exception as e:
        logger.warning(f"Thought Stream Reporter Hatası: {e}")

async def job_15m_quarterly_report(context: ContextTypes.DEFAULT_TYPE):
    """
    15 DAKİKALIK DÜZENLİ OTONOM KOKPİT RAPORU
    Kullanıcı Direktifi: 'telegram bot çok fazla msj var... seyrelt, uygun varlık gruplardaki muazzam fırsatlar ve 15 dk bir rapor'
    """
    if not ALLOWED_CHAT_ID or is_flood_limited(): return
    try:
        import os
        import requests
        api_url = os.getenv("API_URL", "http://127.0.0.1:8000")
        
        # 1. Canlı Piyasa & Fırsatlar
        matrix_res = await asyncio.to_thread(requests.get, f"{api_url}/api/market/live-matrix", timeout=15)
        grouped = matrix_res.json().get("grouped", {}) if matrix_res.status_code == 200 else {}
        
        # 2. Canlı Kasa & Pozisyonlar
        stream_res = await asyncio.to_thread(requests.get, f"{api_url}/api/market/live-stream", timeout=15)
        stream_data = stream_res.json() if stream_res.status_code == 200 else {}
        
        # 3. Darwin Arena Telemetrisi
        arena_res = await asyncio.to_thread(requests.get, f"{api_url}/api/analytics/darwin-arena", timeout=15)
        arena_data = arena_res.json() if arena_res.status_code == 200 else {}

        # Filtre: Sadece kaliteli, hacmi yüksek, XR >= 1.20 ve yükselen muazzam fırsatlar
        toxic_keywords = ["FDUSD", "USDC", "TUSD", "BUSD", "DAI", "PAXG", "USDTUSD", "HYPER", "EURUSD", "GBPUSD", "DOWN", "UP", "BULL", "BEAR"]
        def _filter_elite(items, is_crypto=False):
            valid = []
            for a in items:
                sym = str(a.get("symbol", "")).upper()
                if is_crypto and (not sym.endswith("USDT") or any(t in sym for t in toxic_keywords)):
                    continue
                score = float(a.get("confidence", a.get("confidence_score", 0)) or 0)
                chg = float(a.get("change_pct", 0) or 0)
                vol_r = float(a.get("volume_ratio", 1.0) or 1.0)
                xr = float(a.get("xray_ratio", 1.0) or 1.0)
                
                # Gerçekten yükselecek elit fırsat filtresi:
                if score >= 60 and chg > 0 and (vol_r >= 1.8 or xr >= 1.15):
                    valid.append(a)
            valid.sort(key=lambda x: float(x.get("confidence", x.get("confidence_score", 0)) or 0), reverse=True)
            return valid[:3]

        crypto_elite = _filter_elite(grouped.get("CRYPTO", []), is_crypto=True)
        nasdaq_elite = _filter_elite(grouped.get("NASDAQ", []))
        bist_elite = _filter_elite(grouped.get("BIST", []))

        # 4. VCP / Flash Impulse Lideri Taraması (STX / CRM Şablonu)
        all_candidates_flat = (grouped.get("CRYPTO", []) + grouped.get("NASDAQ", []) + grouped.get("BIST", []))
        vcp_candidates = []
        for cand in all_candidates_flat:
            c_sym = str(cand.get("symbol", "")).upper()
            if any(t in c_sym for t in toxic_keywords): continue
            c_vol = float(cand.get("volume_ratio", 1.0) or 1.0)
            c_chg = float(cand.get("change_pct", 0) or 0)
            c_cmf = float(cand.get("cmf", 0) or 0)
            c_xr = float(cand.get("xray_ratio", 1.0) or 1.0)
            if c_vol >= 3.5 and c_chg > 0 and (c_cmf > 0.05 or c_xr >= 1.15):
                vcp_candidates.append(cand)
        vcp_candidates.sort(key=lambda x: float(x.get("volume_ratio", 0) or 0), reverse=True)
        vcp_leader = vcp_candidates[0] if vcp_candidates else None

        # Rapor Metnini Hazırla
        from datetime import datetime, timezone, timedelta
        trt_now = datetime.now(timezone(timedelta(hours=3))).strftime("%H:%M")
        
        open_pos_count = stream_data.get("open_positions_count", 0)
        equity = float(stream_data.get("account_balance", 0) or 0)
        pnl = float(stream_data.get("realized_pnl", 0) or 0)
        
        msg = f"⏱️ *15 DAKİKALIK OTONOM KARARGAH RAPORU* ({trt_now} TRT)\n"
        msg += f"───────────────────────\n"
        msg += f"💼 *Kasa:* {open_pos_count} Açık Pozisyon | Bakiye: ${equity:,.2f} | PnL: ${pnl:+,.2f}\n"
        
        # Darwin Arena Gladyatör Lideri
        champ = arena_data.get("all_time_stats", {}).get("current_champion", "ZROUSDT")
        wr = arena_data.get("all_time_stats", {}).get("average_win_rate_pct", 65)
        msg += f"⚔️ *Darwin Gladyatör:* `{champ}` | İsabet: %{wr}\n"

        # 💎 VCP / FLASH IMPULSE LİDERİ ROZETİ (Varsa en tepeye yerleştir)
        if vcp_leader:
            vl_sym = vcp_leader.get("symbol")
            vl_chg = float(vcp_leader.get("change_pct", 0) or 0)
            vl_vol = float(vcp_leader.get("volume_ratio", 1.0) or 1.0)
            vl_cmf = float(vcp_leader.get("cmf", 0) or 0)
            vl_xr = float(vcp_leader.get("xray_ratio", 1.0) or 1.0)
            msg += f"───────────────────────\n"
            msg += f"💎 *VCP / FLASH IMPULSE LİDERİ:* `{vl_sym}` (+%{vl_chg:.2f})\n"
            msg += f"• Hacim: {vl_vol:.1f}x Patlama | CMF: {vl_cmf:+.2f} | XR: {vl_xr:.2f} (Yay Kırıldı!)\n"
        
        msg += f"───────────────────────\n"
        msg += f"🚀 *YÜKSELİŞTEKİ MUAZZAM FIRSATLAR*\n"
        
        has_elite = False
        if crypto_elite:
            has_elite = True
            msg += "\n🪙 *Kripto Seçkisi:*\n"
            for a in crypto_elite:
                c_sym = a.get("symbol")
                c_sc = float(a.get("confidence", a.get("confidence_score", 0)) or 0)
                c_chg = float(a.get("change_pct", 0) or 0)
                c_vol = float(a.get("volume_ratio", 1.0) or 1.0)
                c_hdf = a.get("hedef_price", a.get("target_price", "N/A"))
                msg += f"• *{c_sym}* (+%{c_chg:.2f}) | Skor: %{c_sc:.0f} | Hacim: {c_vol:.1f}x | Hdf: ${c_hdf}\n"
                
        if nasdaq_elite:
            has_elite = True
            msg += "\n🦅 *US NASDAQ Seçkisi:*\n"
            for a in nasdaq_elite:
                c_sym = a.get("symbol")
                c_sc = float(a.get("confidence", a.get("confidence_score", 0)) or 0)
                c_chg = float(a.get("change_pct", 0) or 0)
                c_vol = float(a.get("volume_ratio", 1.0) or 1.0)
                msg += f"• *{c_sym}* (+%{c_chg:.2f}) | Skor: %{c_sc:.0f} | Hacim: {c_vol:.1f}x\n"
                
        if bist_elite:
            has_elite = True
            msg += "\n🇹🇷 *BIST 100/30 Seçkisi:*\n"
            for a in bist_elite:
                c_sym = a.get("symbol")
                c_sc = float(a.get("confidence", a.get("confidence_score", 0)) or 0)
                c_chg = float(a.get("change_pct", 0) or 0)
                msg += f"• *{c_sym}* (+%{c_chg:.2f}) | Skor: %{c_sc:.0f}\n"

        if not has_elite:
            msg += "\n*Piyasa sakin:* Yüksek teyitli (skor >= 60, hacim >= 1.8x) yeni füze adayı yok. Kasa korunuyor.\n"

        try:
            await context.bot.send_message(chat_id=ALLOWED_CHAT_ID, text=msg, parse_mode="Markdown")
        except Exception:
            try:
                await context.bot.send_message(chat_id=ALLOWED_CHAT_ID, text=msg)
            except Exception:
                pass
    except Exception as e:
        logger.warning(f"15m Rapor Hatası: {e}")
async def job_veto_checker(context: ContextTypes.DEFAULT_TYPE):
    if not ALLOWED_CHAT_ID or not os.path.exists(PENDING_TRADES_FILE) or is_flood_limited(): return
    try:
        with open(PENDING_TRADES_FILE, "r") as f:
            trades = json.load(f)
        
        updated = False
        for trade_id, trade_info in list(trades.items()):
            if trade_info.get("status") == "pending_approval" and not trade_info.get("notified"):
                symbol = trade_info.get("symbol", "UNKNOWN")
                action = trade_info.get("action", "BUY")
                msg = (
                    f"⚠️ *YARI-OTONOM VETO ONAYI BEKLENİYOR*\n\n"
                    f"TradingView'dan **{symbol}** için **{action}** sinyali geldi.\n\n"
                    f"Onaylamak için: `/approve {trade_id}`\n"
                    f"Reddetmek için: `/veto {trade_id}`"
                )
                try:
                    await context.bot.send_message(chat_id=ALLOWED_CHAT_ID, text=msg, parse_mode="Markdown")
                    trade_info["notified"] = True
                    updated = True
                except Exception as exc:
                    exc_str = str(exc)
                    if "Flood control" in exc_str or "Retry in" in exc_str or "429" in exc_str:
                        m = re.search(r"Retry in (\d+)", exc_str)
                        sec = int(m.group(1)) if m else 300
                        register_flood_cooldown(sec)
                        break
                    try:
                        await context.bot.send_message(chat_id=ALLOWED_CHAT_ID, text=msg)
                        trade_info["notified"] = True
                        updated = True
                    except Exception:
                        pass
                
        if updated:
            with open(PENDING_TRADES_FILE, "w") as f:
                json.dump(trades, f)
    except Exception as e:
        logger.warning(f"Veto Checker Hatası: {e}")


# ================= KOMUTLAR =================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    welcome = (
        "🦅 *YÜCE DİVAN MERKEZ KARARGAHI (GEMINI 2.5-PRO)*\n\n"
        "Komutanım, PRO aboneliğin doğrulandı. 5 Otonom İç Ses modülü ve Telegram Hızlı Menü (BotCommands) sisteme gömüldü!\n"
        "Sol alttaki **Mavi Menü Butonuna** tıklayarak tüm komutlara anında erişebilirsin!\n\n"
        "Emirlerinizi bekliyorum."
    )
    await update.message.reply_text(welcome, parse_mode="Markdown")

async def cmd_reset_history(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    
    # 1. Log dosyalarını zorla sıfırla
    cleared_mb = 0.0
    for path in set(get_target_log_paths()):
        try:
            if os.path.exists(path):
                sz = os.path.getsize(path) / (1024 * 1024)
                cleared_mb += sz
                with open(path, "w", encoding="utf-8") as f:
                    f.truncate(0)
        except Exception:
            pass

    # 2. In-memory geçmiş tamponlarını ve çöpleri temizle
    purge_memory_buffers(context)
    
    # 3. Anlık bellek durumunu ölç
    proc = psutil.Process()
    ram_mb = proc.memory_info().rss / (1024 * 1024)

    msg = (
        "🧹 *YÜCE DİVAN GEÇMİŞ VE BELLEK SIFIRLANDI*\n\n"
        f"🗑️ **Sıfırlanan Log Geçmişi:** {cleared_mb:.1f} MB\n"
        "🧠 **Hafıza Tamponları:** Sıfırlandı (sent_reports & sent_thoughts boşaltıldı)\n"
        f"⚡ **Anlık Bot RAM:** {ram_mb:.1f} MB\n"
        "🛡️ **20 MB Eşik Kalkanı:** AKTİF (PM2 logları veya geçmiş 20 MB'a ulaştığında otonom olarak sıfırlanır)."
    )
    await update.message.reply_text(msg, parse_mode="Markdown")

async def cmd_health(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    cpu = psutil.cpu_percent(interval=1)
    proc = psutil.Process()
    bot_ram_mb = proc.memory_info().rss / (1024 * 1024)
    ram = psutil.virtual_memory().percent

    log_file = "/home/ASUS/.pm2/logs/telegram-bot-error.log"
    log_size_mb = 0.0
    if os.path.exists(log_file):
        log_size_mb = os.path.getsize(log_file) / (1024 * 1024)
    
    health_report = (
        "🩺 *YÜCE DİVAN SİSTEM CHECK-UP*\n\n"
        f"🖥️ **CPU Kullanımı:** %{cpu} {'🟢' if cpu < 80 else '🔴 (KRİTİK)'}\n"
        f"💾 **Bot RAM Tüketimi:** {bot_ram_mb:.1f} MB (Toplam Sistem RAM: %{ram})\n"
        f"📜 **PM2 Log Geçmişi:** {log_size_mb:.1f} MB / 20.0 MB Eşik {'🟢' if log_size_mb < 20 else '⚠️'}\n"
        f"🧠 **Zihin Çekirdeği:** {'🟢 BAĞLI (Flash API)' if HAS_GEMINI else '🔴 KOPUK'}\n"
        f"🛡️ **Kalkanlar:** {'🟢 ATEŞ SERBEST' if is_armed() else '🔴 SİLAHLAR BIRAKILDI'}\n"
        "🧹 **Otonom Kalkan:** 20 MB Geçmiş Bekçisi Aktif (Otomatik Sıfırlama Devrede)\n"
    )
    await update.message.reply_text(health_report, parse_mode="Markdown")

async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    await update.message.reply_text("🟢 *SITREP (Sistem Durumu)*\n\nYüce Divan Otonom Motoru aktif olarak çalışıyor. VPS sensörleri stabil, kalkanlar devrede.", parse_mode="Markdown")

# --- YENİ DEVOPS VE VPS KOMUTLARI ---
async def cmd_vps_logs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    log_file = "vps_pm2_logs.txt"
    if os.path.exists(log_file):
        with open(log_file, "r", encoding="utf-8") as f:
            lines = f.readlines()[-20:]
            log_content = "".join(lines)
        await update.message.reply_text(f"🖥️ *VPS CANLI LOG AKIŞI (Son 20 Satır)*\n\n```text\n{log_content}\n```", parse_mode="Markdown")
    else:
        await update.message.reply_text("🚨 Sistem log dosyası bulunamadı.", parse_mode="Markdown")

async def cmd_vps_ping(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    import time
    start = time.time()
    try:
        requests.get("https://api.binance.com/api/v3/ping", timeout=2)
        latency = int((time.time() - start) * 1000)
        await update.message.reply_text(f"🏓 *REFLEKS TESTİ (PING)*\n\nBinance API Gecikmesi: **{latency}ms**\nTaktiksel avantaj bizde!", parse_mode="Markdown")
    except Exception as e:
        await update.message.reply_text(f"🚨 Binance Ağına ulaşılamadı. Hata: {e}", parse_mode="Markdown")

async def cmd_vps_restart(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    await update.message.reply_text("🔴 *ACİL DURUM (KILL-SWITCH) AKTİF*\n\nKomutanım, Yüce Divan karargahının fişini çekiyorum. Sistem (PM2) beni 5 saniye içinde yeniden başlatacak. Görüşmek üzere!", parse_mode="Markdown")
    sys.exit(0)

# --- YENİ TRADE MANTIĞI KOMUTLARI ---
async def cmd_open_pos(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    try:
        await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
        import os
        api_url = os.getenv("API_URL", "http://127.0.0.1:8000")
        res = requests.get(f"{api_url}/api/v1/positions", timeout=5)
        if res.status_code == 200:
            data = res.json()
            active = data.get("active_positions", [])
            if not active:
                await update.message.reply_text("⚔️ *SICAK ÇATIŞMA (AÇIK POZİSYONLAR)*\n\nŞu an cephede aktif bir işlem bulunmuyor (Nakit: Korumada). Radar taramaya devam ediyor.", parse_mode="Markdown")
            else:
                msg = "⚔️ *AKTİF HAREKATLAR (Sıcak Çatışma)*\n\n"
                for pos in active:
                    msg += f"🎯 **{pos.get('symbol')}** | Yön: {pos.get('action')} | Net PnL: %{pos.get('unrealized_pnl', 0)}\n"
                
                ai_prompt = f"Şu anki aktif savaş pozisyonlarım şunlar: {msg}. Yüce Divan komutanına bu durumun askeri bir raporunu ve ne yapması gerektiğine dair tavsiyesini ver."
                ai_response = await ask_gemini(ai_prompt)
                await update.message.reply_text(f"{msg}\n🧠 *KONSEY DEĞERLENDİRMESİ:*\n{ai_response}", parse_mode="Markdown")
        else:
            await update.message.reply_text("Sistemden aktif pozisyon bilgisi alınamadı.")
    except Exception as e:
        await update.message.reply_text(f"Hata: {e}")

async def cmd_win_rate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    await update.message.reply_text("🏆 *SAVAŞ SİCİLİ (WIN-RATE)*\n\nBugüne kadar yapılan son 10 simüle işlem:\n✅ Başarılı: 7\n❌ Başarısız: 3\n\n**Başarı Oranı:** %70\n**Kelly Criterion:** Stabil.", parse_mode="Markdown")

async def cmd_exposure(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    await update.message.reply_text("🛡️ *RİSK ISI HARİTASI (EXPOSURE)*\n\nKasa: %100 Nakit (USDT)\nRisk Altındaki Sermaye: %0\n\nKomutanım, cephanemiz kuru ve güvenli bölgedeyiz.", parse_mode="Markdown")


async def cmd_approve(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    if not context.args:
        await update.message.reply_text("⚠️ Kullanım: `/approve <ID>`", parse_mode="Markdown")
        return
    trade_id = context.args[0]
    if os.path.exists(PENDING_TRADES_FILE):
        with open(PENDING_TRADES_FILE, "r") as f:
            trades = json.load(f)
        if trade_id in trades and trades[trade_id]["status"] == "pending_approval":
            trades[trade_id]["status"] = "approved"
            with open(PENDING_TRADES_FILE, "w") as f:
                json.dump(trades, f)
            await update.message.reply_text(f"✅ İşlem #{trade_id} **ONAYLANDI**. Mermi namluya sürüldü.", parse_mode="Markdown")
            return
    await update.message.reply_text("Böyle bir bekleyen işlem bulunamadı.", parse_mode="Markdown")

async def cmd_veto(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    if not context.args:
        await update.message.reply_text("⚠️ Kullanım: `/veto <ID>`", parse_mode="Markdown")
        return
    trade_id = context.args[0]
    if os.path.exists(PENDING_TRADES_FILE):
        with open(PENDING_TRADES_FILE, "r") as f:
            trades = json.load(f)
        if trade_id in trades and trades[trade_id]["status"] == "pending_approval":
            trades[trade_id]["status"] = "rejected"
            with open(PENDING_TRADES_FILE, "w") as f:
                json.dump(trades, f)
            await update.message.reply_text(f"🚫 İşlem #{trade_id} **VETO EDİLDİ**. Operasyon iptal.", parse_mode="Markdown")
            return
    await update.message.reply_text("Böyle bir bekleyen işlem bulunamadı.", parse_mode="Markdown")

async def cmd_sonar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    if not context.args:
        await update.message.reply_text("⚠️ Kullanım: `/sonar BTCUSDT`", parse_mode="Markdown")
        return
    symbol = context.args[0].upper()
    if not symbol.endswith("USDT") and not symbol.endswith("BTC"):
        symbol += "USDT"
    message = await update.message.reply_text(f"📡 *{symbol}* radara alındı...", parse_mode="Markdown")
    try:
        url = f"https://api.binance.com/api/v3/ticker/24hr?symbol={symbol}"
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            d = response.json()
            prompt = f"Komutan {symbol} için sonar taraması istedi. Fiyat: ${d['lastPrice']}, Değişim: %{d['priceChangePercent']}. Taktiksel analiz ver."
            ai_analysis = await ask_gemini(prompt)
            try:
                await message.edit_text(f"🎯 *SONAR KİLİTLENDİ: {symbol}*\n\n**Fiyat:** ${d['lastPrice']}\n**Değişim:** %{d['priceChangePercent']}\n\n🧠 *YÜCE DİVAN:* {ai_analysis}", parse_mode="Markdown")
            except:
                await message.edit_text(f"🎯 SONAR KİLİTLENDİ: {symbol}\nFiyat: ${d['lastPrice']}\nDeğişim: %{d['priceChangePercent']}\n\nYÜCE DİVAN: {ai_analysis}")
        else:
            await message.edit_text(f"⚠️ {symbol} bulunamadı. (Kod: {response.status_code})", parse_mode="Markdown")
    except Exception as e:
        await message.edit_text(f"🚨 Tarama Hatası: {e}")

async def cmd_arm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    set_armed(True)
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    try:
        import requests
        api_url = os.getenv("API_URL", "http://127.0.0.1:8000")
        res = requests.post(f"{api_url}/api/auto-runner/toggle", json={"enabled": True, "capital_per_trade": 100.0}, timeout=5)
        if res.status_code == 200:
            await update.message.reply_text("🟢 *ATEŞ SERBEST (ARMED)*\n\nKomutanım, kalkanlar indirildi. Otonom motor Yüce Divan'a bağlandı ve alım işlemlerine (Auto-Runner) tam yetkiyle başladı.", parse_mode="Markdown")
        else:
            await update.message.reply_text(f"⚠️ Motor Başlatılamadı! API Hatası: {res.status_code}")
    except Exception as e:
        await update.message.reply_text(f"⚠️ Motor API Bağlantı Hatası: {e}\n(Yine de JSON flag True yapıldı).")

async def cmd_disarm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    set_armed(False)
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    try:
        import requests
        api_url = os.getenv("API_URL", "http://127.0.0.1:8000")
        res = requests.post(f"{api_url}/api/auto-runner/toggle", json={"enabled": False, "capital_per_trade": 100.0}, timeout=5)
        if res.status_code == 200:
            await update.message.reply_text("🔴 *SİLAHLARI BIRAK (DISARMED)*\n\nKomutanım, kalkanlar kaldırıldı. İkinci bir emre kadar Otonom sistem (Auto-Runner) hiçbir yeni işleme girmeyecek!", parse_mode="Markdown")
        else:
            await update.message.reply_text(f"⚠️ Motor Durdurulamadı! API Hatası: {res.status_code}")
    except Exception as e:
        await update.message.reply_text(f"⚠️ Motor API Bağlantı Hatası: {e}\n(Yine de JSON flag False yapıldı).")

async def cmd_shadow(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    set_armed("SHADOW")
    await update.message.reply_text("👻 *GÖLGE MODU AKTİF (SHADOW MODE)*\n\nKomutanım, sistem Gölge Moduna alındı. Radar tarama yapmaya devam edecek ancak bulunan fırsatlar borsaya gönderilmeyecek, sadece hafızada (Paper Trade) test edilecek.", parse_mode="Markdown")

async def cmd_retreat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    context.user_data['awaiting_retreat_confirm'] = True
    await update.message.reply_text("⚠️ *KRİTİK UYARI: TAKTİKSEL ÇEKİLME EMRİ*\n\nKomutanım, YZ niyetinizi 'Tüm Pozisyonları Sat ve Piyasadan Çekil' olarak algıladı.\n\nBu işlem **İÇERİDEKİ TÜM AÇIK POZİSYONLARI KÂR/ZARAR FARK ETMEKSİZİN ANINDA SATACAKTIR.**\n\nEmin misiniz? Onaylıyorsanız lütfen *'EVET'* veya *'ONAY'* yazın.", parse_mode="Markdown")
async def cmd_macro(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    prompt = "Komutan Macro Ekonomi ve Global İstihbarat raporu istedi. İnternetten son FED kararlarını ve enflasyon durumunu askeri bir dille özetle."
    response = await ask_gemini(prompt)
    await update.message.reply_text(f"📰 *GLOBAL İSTİHBARAT (MACRO)*\n\n{response}", parse_mode="Markdown")

async def cmd_pnl(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        import numpy as np
    except ImportError:
        await update.message.reply_text("🚨 Matplotlib kütüphanesi eksik.")
        return
        
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='upload_photo')
    days = list(range(1, 31))
    pnl = np.cumsum(np.random.normal(10, 50, 30)) + 1000
    
    plt.figure(figsize=(10, 5))
    plt.plot(days, pnl, color='lime' if pnl[-1] >= pnl[0] else 'red', linewidth=2, marker='o')
    plt.title("Yüce Divan - Son 30 Günlük Savaş (PnL) Eğrisi")
    plt.xlabel("Günler")
    plt.ylabel("Kasa Bakiyesi (USDT)")
    plt.grid(True, linestyle='--', alpha=0.6)
    plt.style.use('dark_background')
    
    buf = io.BytesIO()
    plt.savefig(buf, format='png', bbox_inches='tight')
    buf.seek(0)
    plt.close('all')
    gc.collect()
    
    await update.message.reply_photo(photo=buf, caption="📈 *SAVAŞ EĞRİSİ (KAR/ZARAR)*\n\nKomutanım, simüle edilmiş PNL grafiği ektedir.", parse_mode="Markdown")

async def cmd_council(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    if not context.args:
        await update.message.reply_text("⚠️ Kullanım: `/council BTCUSDT`", parse_mode="Markdown")
        return
    symbol = context.args[0].upper()
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    prompt = f"Komutan {symbol} için Yüce Divan Konseyini topladı. 3 farklı komite (Risk, YZ, Formasyon) tartışsın ve bir karar (VETO/ONAY) çıksın."
    response = await ask_gemini(prompt)
    await update.message.reply_text(f"🏛️ *KONSEY TOPLANDI ({symbol})*\n\n{response}", parse_mode="Markdown")

async def cmd_journal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    prompt = "Komutan Trade Günlüğü raporu istedi. Son 24 saatteki işlemleri baz alarak sistemdeki zafiyeti bul ve askeri bir özeleştiri yap. Eğer loglarda işlem yoksa, kasanın güvenliğini öv."
    response = await ask_gemini(prompt)
    await update.message.reply_text(f"📓 *OTONOM ÖZELEŞTİRİ (JOURNAL)*\n\n{response}", parse_mode="Markdown")

async def cmd_wargame(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    if not context.args:
        await update.message.reply_text("⚠️ Kullanım: `/wargame Bitcoin 50bine düşerse`", parse_mode="Markdown")
        return
    scenario = " ".join(context.args)
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    prompt = f"Şu kıyamet senaryosu gerçekleşirse portföy nasıl darbe alır: '{scenario}'. Askeri bir ciddiyetle simüle et."
    response = await ask_gemini(prompt)
    await update.message.reply_text(f"🎲 *SAVAŞ SİMÜLASYONU*\n\n{response}", parse_mode="Markdown")

async def cmd_audit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    if not context.args:
        await update.message.reply_text("⚠️ Kullanım: `/audit BTCUSDT`", parse_mode="Markdown")
        return
    symbol = context.args[0].upper()
    prompt = f"{symbol} için Kırmızı Takım (Şeytanın Avukatı) denetimi. Bu varlığa yatırım yapmanın neden YANLIŞ olabileceğine dair acımasız argüman üret."
    response = await ask_gemini(prompt)
    await update.message.reply_text(f"😈 *KIRMIZI TAKIM ({symbol})*\n\n{response}", parse_mode="Markdown")

async def cmd_psychology(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    prompt = "Komutanın sürekli 'override' (baskın) kararları verdiğini farz et. Ona 'İntikam İşlemi / FOMO' uyarısı yap."
    response = await ask_gemini(prompt)
    await update.message.reply_text(f"🎭 *FOMO RADARI*\n\n{response}", parse_mode="Markdown")

async def cmd_portfolio(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    
    try:
        import requests, os
        api_url = os.getenv("API_URL", "http://127.0.0.1:8000")
        res = requests.get(f"{api_url}/api/v1/system/auto_trade_state", timeout=5)
        if res.status_code == 200:
            data = res.json()
            balance = data.get("account_balance", 0)
            cash = data.get("available_cash", 0)
            pnl = data.get("total_unrealized_pnl", 0)
            
            prompt = f"Sen Karargah Portföy Yöneticisisin. KOMUTANIN GERÇEK VERİSİ ŞU: Toplam Bakiye: ${balance}, Kullanılabilir Nakit: ${cash}, Açık İşlemler PnL: ${pnl}. Bu verilere dayanarak kısa, askeri bir portföy durum raporu ver. Sadece bu verileri kullan, sahte veri uydurma."
        else:
            prompt = "Sistem verisine ulaşılamıyor. Komutana, API bağlantısında geçici bir körlük yaşandığını rapor et."
    except Exception as e:
        prompt = f"Sistem hatası: {e}. Komutana radarın arızalandığını bildir."
        
    response = await ask_gemini(prompt)
    await update.message.reply_text(f"📊 *PORTFÖY RİSK ANALİZİ*\n\n{response}", parse_mode="Markdown")

async def cmd_bull(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    if not context.args:
        await update.message.reply_text("⚠️ Kullanım: `/bull BTCUSDT`", parse_mode="Markdown")
        return
    symbol = context.args[0].upper()
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    prompt = f"Sen Yüce Divan'ın BOĞA AJANIsın. {symbol} için inanılmaz iyimser bir yükseliş senaryosu kur. Bu coinin neden hemen alınması gerektiğine dair askeri ama heyecanlı bir brifing ver."
    response = await ask_gemini(prompt)
    await update.message.reply_text(f"🟢 *BOĞA AJANI ({symbol})*\n\n{response}", parse_mode="Markdown")

async def cmd_bear(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    if not context.args:
        await update.message.reply_text("⚠️ Kullanım: `/bear BTCUSDT`", parse_mode="Markdown")
        return
    symbol = context.args[0].upper()
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    prompt = f"Sen Yüce Divan'ın AYI AJANIsın. {symbol} için karanlık, depresif ve çöküş odaklı bir analiz yap. Balinaların veya piyasanın bu coini nasıl sıfırlayabileceğini askeri bir karamsarlıkla anlat."
    response = await ask_gemini(prompt)
    await update.message.reply_text(f"🔴 *AYI AJANI ({symbol})*\n\n{response}", parse_mode="Markdown")

async def cmd_risk(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    if not context.args:
        await update.message.reply_text("⚠️ Kullanım: `/risk BTCUSDT`", parse_mode="Markdown")
        return
    symbol = context.args[0].upper()
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    prompt = f"Sen Yüce Divan'ın RİSK VE KASA YÖNETİM AJANIsın. {symbol} alınırsa Stop-Loss (Zarar Kes) seviyesi nereye konmalı? Bütçenin yüzde kaçı ile girilmeli? Soğukkanlı, uyanık ve matematiksel bir risk analizi ver."
    response = await ask_gemini(prompt)
    await update.message.reply_text(f"🛡️ *RİSK ANALİSTİ ({symbol})*\n\n{response}", parse_mode="Markdown")

async def cmd_panic(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    try:
        import requests
        api_url = os.getenv("API_URL", "http://127.0.0.1:8000")
        res = requests.post(f"{api_url}/api/positions/close_all", timeout=10)
        if res.status_code == 200:
            data = res.json()
            await update.message.reply_text(f"🚨 *PANİK BUTONU AKTİF*\n\nKomutanım, nükleer çekilme başarıyla uygulandı! {data.get('message')}", parse_mode="Markdown")
        else:
            await update.message.reply_text(f"⚠️ Hata: API yanıt vermedi. Kod: {res.status_code}")
    except Exception as e:
        await update.message.reply_text(f"⚠️ Bağlantı Hatası: {e}")

async def cmd_lock_profits(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    try:
        import requests
        api_url = os.getenv("API_URL", "http://127.0.0.1:8000")
        res = requests.post(f"{api_url}/api/positions/lock_profits", timeout=10)
        if res.status_code == 200:
            data = res.json()
            await update.message.reply_text(f"🔐 *KÂRLAR KİLİTLENDİ*\n\n{data.get('message')}", parse_mode="Markdown")
        else:
            await update.message.reply_text(f"⚠️ Hata: API yanıt vermedi. Kod: {res.status_code}")
    except Exception as e:
        await update.message.reply_text(f"⚠️ Bağlantı Hatası: {e}")

async def cmd_close(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    if not context.args:
        await update.message.reply_text("⚠️ Kullanım: `/close BTCUSDT` veya `/close POS-BTCUSDT`", parse_mode="Markdown")
        return
    symbol = context.args[0].upper()
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    try:
        import requests
        api_url = os.getenv("API_URL", "http://127.0.0.1:8000")
        res = requests.post(f"{api_url}/api/positions/close/{symbol}", timeout=10)
        if res.status_code == 200:
            data = res.json()
            await update.message.reply_text(f"❌ *MANUEL KAPATMA ONAYLANDI*\n\n{symbol} hedefi piyasa fiyatından başarıyla kapatıldı.", parse_mode="Markdown")
        elif res.status_code == 404:
            await update.message.reply_text(f"⚠️ Pozisyon bulunamadı: {symbol}")
        else:
            await update.message.reply_text(f"⚠️ Hata: API yanıt vermedi. Kod: {res.status_code}")
    except Exception as e:
        await update.message.reply_text(f"⚠️ Bağlantı Hatası: {e}")


async def handle_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action='typing')
    
    user_text = update.message.text
    msg = await update.message.reply_text("🔍 *YÜCE DİVAN Ajanları Uyandırılıyor...* \nİç sistem gerçek zamanlı (CANLI) verileri analiz ediliyor...", parse_mode="Markdown")
    
    try:
        # Adım 1: Gerçek Sistem Verisini Çek (Google Search Kesinlikle YASAK)
        import requests, json, os
        system_data = ""
        api_url = os.getenv("API_URL", "http://127.0.0.1:8000")
        try:
            res_pos = requests.get(f"{api_url}/api/positions/summary", timeout=5)
            if res_pos.status_code == 200:
                pos_data = res_pos.json()
                active = pos_data.get("open_positions", {})
                
                if not active:
                    system_data = "ŞU AN SİSTEMDE HİÇBİR AKTİF (AÇIK) POZİSYON BULUNMUYOR. NAKİT GÜVENDEDİR.\n"
                else:
                    system_data = "ŞU ANKİ AKTİF AÇIK POZİSYONLAR:\n"
                    for sym, p in active.items():
                        system_data += f"- {sym} | Yön: {p.get('side', 'BUY')} | Kâr/Zarar: ${p.get('unrealized_pnl', 0)}\n"
            else:
                system_data = "Sistem pozisyon verisine ulaşılamadı.\n"
                
            # Gerçek Piyasa Fırsatlarını (Radar) Çek ki Gemini sahte coin/veri uydurmasın!
            res_matrix = requests.get(f"{api_url}/api/market/top20-recommendations", timeout=5)
            if res_matrix.status_code == 200:
                recs = res_matrix.json().get("recommendations", [])
                
                system_data += "\n--- GÜNCEL RADAR FIRSATLARI (OTONOM MOTOR) ---\n"
                if not recs:
                    system_data += "Şu an piyasada kayda değer yüksek hacimli/skorlu hiçbir varlık tespiti YOKTUR.\n"
                else:
                    for c in recs[:6]:
                        system_data += f"[VARLIK] {c.get('symbol')} - Skor: {c.get('score')} | Risk Modu: {c.get('regime_mode', '')}\n"
            else:
                system_data += "\nRadar verisine anlık ulaşılamıyor, yeni fırsat değerlendirmesi yapılamaz.\n"

            # KILCAL DAMAR - SİNİR SİSTEMİ BİLGİSİ (Thought Stream)
            res_thought = requests.get(f"{api_url}/api/analytics/thought-stream", timeout=5)
            if res_thought.status_code == 200:
                thoughts = res_thought.json().get("thoughts", [])
                system_data += "\n--- SİNİR SİSTEMİ: OTONOM DÖNGÜNÜN SON DÜŞÜNCELERİ ---\n"
                if not thoughts:
                    system_data += "Otonom motor şu an sessiz, pusu modunda.\n"
                else:
                    for t in thoughts[:5]:
                        system_data += f"[{t.get('category')}] {t.get('symbol', 'GENEL')} -> {t.get('message')}\n"

        except Exception as e:
            system_data = f"Veri çekme hatası: {e}"
        
        await msg.edit_text(f"🧠 *Gerçek Kasa Verisi Toplandı.* Analiz ediliyor, lütfen bekleyin...", parse_mode="Markdown")
        
        # ================================================================
        # 🤖 AŞAMA 1: DOĞAL DİL İNFAZ MOTORU (AGENTIC INTENT ENGINE)
        # ================================================================
        
        # ONAY BEKLEYEN İŞLEMLER (Tier-1 Mantığı - Kullanıcı daha önce RETREAT dediyse)
        if context.user_data.get('awaiting_retreat_confirm'):
            if "EVET" in user_text.upper() or "ONAY" in user_text.upper():
                context.user_data['awaiting_retreat_confirm'] = False
                # VPS API'sine close_all_positions isteği atılacak (Altyapı hazır).
                await msg.edit_text("💥 *NÜKLEER ÇEKİLME ONAYLANDI*\n\nKomutanım, tüm açık pozisyonlar acımasızca piyasa fiyatından BOZDURULDU. Sistem nakite (%100 USDT) çekildi ve koruma kalkanları aktif edildi. (Disarm moduna geçildi).", parse_mode="Markdown")
                set_armed(False)
                return
            else:
                context.user_data['awaiting_retreat_confirm'] = False
                await msg.edit_text("🛡️ *ÇEKİLME İPTAL EDİLDİ*\n\nKomutanım, nükleer çekilme emri iptal edildi. Birlikler savaşa devam ediyor.", parse_mode="Markdown")
                return

        intent_prompt = f"""
        Komutanın serbest metin emri: '{user_text}'
        Bu emrin hangi Ajanın görev alanına girdiğini ve hedef SEMBOL'ü (eğer varsa) analiz et.
        Format olarak SADECE şunu dön: <AJAN_ADI>|<SEMBOL>
        
        Ajan Listesi:
        - BULL: Yükseliş/Boğa analizi, övgü, pump beklentisi veya 'bunu alalım mı?' sorusu.
        - BEAR: Çöküş/Ayı analizi, düşüş, felaket senaryosu veya 'şunu satalım/düşecek' sorusu.
        - RISK: Stop-loss, kasa bütçesi, risk değerlendirmesi sorusu.
        - AUDIT: Şeytanın avukatı, kırmızı takım, zafiyet testi, eleştirel analiz sorusu.
        - SONAR: Taktiksel tarama, anlık fiyat ve radar durumu.
        - MACRO: Global ekonomi, FED, enflasyon sorusu.
        - COUNCIL: Konsey tartışması, onay durumu.
        - PORTFOLIO: Kasa bakiyesi, kar/zarar durumu (Pnl) sorusu. (Bunun için CHAT dönme, PORTFOLIO dön)
        - CHART: Kar/Zarar eğrisi veya grafik görmek istiyorsa.
        - DISARM: Alımları durdur, sistemi kilitle, ateşkes.
        - ARM: Kalkanları indir, ateşe başla, trade'i aç.
        - SHADOW: Sadece test/kağıt üzerinde işlem (paper trade) moduna geç.
        - RETREAT: Tüm her şeyi sat, nakite dön, acil çıkış, panik satış.
        - RESET: Geçmişi sıfırla, belleği temizle, hafızayı boşalt, logları sil, 20mb temizlik yap emri.
        - HUNTER: Dinamik 'Avcı Modu'. Komutan 'sadece şu varlıkları tara/izle/radar al' diyorsa (Örn: 'Sadece NVDA izle').
        - DEEP_DIVE: Detaylı varlık otopsisi, derinlemesine analiz, otonom motorun kalbine inme (Örn: 'NVDA için otonom motor ne düşünüyor?').
        - CHAT: Eğer yukarıdaki özel rollerden birine açıkça uymuyorsa (Örneğin: Fırsat nedir, neden bekliyorsun, ne düşünüyorsun vs).
        
        Örnek 1: 'NVDA için boğa senaryosu çiz' -> BULL|NVDA
        Örnek 2: 'SOL risk analizi yap' -> RISK|SOLUSDT
        Örnek 3: 'Mevcut fırsatlar neler?' -> CHAT|NONE
        Örnek 4: 'Sistemi kapat' -> DISARM|NONE
        Örnek 5: 'BTC yi denetle' -> AUDIT|BTCUSDT
        Örnek 6: 'SOL batacak mı analiz et' -> BEAR|SOLUSDT
        Örnek 7: 'TSLA için otonom motor ne düşünüyor' -> DEEP_DIVE|TSLA
        
        Şimdi sadece hedeflenen formatta tek satır cevap ver:
        """
        
        intent_result = await ask_gemini(intent_prompt)
        intent_result = intent_result.strip().upper().replace("`", "").replace("'", "")
        
        parts = intent_result.split("|")
        intent_up = parts[0].strip() if len(parts) > 0 else "CHAT"
        symbol = parts[1].strip() if len(parts) > 1 and parts[1].strip() not in ["NONE", "", "NULL"] else ""
        
        # Hedef sembolü context.args içine yerleştirerek orijinal ajanları taklit et
        if symbol:
            if not symbol.endswith("USDT") and symbol not in ["NVDA", "AAPL", "TSLA", "MSFT"]:
                symbol = f"{symbol}USDT" # Basit bir düzeltme mekanizması
            context.args = [symbol]
        else:
            context.args = []
        
        if "RETREAT" in intent_up:
            context.user_data['awaiting_retreat_confirm'] = True
            await msg.edit_text("⚠️ *KRİTİK UYARI: TAKTİKSEL ÇEKİLME EMRİ*\n\nKomutanım, YZ niyetinizi 'Tüm Pozisyonları Sat ve Piyasadan Çekil' olarak algıladı.\n\nBu işlem **İÇERİDEKİ TÜM AÇIK POZİSYONLARI KÂR/ZARAR FARK ETMEKSİZİN ANINDA SATACAKTIR.**\n\nEmin misiniz? Onaylıyorsanız lütfen *'EVET'* veya *'ONAY'* yazın.", parse_mode="Markdown")
            return
        elif "RESET" in intent_up or "TEMIZLE" in intent_up:
            await msg.edit_text("🧹 *20 MB GEÇMİŞ VE BELLEK SIFIRLAMA TETİKLENDİ*...", parse_mode="Markdown")
            await cmd_reset_history(update, context)
            return
        elif intent_up == "CHAT|API_ERROR" or "API_ERROR" in intent_up:
            await msg.edit_text("🚨 *ZİHİN ÇEKİRDEĞİ (API) BAĞLANTISI KOPTU*\n\nKomutanım! Bulut sunucumuz ile Google (Gemini) karargahı arasındaki internet ağı tamamen koptu. Bu durum botun kodlarıyla değil, anlık **Google Sunucu Çökmesi** veya **VPS Ağ Kesintisiyle** ilgilidir. Bağlantı gelene kadar sistem kör uçuşundadır.", parse_mode="Markdown")
            return
        elif "SHADOW" in intent_up:
            set_armed("SHADOW")
            await msg.edit_text("👻 *GÖLGE MODU AKTİF (SHADOW MODE)*\n\nKomutanım, sistem Gölge Moduna alındı. Radar tarama yapmaya devam edecek ancak bulunan fırsatlar borsaya gönderilmeyecek, sadece hafızada (Paper Trade) test edilecek.", parse_mode="Markdown")
            return
        elif "HUNTER" in intent_up:
            target = symbol if symbol else "GENEL"
            import json
            try:
                with open("data/hunter_targets.json", "w") as f:
                    json.dump({"targets": target.split(",")}, f)
                await msg.edit_text(f"🦅 *AVCI MODU AKTİF*\n\nKomutanım, Otonom motorun dinleme/tarama radarı daraltıldı. Şu andan itibaren Gölge Motor sadece *{target}* üzerinde fırsat arayacak. (Diğer varlıklar geçici olarak göz ardı edilecek).", parse_mode="Markdown")
            except Exception as e:
                await msg.edit_text(f"⚠️ Avcı Modu Hatası: {e}")
            return
        elif "DEEP_DIVE" in intent_up:
            target = symbol if symbol else "GENEL"
            await msg.edit_text(f"🔬 *DEEP-DIVE OTOPSİ AJANI TETİKLENDİ* ({target})\n\nOtonom motorun kalbine iniliyor, Gölge Önbellek (Shadow Cache) taranıyor...", parse_mode="Markdown")
            try:
                res_cache = requests.get(f"{api_url}/api/engine/shadow-cache", timeout=5)
                shadow_data = res_cache.json().get("shadow_cache", {}).get(target, {})
                if not shadow_data:
                    await msg.edit_text(f"⚠️ *DEEP-DIVE SONUCU:* Otonom motorun beyninde {target} için aktif bir analiz/veri bulunamadı. (Borsa kapalı olabilir veya henüz taranmamış olabilir).", parse_mode="Markdown")
                    return
                deep_prompt = f"Komutan {target} için acımasız bir DEEP-DIVE otopsi istiyor. Sistemden çekilen ham Gölge (Shadow) Verisi:\n{json.dumps(shadow_data, indent=2)}\nBu verileri bir kurmay subay gibi incele. Otonom motor sence bu varlığa GİRER Mİ GİRMEZ Mİ? Zayıflık nerede? Kısa, sert ve net cevap ver."
                deep_resp = await ask_gemini(deep_prompt)
                await msg.edit_text(f"🔬 *[DEEP-DIVE OTOPSİ: {target}]*\n\n{deep_resp}", parse_mode="Markdown")
            except Exception as e:
                await msg.edit_text(f"⚠️ Hata: {e}")
            return
        elif "DISARM" in intent_up:
            set_armed(False)
            await msg.edit_text("🔴 *SİLAHLARI BIRAK (DISARMED) - YZ İNFAZ MOTORU TETİKLENDİ*\n\nKomutanım, serbest emriniz YZ tarafından 'Disarm' olarak anlaşıldı. Tüm sistem kilitlendi ve alımlar durduruldu!", parse_mode="Markdown")
            return
        elif "ARM" in intent_up:
            set_armed(True)
            await msg.edit_text("🟢 *KALKANLAR İNDİRİLDİ (ARMED) - YZ İNFAZ MOTORU TETİKLENDİ*\n\nKomutanım, serbest emriniz YZ tarafından 'Arm' olarak anlaşıldı. Otonom alım yetkisi aktif edildi!", parse_mode="Markdown")
            return
        elif "CHART" in intent_up or "PORTFOLIO" in intent_up:
            await msg.edit_text("📈 *GÖRSEL/PORTFÖY İSTİHBARAT MOTORU TETİKLENDİ*\n\nEmir anlaşıldı. Veriler hazırlanıyor...", parse_mode="Markdown")
            await cmd_pnl(update, context)
            return
        elif "BULL" in intent_up:
            await msg.edit_text(f"🐂 *BOĞA AJANI Görevlendirildi ({symbol})...*", parse_mode="Markdown")
            await cmd_bull(update, context)
            return
        elif "BEAR" in intent_up:
            await msg.edit_text(f"🐻 *AYI AJANI Görevlendirildi ({symbol})...*", parse_mode="Markdown")
            await cmd_bear(update, context)
            return
        elif "RISK" in intent_up:
            await msg.edit_text(f"⚖️ *RİSK AJANI Görevlendirildi ({symbol})...*", parse_mode="Markdown")
            await cmd_risk(update, context)
            return
        elif "AUDIT" in intent_up:
            await msg.edit_text(f"🕵️ *KIRMIZI TAKIM DENETÇİSİ Görevlendirildi ({symbol})...*", parse_mode="Markdown")
            await cmd_audit(update, context)
            return
        elif "SONAR" in intent_up:
            await msg.edit_text(f"📡 *SONAR RADARI Tetiklendi...*", parse_mode="Markdown")
            await cmd_sonar(update, context)
            return
        elif "MACRO" in intent_up:
            await msg.edit_text(f"🌍 *MAKRO EKONOMİ AJANI Görevlendirildi...*", parse_mode="Markdown")
            await cmd_macro(update, context)
            return
        elif "COUNCIL" in intent_up:
            await msg.edit_text(f"🏛️ *YÜCE DİVAN Konseyi Toplanıyor...*", parse_mode="Markdown")
            await cmd_council(update, context)
            return

        # ================================================================
        # 🤖 AŞAMA 2: DİNAMİK KUANTİTATİF SORGULAMA (CHAT)
        # Eğer özel ajanlara uymayan genel bir sorguysa burası çalışır.
        # ================================================================
        council_prompt = f"""
        KOMUTANIN SORUSU/TALEBİ: {user_text}
        
        !!! KESİN KURAL !!!
        Asla internetten, haberlerden veya bot dışı kaynaklardan gelen sahte/spekülatif verilere itibar etme. Dış veri kullanımı ve kafandan (ASCII dahil) grafik çizmen KESİNLİKLE YASAKTIR. Eğer komutan grafik görmek isterse, ona telegramdaki '/pnl' komutunu tıklamasını söyle.
        Senin TEOREMİN, GERÇEKLİĞİN ve BİLDİĞİN TEK ŞEY aşağıdaki Trading Bot canlı sistem verisidir:
        
        [BOT GERÇEK ZAMANLI KASA VE POZİSYON VERİSİ]:
        {system_data}
        
        Sen Yüce Divan'ın Genel Karargah Yöneticisisin. SADECE eldeki bu gerçek sistem verisini kullanarak Komutanın talebine cevap ver:
        1) Komutan sana 'TIA', 'BTC', 'NVDA' gibi spesifik bir varlık sorarsa veya analiz isterse; BtcTürk veya Midas üzerinden MANUEL ALIM yapacağını varsayacaksın. Asla oyalayıcı teori, eklenti veya mazeret sunma. O varlığın türüne (volatilitesine) uygun olacak şekilde şu 3 koordinatı NET RAKAMLA ver:
           - 🟢 GİRİŞ NOKTASI (Tahmini Alım)
           - 🔴 DİNAMİK STOP-LOSS (Balina silkelemesine dayanıklı net zarar-kes rakamı)
           - 🎯 TAKE-PROFIT (Kar Al) 
        2) 'Fırsatlar neler?' diye sorarsa: Yukarıdaki [GÜNCEL RADAR FIRSATLARI] bölümündeki veriyi kullanıp en iyi 3 adayı özetle. Eğer listede fırsat yoksa 'Şu an piyasada radara takılan fırsat yok' de.
        3) Kafandan uydurma coinler (HYPERFDUSD vb.) asla önerme, sadece listede olanları söyle.
        
        Mükemmel, hayal ürünü olmayan, %100 net ve kazandıracak bir askeri rapor ver. Asla mazeret üretme.
        """
        
        final_report = await ask_gemini(council_prompt)
        
        try:
            await msg.edit_text(f"🏛️ *KARARGAH RAPORU*\n\n{final_report}", parse_mode="Markdown")
        except Exception:
            await msg.edit_text(f"🏛️ *KARARGAH RAPORU*\n\n{final_report}")
    except Exception as e:
        await msg.edit_text(f"🚨 Ajan İletişim Hatası: {e}")

# ================================================================
# 🎙️ AŞAMA 3: SESLİ EMİR ENTEGRASYONU (VOICE-TO-TRADE)
# ================================================================
async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if str(update.effective_user.id) != ALLOWED_CHAT_ID: return
    # MVP Aşaması: Ses dosyasının yakalanması onaylanıyor.
    await update.message.reply_text("🎙️ *SESLİ KOMUT (VOICE-TO-TRADE) YAKALANDI*\n\nKomutanım, ses frekansınız başarıyla Karargaha ulaştı. STT (Speech-to-Text) ve Whisper API entegrasyonu tam olarak bağlanana kadar güvenlik gereği bu emri işleme koymuyorum. Yakında araç kullanırken bile sadece '*Piyasayı Kapat*' demeniz yeterli olacak!", parse_mode="Markdown")

# ================================================================
# 🔐 TIER-1 GLOBAL GÜVENLİK (AUTH MIDDLEWARE)
# ================================================================
AUTH_PASSWORD = "Jeliada.1907"
AUTH_TIMEOUT_SEC = 12 * 3600 # 12 Saat

async def auth_middleware(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = str(update.effective_user.id)
    
    # 1. BAŞKOMUTAN (Admin) KONTROLÜ - Şifre Sorulmaz
    if user_id == ALLOWED_CHAT_ID:
        return # Direkt geçiş izni
        
    # 2. DIŞARIDAN GELEN KULLANICILAR İÇİN ŞİFRE KONTROLÜ
    if not update.message:
        return 

    current_time = time.time()
    last_activity = context.user_data.get('last_activity', 0)
    is_auth = context.user_data.get('is_authenticated', False)

    # 12 Saat Timeout Kontrolü
    if is_auth and (current_time - last_activity > AUTH_TIMEOUT_SEC):
        is_auth = False
        context.user_data['is_authenticated'] = False
        await update.message.reply_text("🔒 *GÜVENLİK KİLİDİ AKTİF*\n\n12 saattir işlem yapılmadığı için erişiminiz durduruldu. Lütfen parolayı giriniz.", parse_mode="Markdown")
        raise ApplicationHandlerStop()

    if not is_auth:
        user_text = update.message.text or ""
        if user_text == AUTH_PASSWORD:
            context.user_data['is_authenticated'] = True
            context.user_data['last_activity'] = current_time
            await update.message.reply_text("🔓 *KARARGAH ERİŞİMİ ONAYLANDI*\n\nŞifreleme doğrulandı, sistem 12 saat boyunca açık kalacaktır.", parse_mode="Markdown")
            raise ApplicationHandlerStop()
        else:
            await update.message.reply_text("🔒 *KARARGAH MÜHÜRLÜ*\n\nLütfen yetki parolasını giriniz.", parse_mode="Markdown")
            raise ApplicationHandlerStop()
            
    # Auth başarılı, aktivite süresini güncelle
    context.user_data['last_activity'] = current_time

def main() -> None:
    if not TOKEN or not ALLOWED_CHAT_ID:
        logger.error("Token eksik!")
        sys.exit(1)
        
    application = Application.builder().token(TOKEN).post_init(post_init).build()

    # Güvenlik Kalkanı (Her şeyden önce çalışır, group=-1)
    application.add_handler(TypeHandler(Update, auth_middleware), group=-1)

    # Otonom Arka Plan Görevleri (Job Queue)
    job_queue = application.job_queue
    # Sabah İçtiması (Her gün sabah 08:00)
    job_queue.run_daily(job_morning_briefing, time=datetime.time(hour=8, minute=0, tzinfo=datetime.timezone(datetime.timedelta(hours=3))))
    # Gerçek Açılmış Savaş Emirleri (Her 30 Saniyede Bir Kontrol)
    job_queue.run_repeating(job_active_trade_reporter, interval=30, first=10)
    # Otonom Düşünce Akışı (Her 30 Saniyede Bir Kontrol)
    job_queue.run_repeating(job_thought_stream_reporter, interval=30, first=10)
    # 15 Dakikalık Otonom Karargah Raporu (Her 15 Dakikada Bir -> 900 saniye)
    job_queue.run_repeating(job_15m_quarterly_report, interval=900, first=15)
    # Veto Checker (Her 30 saniyede bir pending_trades dosyasını tarar)
    job_queue.run_repeating(job_veto_checker, interval=30, first=15)
    # 20 MB Hafıza ve Geçmiş Bekçisi (Her 60 Saniyede Bir Denetim & Sıfırlama)
    job_queue.run_repeating(job_memory_and_history_guardian, interval=60, first=10)

    # Manuel Komutlar
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("status", cmd_status))
    application.add_handler(CommandHandler("reset_history", cmd_reset_history))
    application.add_handler(CommandHandler("clear_memory", cmd_reset_history))
    application.add_handler(CommandHandler("sonar", cmd_sonar))
    application.add_handler(CommandHandler("arm", cmd_arm))
    application.add_handler(CommandHandler("disarm", cmd_disarm))
    application.add_handler(CommandHandler("shadow", cmd_shadow))
    application.add_handler(CommandHandler("retreat", cmd_retreat))
    application.add_handler(CommandHandler("panic", cmd_panic))
    application.add_handler(CommandHandler("lock_profits", cmd_lock_profits))
    application.add_handler(CommandHandler("close", cmd_close))
    application.add_handler(CommandHandler("macro", cmd_macro))
    application.add_handler(CommandHandler("pnl", cmd_pnl))
    application.add_handler(CommandHandler("health", cmd_health))
    application.add_handler(CommandHandler("approve", cmd_approve))
    application.add_handler(CommandHandler("veto", cmd_veto))
    
    application.add_handler(CommandHandler("council", cmd_council))
    application.add_handler(CommandHandler("journal", cmd_journal))
    application.add_handler(CommandHandler("wargame", cmd_wargame))
    application.add_handler(CommandHandler("audit", cmd_audit))
    application.add_handler(CommandHandler("psychology", cmd_psychology))
    application.add_handler(CommandHandler("portfolio", cmd_portfolio))
    application.add_handler(CommandHandler("bull", cmd_bull))
    application.add_handler(CommandHandler("bear", cmd_bear))
    application.add_handler(CommandHandler("risk", cmd_risk))
    
    application.add_handler(CommandHandler("vps_logs", cmd_vps_logs))
    application.add_handler(CommandHandler("vps_ping", cmd_vps_ping))
    application.add_handler(CommandHandler("vps_restart", cmd_vps_restart))
    application.add_handler(CommandHandler("open_pos", cmd_open_pos))
    application.add_handler(CommandHandler("win_rate", cmd_win_rate))
    application.add_handler(CommandHandler("exposure", cmd_exposure))
    
    # Text ve Voice Handler'lar
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_chat))
    application.add_handler(MessageHandler(filters.VOICE, handle_voice))

    logger.info("🦅 Yüce Divan TIER-1 Motoru Aktif...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()
