"""
HABER NABZI + SOSYAL RADAR + ÖNCÜ GÖSTERGE TRIPWIRE'I  (tamamen ücretsiz kaynaklar)
=================================================================================
Üç iş yapar ve sonucu mevcut kancalara yazar (yeni paralel sistem değil):
  1) Haber/sosyal akışı 1-2 dk'da bir çeker, tekilleştirir, YÖN-bağlamlı sınıflar ("CPI above expectations" = şahin/olumsuz;
     "jobless claims above expectations" = güvercin/olumlu), varlık ve kişi (Powell, Trump, Saylor...) eşler.
     Sonuç -> data/external_signals.json  (Darwin Arena 'external_file' sağlayıcısı bunu zaten okur).
  2) Sert makro haber / "beklenti vs gerçekleşen" başlığı -> MacroEventRadar (sürpriz + savunma merdiveni).
  3) Öncü göstergeler (DXY, ABD 10Y, NQ/ES vadeli, BTC fonlama): haber gelmeden eşzamanlı sert kayma -> tripwire.

Ücretsiz kaynaklar (kaynak başına bağımsız hata yalıtımı, üstel geri çekilme):
  RSS : Fed basın+konuşmalar, BLS son yayınlar, CoinDesk, Cointelegraph, Investing, Yahoo, Reddit (r/CryptoCurrency, r/Bitcoin)
  Bluesky herkese açık akış (handle'lar data/news_sources.json 'bluesky'), Telegram herkese açık kanal önizlemesi
  ('telegram'), isteğe bağlı RSS-köprü şablonu ile X ('x_rss_template', varsayılan KAPALI).
X NOTU: X'in ücretsiz API'si okuma için kullanılamaz; RSS köprüleri (RSSHub/Nitter) kararsızdır. Bu yüzden X zorunlu
değil: aynı kişiler/akışlar Bluesky, Telegram, Reddit ve haber manşetlerinde (isim eşleme) yakalanır.
Hiçbir yerde sahte veri üretilmez: kaynak çekilemezse o kaynak atlanır ve durum raporunda 'hata' görünür.
"""
from __future__ import annotations

import html
import json
import math
import os
import re
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, Callable, Deque, Dict, List, Optional

from core.logger import logger

try:
    import feedparser
except Exception:                      # pragma: no cover - ortamda yoksa RSS atlanır
    feedparser = None

from services.engine.source_scorecard import source_scorecard
from services.engine.macro_event_radar import (KIND_RULES, classify_kind, macro_event_radar,
                                               parse_actual_vs_expected)

UA = "Mozilla/5.0 (compatible; tv-bot-newspulse/1.0)"
LISTING_RE = re.compile(r"\b(will\s+list|will\s+add|will\s+launch|will\s+delist|will\s+remove|new\s+listing)\b", re.I)
HALF_LIFE_S = 3 * 3600
MAX_ITEMS = 600

DEFAULT_SOURCES = [
    # name, kind, url, weight (güvenilirlik), interval_s
    {"name": "fed_press", "kind": "rss", "url": "https://www.federalreserve.gov/feeds/press_all.xml", "weight": 1.5, "interval": 120},
    {"name": "fed_speeches", "kind": "rss", "url": "https://www.federalreserve.gov/feeds/speeches.xml", "weight": 1.5, "interval": 300},
    {"name": "bls_latest", "kind": "rss", "url": "https://www.bls.gov/feed/bls_latest.rss", "weight": 1.5, "interval": 120},
    {"name": "coindesk", "kind": "rss", "url": "https://www.coindesk.com/arc/outboundfeeds/rss/", "weight": 1.0, "interval": 120},
    {"name": "cointelegraph", "kind": "rss", "url": "https://cointelegraph.com/rss", "weight": 0.9, "interval": 120},
    {"name": "investing_macro", "kind": "rss", "url": "https://www.investing.com/rss/news_25.rss", "weight": 1.0, "interval": 120},
    {"name": "yahoo_markets", "kind": "rss", "url": "https://feeds.finance.yahoo.com/rss/2.0/headline?s=^GSPC,^DJI,BTC-USD", "weight": 0.8, "interval": 180},
    # [R9] Gerçek, ücretsiz, canlı test edilmiş ek kaynaklar (Bloomberg HT = Bloomberg'in Türkçe baskısı; uluslararası Bloomberg RSS kapalı)
    {"name": "bloomberght", "kind": "rss", "url": "https://www.bloomberght.com/rss/tum-haberler.xml", "weight": 1.1, "interval": 180},
    {"name": "aa_ekonomi", "kind": "rss", "url": "https://www.aa.com.tr/tr/rss/default?cat=ekonomi", "weight": 1.0, "interval": 180},
    {"name": "cnbc_markets", "kind": "rss", "url": "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=15839069", "weight": 1.0, "interval": 180},
    {"name": "marketwatch", "kind": "rss", "url": "https://feeds.content.dowjones.io/public/rss/mw_topstories", "weight": 0.9, "interval": 180},
    {"name": "google_kap_haberleri", "kind": "rss", "url": "https://news.google.com/rss/search?q=KAP+bildirimi+when:1d&hl=tr&gl=TR&ceid=TR:tr", "weight": 0.8, "interval": 300},
    {"name": "reddit_crypto", "kind": "rss", "url": "https://www.reddit.com/r/CryptoCurrency/.rss", "weight": 0.4, "interval": 300},
    {"name": "reddit_bitcoin", "kind": "rss", "url": "https://www.reddit.com/r/Bitcoin/.rss", "weight": 0.4, "interval": 300},
    # ── 17 Eki 2026 kaynak genişletmesi: HEPSİ VPS'ten canlı doğrulandı (HTTP 200, öğe>0, taze). Doğrulanamayanlar eklenmedi:
    #    CryptoSlate (403), CryptoPanic (410); Reddit veri merkezi IP'sinde 429 verir (8 aboneliğin 7'si) -> yalnız r/wallstreetbets, 15 dk.
    #    Ağırlıklar mütevazı BAŞLANGIÇ değeridir; services/engine/source_scorecard.py kaynak başına ölçülmüş kanıtla (n>=30, saat-kümeli t) ayarlar.
    {"name": "theblock", "kind": "rss", "url": "https://www.theblock.co/rss.xml", "weight": 0.9, "interval": 180},
    {"name": "decrypt", "kind": "rss", "url": "https://decrypt.co/feed", "weight": 0.8, "interval": 180},
    {"name": "bitcoinmag", "kind": "rss", "url": "https://bitcoinmagazine.com/.rss/full/", "weight": 0.7, "interval": 300},
    {"name": "ecb_press", "kind": "rss", "url": "https://www.ecb.europa.eu/rss/press.html", "weight": 1.2, "interval": 600},
    {"name": "sec_press", "kind": "rss", "url": "https://www.sec.gov/news/pressreleases.rss", "weight": 1.0, "interval": 600},
    {"name": "gnews_crypto_etf", "kind": "rss", "url": "https://news.google.com/rss/search?q=crypto+ETF+SEC+when:1d&hl=en-US&gl=US&ceid=US:en", "weight": 0.7, "interval": 300},
    {"name": "gnews_listing", "kind": "rss", "url": "https://news.google.com/rss/search?q=Binance+listing+OR+Coinbase+listing+when:1d&hl=en-US&gl=US&ceid=US:en", "weight": 0.7, "interval": 300},
    {"name": "gnews_nasdaq", "kind": "rss", "url": "https://news.google.com/rss/search?q=Nasdaq+stocks+earnings+when:1d&hl=en-US&gl=US&ceid=US:en", "weight": 0.6, "interval": 300},
    {"name": "gnews_bist", "kind": "rss", "url": "https://news.google.com/rss/search?q=Borsa+Istanbul+BIST+when:1d&hl=tr&gl=TR&ceid=TR:tr", "weight": 0.6, "interval": 300},
    {"name": "gnews_reuters", "kind": "rss", "url": "https://news.google.com/rss/search?q=site:reuters.com+markets+when:1d&hl=en-US&gl=US&ceid=US:en", "weight": 0.9, "interval": 240},
    {"name": "reddit_wsb", "kind": "rss", "url": "https://www.reddit.com/r/wallstreetbets/.rss", "weight": 0.3, "interval": 900},
    # Telegram herkese açık kanallar (kimlik doğrulama yok): Binance resmî duyurular (listeleme/çıkarma), Whale Alert, haber akışları
    {"name": "tg_binance_announcements", "kind": "telegram", "handle": "binance_announcements", "url": "https://t.me/s/binance_announcements", "weight": 1.0, "interval": 120},
    {"name": "tg_whale_alert_io", "kind": "telegram", "handle": "whale_alert_io", "url": "https://t.me/s/whale_alert_io", "weight": 0.5, "interval": 180},
    {"name": "tg_WatcherGuru", "kind": "telegram", "handle": "WatcherGuru", "url": "https://t.me/s/WatcherGuru", "weight": 0.6, "interval": 180},
    {"name": "tg_wublockchainenglish", "kind": "telegram", "handle": "wublockchainenglish", "url": "https://t.me/s/wublockchainenglish", "weight": 0.8, "interval": 180},
    {"name": "tg_TreeNewsFeed", "kind": "telegram", "handle": "TreeNewsFeed", "url": "https://t.me/s/TreeNewsFeed", "weight": 0.5, "interval": 180},
    # Bluesky haber hesapları (herkese açık API)
    {"name": "bsky_bloomberg.com", "kind": "bluesky", "handle": "bloomberg.com", "weight": 0.8, "interval": 180,
     "url": "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed?actor=bloomberg.com&limit=20"},
    {"name": "bsky_reuters.com", "kind": "bluesky", "handle": "reuters.com", "weight": 0.8, "interval": 180,
     "url": "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed?actor=reuters.com&limit=20"},
    {"name": "bsky_wsj.com", "kind": "bluesky", "handle": "wsj.com", "weight": 0.8, "interval": 180,
     "url": "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed?actor=wsj.com&limit=20"},
    {"name": "bsky_financialtimes.com", "kind": "bluesky", "handle": "financialtimes.com", "weight": 0.8, "interval": 180,
     "url": "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed?actor=financialtimes.com&limit=20"},
]

# İsim -> etki ağırlığı (mention + yön sınıflaması). Hesap adı gerekmez; manşet/gönderi metninde geçmesi yeter.
KEY_FIGURES = {
    "powell": 1.0, "jerome powell": 1.0, "waller": 0.7, "lagarde": 0.7, "bessent": 0.7, "yellen": 0.6,
    "trump": 0.8, "elon musk": 0.6, "musk": 0.5, "saylor": 0.6, "cz": 0.4, "changpeng": 0.5,
    "gensler": 0.6, "atkins": 0.5, "buffett": 0.4, "dalio": 0.3, "cathie wood": 0.3,
}

ENTITY_SYMBOLS = {
    "bitcoin": "BTCUSDT", "btc": "BTCUSDT", "ethereum": "ETHUSDT", "ether": "ETHUSDT", "eth": "ETHUSDT",
    "solana": "SOLUSDT", "ripple": "XRPUSDT", "xrp": "XRPUSDT", "dogecoin": "DOGEUSDT", "bnb": "BNBUSDT",
    "cardano": "ADAUSDT", "avalanche": "AVAXUSDT", "chainlink": "LINKUSDT", "near protocol": "NEARUSDT",
    "nvidia": "NVDA", "tesla": "TSLA", "apple": "AAPL", "microsoft": "MSFT", "amazon": "AMZN",
    "türk hava yolları": "THYAO", "thy": "THYAO", "aselsan": "ASELS", "tüpraş": "TUPRS", "bim": "BIMAS", "ereğli": "EREGL",
    "koç holding": "KCHOL", "garanti bbva": "GARAN", "akbank": "AKBNK", "şişecam": "SISE", "pegasus": "PGSUS",
    "alphabet": "GOOGL", "google": "GOOGL", "meta platforms": "META", "amd": "AMD",
}
CRYPTO_WORDS = ("bitcoin", "btc", "crypto", "ethereum", "ether", "altcoin", "stablecoin", "binance", "coinbase", "etf")
MACRO_WORDS = ("fed", "fomc", "powell", "inflation", "cpi", "ppi", "pce", "payroll", "nfp", "jobs report", "treasury",
               "yield", "rate hike", "rate cut", "tariff", "sanction", "war", "recession", "gdp", "dollar", "dxy")

_UP = r"(?:above|higher than|hotter than|stronger than|beat|beats|tops?|exceed(?:s|ed)?|surpass(?:es|ed)?|more than)"
_DOWN = r"(?:below|lower than|cooler than|softer than|weaker than|miss(?:es|ed)?|under|less than|short of)"
_EXPECT = r"(?:expectations?|expected|forecasts?|estimates?|consensus|analysts)"
_RX_UP = re.compile(rf"{_UP}\s+(?:\w+\s+){{0,2}}{_EXPECT}|{_EXPECT}\s+(?:were\s+)?(?:exceeded|beaten)", re.I)
_RX_DOWN = re.compile(rf"{_DOWN}\s+(?:\w+\s+){{0,2}}{_EXPECT}", re.I)

NEG = ["hack", "hacked", "exploit", "drained", "stolen", "sec sues", "sec charges", "lawsuit", "ban ", "bans ",
       "bankrupt", "insolven", "outflow", "liquidat", "crackdown", "delist", "depeg", "tariff", "sanction", "escalat",
       "attack", "default", "plunge", "crash", "selloff", "sell-off", "rate hike", "hawkish", "higher for longer",
       "yaptırım", "savaş", "çöküş", "faiz artışı", "yasak"]
POS = ["etf inflow", "inflows", "approval", "approved", "adoption", "partnership", "lists ", "listing", "buyback",
       "record high", "all-time high", "rate cut", "dovish", "stimulus", "ceasefire", "trade deal", "rally", "surge",
       "faiz indirimi", "teşvik", "anlaşma", "yükseliş"]
HEDGE = ["rumor", "rumour", "denies", "denied", "fake", "unconfirmed", "speculat", "iddia"]


def _strip_html(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def classify(text: str) -> Dict[str, Any]:
    """Yön (-1..+1: risk varlıkları için), şiddet (0..1), konu, kişiler, varlıklar."""
    t = (text or "").lower()
    kind = classify_kind(t)
    macro = kind != "OTHER" or any(w in t for w in MACRO_WORDS)
    direction, strength, why = 0.0, 0.0, []

    up, down = bool(_RX_UP.search(t)), bool(_RX_DOWN.search(t))
    if kind in KIND_RULES and (up != down):
        hawkish_if_above = KIND_RULES[kind][0]
        hawkish = (up and hawkish_if_above) or (down and not hawkish_if_above)
        direction = -1.0 if hawkish else 1.0
        strength = 0.85
        why.append(f"{kind} {'üstünde' if up else 'altında'} -> {'şahin' if hawkish else 'güvercin'}")
    else:
        neg = sum(1 for k in NEG if k in t)
        pos = sum(1 for k in POS if k in t)
        if neg or pos:
            direction = (pos - neg) / (pos + neg)
            strength = min(1.0, 0.35 + 0.2 * (pos + neg))
            why.append(f"kelime +{pos}/-{neg}")
    if any(h in t for h in HEDGE):
        strength *= 0.5
        why.append("belirsiz/dedikodu")

    figs = {n: w for n, w in KEY_FIGURES.items() if re.search(rf"\b{re.escape(n)}\b", t)}
    ents = set()
    for name, sym in ENTITY_SYMBOLS.items():
        if re.search(rf"\b{re.escape(name)}\b", t):
            ents.add(sym)
    for m in re.finditer(r"\$([A-Za-z]{1,6})\b", text or ""):
        ents.add(m.group(1).upper() + ("USDT" if m.group(1).upper() in ("BTC", "ETH", "SOL", "XRP") else ""))
    is_crypto = any(w in t for w in CRYPTO_WORDS)
    return {"direction": round(direction, 3), "strength": round(strength, 3), "kind": kind, "macro": macro,
            "crypto": is_crypto, "figures": figs, "symbols": sorted(ents), "why": why}


# ---------------------------------------------------------------------------------- ayrıştırıcılar
def _parse_date(v: Optional[str]) -> Optional[float]:
    if not v:
        return None
    try:
        from email.utils import parsedate_to_datetime
        d = parsedate_to_datetime(v)
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    except Exception:
        pass
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def parse_rss(text: str) -> List[Dict[str, Any]]:
    """RSS 2.0 / Atom. Önce bağımlılıksız ElementTree; bozuk XML'de (varsa) feedparser'a düşer."""
    import xml.etree.ElementTree as ET
    out: List[Dict[str, Any]] = []
    try:
        root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)

        def local(tag): return tag.rsplit("}", 1)[-1]
        for node in root.iter():
            if local(node.tag) not in ("item", "entry"):
                continue
            f = {local(c.tag): (c.text or "") for c in node}
            link = f.get("link", "")
            if not link:                                     # Atom: <link href="..."/>
                for c in node:
                    if local(c.tag) == "link" and c.get("href"):
                        link = c.get("href")
                        break
            title = _strip_html(f.get("title", ""))
            body = _strip_html(f.get("description") or f.get("summary") or f.get("content") or "")
            out.append({"text": f"{title}. {body}"[:500], "title": title, "link": link,
                        "ts": _parse_date(f.get("pubDate") or f.get("published") or f.get("updated"))})
            if len(out) >= 25:
                break
        return out
    except ET.ParseError:
        pass
    if feedparser is None:
        return []
    for e in feedparser.parse(text).entries[:25]:
        ts = None
        if getattr(e, "published_parsed", None):
            ts = datetime(*e.published_parsed[:6], tzinfo=timezone.utc).timestamp()
        out.append({"text": _strip_html(f"{getattr(e, 'title', '')}. {getattr(e, 'summary', '')}")[:500],
                    "title": getattr(e, "title", ""), "link": getattr(e, "link", ""), "ts": ts})
    return out


def parse_bluesky(text: str, handle: str = "") -> List[Dict[str, Any]]:
    out = []
    for it in (json.loads(text).get("feed") or [])[:25]:
        rec = (it.get("post") or {}).get("record") or {}
        ts = None
        try:
            ts = datetime.fromisoformat(str(rec.get("createdAt")).replace("Z", "+00:00")).timestamp()
        except Exception:
            pass
        if rec.get("text"):
            out.append({"text": rec["text"][:500], "title": rec["text"][:90], "link": f"bsky:{handle}", "ts": ts})
    return out


def parse_telegram(text: str, channel: str = "") -> List[Dict[str, Any]]:
    out = []
    for blk in re.findall(r'<div class="tgme_widget_message_wrap.*?</div>\s*</div>\s*</div>', text, re.S) or [text]:
        m = re.search(r'tgme_widget_message_text[^>]*>(.*?)</div>', blk, re.S)
        if not m:
            continue
        body = _strip_html(m.group(1))
        tm = re.search(r'<time[^>]*datetime="([^"]+)"', blk)
        ts = None
        if tm:
            try:
                ts = datetime.fromisoformat(tm.group(1)).timestamp()
            except Exception:
                pass
        out.append({"text": body[:500], "title": body[:90], "link": f"tg:{channel}", "ts": ts})
    return out[-25:]


# ---------------------------------------------------------------------------------- öncü göstergeler
LEAD_SYMBOLS = {"DXY": "DX-Y.NYB", "US10Y": "^TNX", "NQ": "NQ=F", "ES": "ES=F"}
YAHOO_CHART = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=1d&interval=5m"
BINANCE_FUNDING = "https://fapi.binance.com/fapi/v1/premiumIndex?symbol=BTCUSDT"


def change_over(chart_json: str, minutes: int = 30) -> Optional[Dict[str, float]]:
    """Yahoo chart yanıtından son `minutes` dakikadaki mutlak ve yüzde değişim."""
    try:
        res = json.loads(chart_json)["chart"]["result"][0]
        ts = res["timestamp"]
        close = res["indicators"]["quote"][0]["close"]
        pts = [(t, c) for t, c in zip(ts, close) if c is not None]
        if len(pts) < 3:
            return None
        t_last, c_last = pts[-1]
        ref = next((c for t, c in reversed(pts) if t_last - t >= minutes * 60), pts[0][1])
        return {"abs": c_last - ref, "pct": (c_last / ref - 1.0) * 100.0 if ref else 0.0, "last": c_last}
    except Exception:
        return None


def evaluate_tripwires(snap: Dict[str, Any], cfg: Optional[Dict[str, float]] = None) -> List[Dict[str, Any]]:
    """Saf fonksiyon: öncü gösterge anlık görüntüsünden (level, reason) listesi. Haber gelmeden savunmaya geç."""
    c = {"dxy_up_pct": 0.35, "nq_dn_pct": 0.6, "nq_dn_hard_pct": 1.0, "y10_up": 0.07, "funding": 0.0006}
    c.update(cfg or {})
    dxy, y10, nq, es = (snap.get(k) or {} for k in ("DXY", "US10Y", "NQ", "ES"))
    out = []
    nq_pct = (nq or es).get("pct", 0.0)
    if dxy.get("pct", 0) >= c["dxy_up_pct"] and nq_pct <= -c["nq_dn_pct"]:
        out.append({"level": 1, "reason": f"DXY +{dxy['pct']:.2f}% ve NQ {nq_pct:.2f}% (30dk): dolar güçlenirken teknoloji satılıyor"})
    if y10.get("abs", 0) >= c["y10_up"] and nq_pct <= -c["nq_dn_pct"]:
        out.append({"level": 2, "reason": f"ABD 10Y +{y10['abs']*100:.0f}bp ve NQ {nq_pct:.2f}% (30dk): getiri şoku"})
    if nq_pct <= -c["nq_dn_hard_pct"] and dxy.get("pct", 0) > 0:
        out.append({"level": 2, "reason": f"NQ vadeli {nq_pct:.2f}% sert düşüş + dolar yukarı"})
    fr = snap.get("BTC_FUNDING")
    if fr is not None and fr >= c["funding"] and nq_pct < 0:
        out.append({"level": 1, "reason": f"BTC fonlama {fr*100:.3f}% (kalabalık long) + NQ negatif: tasfiye riski"})
    return out


class NewsPulse:
    def __init__(self, data_dir: Optional[str] = None):
        self._lock = threading.RLock()
        self.data_dir = data_dir or os.path.join(os.getcwd(), "data")
        self.signals_file = os.path.join(self.data_dir, "external_signals.json")
        self.sources_file = os.path.join(self.data_dir, "news_sources.json")
        self.http_get: Callable[[str], str] = self._default_get
        self.known_symbols: Callable[[], set] = lambda: set()
        self.radar = macro_event_radar
        self.items: Deque[Dict[str, Any]] = deque(maxlen=MAX_ITEMS)
        self.seen: set = set()
        self.health: Dict[str, Dict[str, Any]] = {}
        self.flash_by_symbol: Dict[str, Dict[str, Any]] = {}
        self.lead: Dict[str, Any] = {}
        self._next_due: Dict[str, float] = {}
        self._warm: set = set()
        self.sources = self._load_sources()

    @staticmethod
    def _default_get(url: str) -> str:
        import requests
        r = requests.get(url, headers={"User-Agent": UA}, timeout=8)
        r.raise_for_status()
        return r.text

    def _load_sources(self) -> List[Dict[str, Any]]:
        srcs = [dict(s) for s in DEFAULT_SOURCES]
        try:
            if os.path.exists(self.sources_file):
                cfg = json.load(open(self.sources_file, encoding="utf-8"))
                for h in cfg.get("bluesky", []):
                    srcs.append({"name": f"bsky_{h}", "kind": "bluesky", "handle": h, "weight": float(cfg.get("bluesky_weight", 0.8)), "interval": 180,
                                 "url": f"https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed?actor={h}&limit=20"})
                for ch in cfg.get("telegram", []):
                    srcs.append({"name": f"tg_{ch}", "kind": "telegram", "handle": ch, "weight": float(cfg.get("telegram_weight", 0.6)),
                                 "interval": 180, "url": f"https://t.me/s/{ch}"})
                tpl = cfg.get("x_rss_template")           # örn. kendi RSSHub'ın: http://localhost:1200/twitter/user/{handle}
                for h in (cfg.get("x_handles", []) if tpl else []):
                    srcs.append({"name": f"x_{h}", "kind": "rss", "url": tpl.format(handle=h), "weight": 0.8, "interval": 180})
                for extra in cfg.get("extra_rss", []):
                    srcs.append({"name": extra.get("name", extra["url"][:30]), "kind": "rss", "url": extra["url"],
                                 "weight": float(extra.get("weight", 0.7)), "interval": int(extra.get("interval", 180))})
        except Exception as e:
            logger.warning(f"[NEWS PULSE] news_sources.json okunamadı: {e}")
        return srcs

    # ---------------------------------------------------------------- çekme
    def _fetch_source(self, src: Dict[str, Any]) -> List[Dict[str, Any]]:
        raw = self.http_get(src["url"])
        if src["kind"] == "bluesky":
            return parse_bluesky(raw, src.get("handle", ""))
        if src["kind"] == "telegram":
            return parse_telegram(raw, src.get("handle", ""))
        return parse_rss(raw)

    def poll_once(self, now: Optional[float] = None) -> int:
        """Vadesi gelen kaynakları çeker. Bir kaynak çökse diğerleri etkilenmez. Yeni öğe sayısını döner."""
        now = now or time.time()
        added = 0
        for src in self.sources:
            name = src["name"]
            if self._next_due.get(name, 0) > now:
                continue
            h = self.health.setdefault(name, {"ok": 0, "err": 0, "last_error": "", "backoff": 0})
            try:
                entries = self._fetch_source(src)
                h["ok"] += 1
                h["backoff"] = 0
                h["last_ok_ts"] = now
                self._next_due[name] = now + src.get("interval", 180)
                warm = name not in self._warm      # ilk çekim: geçmişi kaydet, flaş/olay tetikleme
                self._warm.add(name)
                added += self._ingest(src, entries, now, warm)
            except Exception as e:
                h["err"] += 1
                h["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
                h["backoff"] = min(1800, max(60, h["backoff"] * 2 or 60))
                self._next_due[name] = now + h["backoff"]
                logger.warning(f"[NEWS PULSE] {name} çekilemedi (atlandı, {h['backoff']}s sonra): {h['last_error']}")
        return added

    def _ingest(self, src: Dict[str, Any], entries: List[Dict[str, Any]], now: float, warm: bool) -> int:
        n = 0
        for e in entries:
            key = re.sub(r"\W+", "", (e["title"] or e["text"]).lower())[:120]
            if not key or key in self.seen:
                continue
            self.seen.add(key)
            if len(self.seen) > 5000:
                self.seen = set(list(self.seen)[-2500:])
            ts = e.get("ts") or now
            if now - ts > 6 * 3600:
                continue
            c = classify(e["text"])
            item = {"ts": ts, "source": src["name"], "weight": src["weight"], "text": e["text"][:200],
                    "title": (e.get("title") or "")[:200], "link": e.get("link") or "", **c}
            with self._lock:
                self.items.append(item)
            n += 1
            fresh = (now - ts) <= 1800 and not warm
            if fresh:
                self._react(item, now)
                self._announcement_alert(item)
            if not warm and (now - ts) <= 900:
                try:
                    source_scorecard.record(item, now)           # kaynak karnesi: 2 sa sonra fiyatla doğrulanır
                except Exception as _sc_err:
                    logger.warning(f"[NEWS PULSE] karne kaydı hata: {_sc_err}")
        return n

    def _announcement_alert(self, item: Dict[str, Any]) -> None:
        """Binance resmî duyuru kanalı: listeleme/çıkarma/vadeli başlangıç duyurusu -> Telegram (bilgi amaçlı; puana ETKİSİZ).
        Kanıt yok: duyuru sonrası getiri henüz ölçülmedi; kaynak karnesi (tg_binance_announcements) bunu ölçecek."""
        if item.get("source") != "tg_binance_announcements" or not LISTING_RE.search(item.get("text") or ""):
            return
        try:
            from services.engine.telegram_notifier import send_telegram_alert_throttled
            import hashlib
            key = "BNB_ANN_" + hashlib.sha1((item.get("text") or "")[:120].encode()).hexdigest()[:10]
            msg = (f"📣 <b>Binance duyurusu</b>" + chr(10) + html.escape((item.get("title") or item.get("text") or "")[:220]) + chr(10)
                   + "<i>Bilgi amaçlıdır; sıralamaya/kapılara etkisi yok.</i>")
            threading.Thread(target=send_telegram_alert_throttled, args=(msg, key, 6 * 3600), daemon=True).start()
        except Exception as e:
            logger.warning(f"[NEWS PULSE] duyuru uyarısı hata: {e}")

    def _react(self, item: Dict[str, Any], now: float) -> None:
        """Taze + güvenilir + sert makro haber -> olay radarı / savunma. Tek kaynak L1, iki bağımsız kaynak L2."""
        try:
            self.radar.ingest_headline(item["text"], now)
        except Exception as e:
            logger.warning(f"[NEWS PULSE] radar ingest hata: {e}")
        if item["macro"] and item["direction"] <= -0.6 and item["strength"] >= 0.7 and item["weight"] >= 0.8:
            window = [i for i in self.items if i["macro"] and i["direction"] <= -0.6 and i["strength"] >= 0.7
                      and now - i["ts"] <= 1200]
            srcs = {i["source"] for i in window}
            lvl = 2 if len(srcs) >= 2 else 1
            self.radar.report_flash(lvl, item["text"][:110], ttl_s=2700, source="haber", now=now)
        for sym in item["symbols"]:
            if item["strength"] >= 0.7 and abs(item["direction"]) >= 0.6:
                self.flash_by_symbol[sym] = {"dir": item["direction"], "until": now + 2700, "text": item["text"][:100]}

    # ---------------------------------------------------------------- toplulaştırma / çıktı
    def aggregate(self, now: Optional[float] = None) -> Dict[str, Dict[str, float]]:
        now = now or time.time()
        known = self.known_symbols() or set()
        per: Dict[str, Dict[str, float]] = {}
        macro_acc, crypto_acc = [], []
        with self._lock:
            items = list(self.items)
        for it in items:
            age = max(0.0, now - it["ts"])
            decay = 0.5 ** (age / HALF_LIFE_S)
            fig_w = max(it["figures"].values()) if it["figures"] else 0.0
            val = it["direction"] * it["strength"] * it["weight"] * source_scorecard.multiplier(it["source"]) * decay * (1.0 + 0.5 * fig_w)
            social = it["source"].startswith(("bsky_", "tg_", "x_", "reddit"))
            field = "social" if social else "news"
            targets = set(it["symbols"])
            if known:
                targets = {s for s in targets if s in known}
            for s in targets:
                row = per.setdefault(s, {})
                row[field] = row.get(field, 0.0) + val
            if it["crypto"]:
                crypto_acc.append(val)
            if it["macro"]:
                macro_acc.append(val)
        out: Dict[str, Any] = {}
        for s, row in per.items():
            out[s] = {k: round(math.tanh(v), 3) for k, v in row.items()}
        if crypto_acc and known:                                  # kripto geneli: BTC/ETH yoksa da piyasa nabzı
            v = round(math.tanh(sum(crypto_acc)), 3)
            for s in known:
                if s.endswith("USDT") and s not in out:
                    out[s] = {"news": round(v * 0.5, 3)}
        out["_macro"] = {"macro": round(math.tanh(sum(macro_acc)), 3)} if macro_acc else {}
        return out

    def write_signals(self, now: Optional[float] = None) -> Dict[str, Any]:
        data = self.aggregate(now)
        os.makedirs(self.data_dir, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.data_dir, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, self.signals_file)
        return data

    def check_for_flash_override(self, symbol: str, now: Optional[float] = None) -> str:
        """council.py'nin çağırdığı kanca: o varlık/piyasa için canlı flaş varsa EXTREME_BULL/BEAR."""
        now = now or time.time()
        sym = (symbol or "").upper().replace("BINANCE:", "")
        f = self.flash_by_symbol.get(sym)
        if f and f["until"] > now:
            return "EXTREME_BULL" if f["dir"] > 0 else "EXTREME_BEAR"
        if self.radar.get_defense(now)["level"] >= 3:
            return "EXTREME_BEAR"
        return "NONE"

    # ---------------------------------------------------------------- öncü göstergeler
    def poll_lead_indicators(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        now = now or time.time()
        snap: Dict[str, Any] = {}
        for key, sym in LEAD_SYMBOLS.items():
            try:
                snap[key] = change_over(self.http_get(YAHOO_CHART.format(sym=sym)), 30)
            except Exception as e:
                self.health.setdefault(f"lead_{key}", {"err": 0})["last_error"] = str(e)[:100]
        try:
            snap["BTC_FUNDING"] = float(json.loads(self.http_get(BINANCE_FUNDING)).get("lastFundingRate"))
        except Exception:
            pass
        self.lead = snap
        trips = evaluate_tripwires({k: v for k, v in snap.items() if v is not None})
        for t in trips:
            self.radar.report_tripwire(t["level"], t["reason"], ttl_s=1800, source="öncü-gösterge", now=now)
        return trips

    # ---------------------------------------------------------------- rapor + döngü
    def status(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = now or time.time()
        with self._lock:
            recent = sorted(self.items, key=lambda i: i["ts"], reverse=True)[:15]
        return {
            "defense": self.radar.get_defense(now),
            "recent": [{"age_min": round((now - i["ts"]) / 60, 1), "source": i["source"], "dir": i["direction"],
                        "strength": i["strength"], "kind": i["kind"], "text": i["text"][:110],
                        "title": i.get("title", ""), "link": i.get("link", "")} for i in recent],
            "lead_indicators": {k: v for k, v in self.lead.items() if v is not None},
            "source_health": self.health,
            "sources_total": len(self.sources),
        }

    async def run_loop(self, poll_seconds: int = 45) -> None:
        import asyncio
        logger.info("📰 [NEWS PULSE] haber nabzı + öncü gösterge döngüsü başladı.")
        last_lead = last_cal = 0.0
        self.radar.http_get = self.http_get
        while True:
            try:
                now = time.time()
                if now - last_cal > 3600:
                    last_cal = now
                    await asyncio.to_thread(self.radar.refresh_calendar)
                await asyncio.to_thread(self.poll_once)
                await asyncio.to_thread(source_scorecard.evaluate)
                for _c in source_scorecard.update_multipliers():
                    logger.info(f"🧠 [KAYNAK KARNESİ] {_c}")
                if now - last_lead > 300:
                    last_lead = now
                    await asyncio.to_thread(self.poll_lead_indicators)
                await asyncio.to_thread(self.write_signals)
                self.radar.get_defense()          # seviye geçişlerini tetikle/logla
            except Exception as e:
                logger.error(f"[NEWS PULSE] döngü hatası: {e}")
            await asyncio.sleep(poll_seconds)


news_pulse = NewsPulse()
