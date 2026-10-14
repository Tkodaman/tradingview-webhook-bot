"""
Piyasa İstihbaratı Özeti — YALNIZ GERÇEK KAYNAKLAR
==================================================
Admin kuralı: asla fake/sahte veri yok. Eskiden bu modül sabit yazılmış tweet / Bloomberg manşeti / KAP bildirimi /
bilanço tablosu döndürüyordu (uydurma). Artık:

  * Sosyal akış  : services.engine.news_pulse'ın GERÇEK topladığı Reddit / Bluesky / Telegram / X(RSS) kayıtları.
  * Makro akış   : aynı sistemin Fed / BLS / CoinDesk / Cointelegraph / Investing / Yahoo RSS kayıtları.
  * KAP          : resmi, ücretsiz ve kararlı bir API bağlı DEĞİL -> boş liste + status NOT_CONNECTED.
  * Bloomberg    : lisanslı terminal verisi bağlı DEĞİL -> kullanılmaz (makro akış RSS'ten gelir, adı Bloomberg değildir).
  * Bilanço      : bağlı bir kaynak yok -> status NO_DATA.
Veri yoksa boş döner; hiçbir skor/sentez uydurulmaz.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Dict, List

SOCIAL_SOURCE_PREFIXES = ("reddit", "bsky", "bluesky", "tg_", "telegram", "x_")
MAX_AGE_S = 6 * 3600


def _items() -> List[Dict[str, Any]]:
    try:
        from services.engine.news_pulse import news_pulse
        with news_pulse._lock:
            return list(news_pulse.items)
    except Exception:
        return []


def _is_social(source: str) -> bool:
    s = str(source or "").lower()
    return s.startswith(SOCIAL_SOURCE_PREFIXES)


def _fmt(i: Dict[str, Any], now: float) -> Dict[str, Any]:
    return {"source": i.get("source"), "text": i.get("text"), "age_min": round((now - float(i["ts"])) / 60.0, 1),
            "direction": i.get("direction"), "strength": i.get("strength"), "kind": i.get("kind"),
            "symbols": i.get("symbols", [])}


class LLMMarketIntelligenceEngine:
    def __init__(self):
        self.last_update_time = datetime.now(timezone.utc)

    def get_fintwit_social_sentiment(self, symbol: str = "ALL") -> List[Dict[str, Any]]:
        """Gerçek sosyal akış kayıtları (yoksa boş). `sentiment_score` YOK: yön/şiddet ham olarak verilir."""
        now = time.time()
        rows = [i for i in _items() if _is_social(i.get("source")) and now - float(i["ts"]) <= MAX_AGE_S]
        if symbol and symbol != "ALL":
            base = symbol.upper().replace("USDT", "")
            rows = [i for i in rows if symbol.upper() in i.get("symbols", []) or base in i.get("symbols", [])]
        return [_fmt(i, now) for i in sorted(rows, key=lambda x: x["ts"], reverse=True)[:30]]

    def get_macro_feed(self) -> List[Dict[str, Any]]:
        """Resmi/RSS makro ve piyasa manşetleri (Fed, BLS, CoinDesk, Investing, Yahoo...)."""
        now = time.time()
        rows = [i for i in _items() if not _is_social(i.get("source")) and now - float(i["ts"]) <= MAX_AGE_S]
        return [_fmt(i, now) for i in sorted(rows, key=lambda x: x["ts"], reverse=True)[:30]]

    def get_bloomberg_macro_feed(self) -> List[Dict[str, Any]]:
        """Bloomberg HT (Bloomberg'in Türkçe baskısı) GERÇEK RSS kayıtları. Uluslararası Bloomberg RSS kapalıdır;
        yoksa/boşsa boş liste (uydurma manşet yok)."""
        now = time.time()
        rows = [i for i in _items() if i.get("source") == "bloomberght" and now - float(i["ts"]) <= MAX_AGE_S]
        return [dict(_fmt(i, now), title=i.get("title"), link=i.get("link"), label="Bloomberg HT")
                for i in sorted(rows, key=lambda x: x["ts"], reverse=True)[:20]]

    def get_kap_disclosures(self) -> List[Dict[str, Any]]:
        """KAP bildirimlerini haberleştiren GERÇEK medya kayıtları (Google Haber TR). kap.org.tr'nin kendisi değildir
        (kamuya açık/kararlı API yok); kayıtlar `label` ile bunu açıkça belirtir. Yoksa boş liste."""
        now = time.time()
        out = [dict(_fmt(i, now), title=i.get("title"), link=i.get("link"), label="KAP haberleri (Google Haber)")
               for i in _items() if i.get("source") == "google_kap_haberleri" and now - float(i["ts"]) <= MAX_AGE_S]
        try:
            from services.engine.symbol_news import symbol_news
            with symbol_news._lock:
                cache = dict(symbol_news.cache)
            for sym, row in cache.items():
                for it in row["items"]:
                    if it["source"] == "kap_haberleri" and now - it["ts"] <= MAX_AGE_S:
                        out.append({"source": "kap_haberleri", "symbol": sym, "title": it["title"], "link": it["link"],
                                    "age_min": round((now - it["ts"]) / 60.0, 1), "direction": it["direction"],
                                    "strength": it["strength"], "label": "KAP haberleri (Google Haber)"})
        except Exception:
            pass
        return sorted(out, key=lambda x: x["age_min"])[:50]

    def get_financial_earnings_breakdown(self, symbol: str) -> Dict[str, Any]:
        return {"symbol": symbol.upper(), "status": "NO_DATA",
                "message": "Bilanço verisi için bağlı bir gerçek kaynak yok; uydurma tablo üretilmez."}

    def generate_comprehensive_intelligence_summary(self) -> Dict[str, Any]:
        social = self.get_fintwit_social_sentiment("ALL")
        macro = self.get_macro_feed()
        try:
            from services.engine.news_pulse import news_pulse
            health = dict(news_pulse.health)
        except Exception:
            health = {}
        live = [k for k, v in health.items() if isinstance(v, dict) and v.get("ok")]
        return {
            "status": "LIVE" if (social or macro) else "NO_LIVE_DATA",
            "last_sync": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "connected_sources": live,
            "not_connected": ["KAP resmi API (yok; haberleri Google Haber üzerinden)", "Bloomberg uluslararası (lisanslı; Bloomberg HT bağlı)",
                              "Bilanço/Kâr-Zarar"],
            "social_stream": social,
            "macro_stream": macro,
            "kap_disclosures": self.get_kap_disclosures(),
            "bloomberg_ht_stream": self.get_bloomberg_macro_feed(),
            "earnings_reports": [],
            "composite_score": None,          # uydurma bileşik skor yok
        }


llm_market_intelligence = LLMMarketIntelligenceEngine()
