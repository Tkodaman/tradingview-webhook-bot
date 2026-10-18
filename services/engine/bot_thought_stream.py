"""
Bot Dusunce Akisi (Bot Thought Stream)
Fakeout Guard, Stop-Hunt Evader ve Korelasyon Filtresi gibi risk motorlarinin
"neden bekliyorum / neden koruyorum" kararlarini canli bir akis olarak tutar.
Sadece bellek ici, hafif bir ring-buffer'dir; harici bagimlilik veya ag cagrisi yoktur.
"""
from collections import deque
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Any, Dict, List
import time
import uuid

TRT = ZoneInfo("Europe/Istanbul")
MAX_THOUGHTS = 250


class BotThoughtStream:
    def __init__(self):
        self._log: deque = deque(maxlen=MAX_THOUGHTS)
        self._crypto_log: deque = deque(maxlen=MAX_THOUGHTS)
        self._stock_log: deque = deque(maxlen=MAX_THOUGHTS)
        self._last_seen: Dict[str, float] = {}

    def _is_crypto(self, symbol: str) -> bool:
        if not symbol:
            return False
        s = symbol.upper().strip()
        crypto_majors = {"BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "AVAX", "DOGE", "DOT", "LINK", "SUI", "NEAR", "RENDER", "FET", "TIA"}
        if "USDT" in s or "BUSD" in s or "USDC" in s or s.startswith("BINANCE:") or s.startswith("CRYPTO:"):
            return True
        clean = s.replace("BINANCE:", "").replace("CRYPTO:", "").replace("USDT", "").replace("USD", "")
        if clean in crypto_majors:
            return True
        return False

    def add(self, category: str, symbol: str, message: str, level: str = "INFO", blink: bool = False):
        # TOXIC FILTER / SPAM KESİCİ (Kesin Çözüm)
        # LLM veya diğer tarayıcılar tarafından "HYPERFDUSD" gibi stablecoin pariteleri için
        # inatla üretilen spamları tamamen susturur.
        toxic_keywords = ["FDUSD", "USDC", "TUSD", "BUSD", "DAI", "PAXG", "USDTUSD", "HYPER"]
        if symbol and any(toxic in symbol.upper() for toxic in toxic_keywords):
            return # Sessizce yok say
        if message and any(toxic in message.upper() for toxic in toxic_keywords):
            return # Sessizce yok say

        item = {
            "id": str(uuid.uuid4()),
            "timestamp": datetime.now(TRT).strftime("%Y-%m-%d %H:%M:%S"),
            "category": category,
            "symbol": symbol,
            "message": message,
            "level": level,
        }
        if blink:
            item["blink"] = True      # gerçek fırsat işareti (flash impulse / girişe hazır): arayüz kartı yavaşça yanıp söndürür

        self._log.appendleft(item)

        # Kripto ve Hisse kanallarını izole et (NASDAQ seli kriptoyu ASLA boğamaz)
        if self._is_crypto(symbol):
            self._crypto_log.appendleft(item)
        elif symbol and symbol not in ["SİSTEM", "SISTEM", "GLOBAL"]:
            self._stock_log.appendleft(item)
        else:
            # Sistem genel mesajları her iki kanala da yansır
            self._crypto_log.appendleft(item)
            self._stock_log.appendleft(item)

    def add_throttled(
        self, 
        category: str, 
        symbol: str, 
        message: str, 
        level: str = "INFO", 
        cooldown_sec: int = 180,
        category_cooldown_sec: int = 0,
        blink: bool = False
    ):
        """
        Ayni kategori+sembol icin belirtilen sure dolmadan tekrar akisa yazmaz.
        category_cooldown_sec > 0 ise ayni kategorideki TUM semboller icin kuresel frenleme uygular.
        """
        now = time.time()

        # 1. Kategori bazlı küresel frenleme (örn. VCP tüm piyasada 15 dakikada en fazla 1 kez)
        if category_cooldown_sec > 0:
            cat_key = f"__GLOBAL_CAT__:{category}"
            last_cat = self._last_seen.get(cat_key, 0.0)
            if (now - last_cat) < category_cooldown_sec:
                return

        # 2. Sembol bazlı frenleme
        key = f"{category}:{symbol}"
        last = self._last_seen.get(key, 0.0)
        if (now - last) < cooldown_sec:
            return

        self._last_seen[key] = now
        if category_cooldown_sec > 0:
            self._last_seen[f"__GLOBAL_CAT__:{category}"] = now

        self.add(category, symbol, message, level, blink=blink)

    def get_recent(self, limit: int = 60) -> List[Dict[str, Any]]:
        """
        Dengeli akış: Hem en taze kriptolar hem en taze hisseler bir arada sunulur.
        """
        half = max(15, limit // 2)
        cryptos = list(self._crypto_log)[:half]
        stocks = list(self._stock_log)[:half]
        combined = cryptos + stocks
        # Zaman damgasına göre sırala
        combined.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
        return combined[:limit] if combined else list(self._log)[:limit]

    def get_crypto_recent(self, limit: int = 40) -> List[Dict[str, Any]]:
        return list(self._crypto_log)[:limit]

    def get_stock_recent(self, limit: int = 40) -> List[Dict[str, Any]]:
        return list(self._stock_log)[:limit]


bot_thought_stream = BotThoughtStream()
