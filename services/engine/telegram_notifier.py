import os
import requests
import logging
import time

logger = logging.getLogger("telegram_notifier")

_telegram_message_cache = {}

_token_warned = False

def send_telegram_alert(message: str, parse_mode: str = "HTML", disable_notification: bool = False):
    """
    Yüce Divan'dan Telegram'a acil istihbarat / İz Sürücü Stop (Trailing Stop) mesajı gönderir.
    """
    global _token_warned
    TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
    TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
    
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        if not _token_warned:
            logger.info("Telegram Bot Token veya Chat ID tanımlı değil, bildirimler sessiz modda.")
            _token_warned = True
        return False
        
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": parse_mode
    }
    if disable_notification:
        payload["disable_notification"] = True   # sessiz bildirim (gece mesajları; altın masası)
    
    try:
        response = requests.post(url, json=payload, timeout=5)
        if response.status_code == 200:
            return True
        else:
            logger.error(f"Telegram mesajı gönderilemedi: {response.text}")
            return False
    except Exception as e:
        logger.error(f"Telegram API Hatası: {str(e)}")
        return False

def send_telegram_photo(photo_path: str, caption: str = "", parse_mode: str = "HTML") -> bool:
    """
    Telegram kanalına görsel (Podyum SS, infografik vb.) ve açıklama metni gönderir.
    Görsel dosyası yoksa veya gönderim başarısız olursa otomatik metin mesajı gönderir.
    """
    TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
    TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
    
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False
        
    if not photo_path or not os.path.exists(photo_path):
        return send_telegram_alert(caption, parse_mode=parse_mode)
        
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
    try:
        with open(photo_path, "rb") as f:
            files = {"photo": f}
            data = {
                "chat_id": TELEGRAM_CHAT_ID,
                "caption": caption[:1024],
                "parse_mode": parse_mode
            }
            resp = requests.post(url, files=files, data=data, timeout=25)
            if resp.status_code == 200:
                return True
            else:
                logger.warning(f"Telegram sendPhoto başarısız ({resp.status_code}): {resp.text}, metin fallback uygulanıyor...")
                return send_telegram_alert(caption, parse_mode=parse_mode)
    except Exception as e:
        logger.error(f"Telegram Photo Gönderim Hatası: {e}")
        return send_telegram_alert(caption, parse_mode=parse_mode)

def send_telegram_alert_throttled(message: str, throttle_key: str, cooldown_sec: int = 3600, parse_mode: str = "HTML"):
    """
    Belirli bir 'throttle_key' için (örneğin 'HACIM_PATLAMASI_ALGO') verilen süre dolmadan
    Telegram'a aynı tip mesajı tekrar atmaz. Spam engeller.
    """
    now = time.time()
    last = _telegram_message_cache.get(throttle_key, 0.0)
    if (now - last) < cooldown_sec:
        # Süre dolmadı, mesajı atma
        return False
        
    # Süre doldu (veya ilk defa), cache'i güncelle ve gönder
    _telegram_message_cache[throttle_key] = now
    return send_telegram_alert(message, parse_mode=parse_mode)
