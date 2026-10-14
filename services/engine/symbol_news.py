"""
SEMBOL BAZLI GERÇEK HABER KÖPRÜSÜ
=================================
Admin: "gerçek haber akışıyla entegre, pay ver, etkileşimli; sahte veri olmasın".

Kaynaklar (hepsi ücretsiz, anahtar gerektirmez, canlı test edilmiştir):
  NASDAQ : Yahoo Finance sembol RSS  +  Google Haber (SYMBOL stock)
  BIST   : Google Haber TR (SYMBOL hisse)  +  Google Haber TR (SYMBOL KAP bildirim)  -> "KAP haberleri" (KAP'ın kendisi değil,
           KAP bildirimlerini haberleştiren medya; kap.org.tr'nin kamuya açık/kararlı bir API'si yoktur)
  CRYPTO : Google Haber (BASE crypto)
Genel akış (Bloomberg HT, AA, CNBC, MarketWatch, Fed, BLS, CoinDesk...) news_pulse.DEFAULT_SOURCES'ta.

Adalet (oransal pay):
  * Haber puanı en fazla [-4, +3] puan (sıralama puanının küçük, SINIRLI payı). Sıralama kapısını (tier) DEĞİŞTİRMEZ.
  * Kanıt şartı: en az 2 bilgilendirici haber VE en az 2 farklı kaynak. Aksi halde 0 puan (haber yok = ceza/ödül yok).
  * Tüm evren dönüşümlü taranır (öncelik: podyum adayları + açık pozisyonlar); taranmamış varlık nötrdür, "taranmadı" diye
    işaretlenir -> haberi olan/olmayan arasında kayırma, yalnız kanıta dayalı küçük düzeltme.
  * Başlıkta ticker/alias geçmeyen Google sonuçları elenir (alakasız haber puan vermez).
"""
from __future__ import annotations

import math
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

from core.logger import logger

UA = "Mozilla/5.0 (compatible; tv-bot-symbolnews/1.0)"
TTL_S = 1800                 # sembol başına yenileme
PRIORITY_TTL_S = 600         # podyum adayları / açık pozisyonlar
MAX_FETCH_PER_CYCLE = 8
MAX_AGE_S = 24 * 3600
HALF_LIFE_S = 3 * 3600
PTS_MIN, PTS_MAX = -4.0, 3.0
MIN_ITEMS, MIN_SOURCES = 2, 2
KEEP_PER_SYMBOL = 20

TR_POS = ["yüklü alım", "al tavsiyesi", "endeks üstü getiri", "güçlü al", "temettü", "geri alım", "rekor", "ihracat sözleşmesi", "yeni iş ilişkisi", "net kâr artış", "kâr artış", "hedef fiyatını yükselt",
          "sipariş aldı", "güçlü bilanço", "bilançosu beklenti", "tavan oldu", "olumlu"]
TR_NEG = ["yüklü satış", "sat tavsiyesi", "endeks altı getiri", "zarar açıkla", "net zarar", "soruşturma", "iflas", "idari para cezası", "ceza aldı", "dava", "iptal", "taban oldu", "işlem yasağı",
          "hedef fiyatını düşür", "satış baskısı", "olumsuz"]


# Fiyat/analist haber başlığı sözlüğü (kelime sınırlı). Yön TAHMİNİDİR (anahtar-kelime); panel bunu belirtir.
EN_POS = re.compile(r"\b(surges?|jumps?|soars?|rall(?:y|ies|ied)|gains?|climbs?|rises?|rose|beats?|upgrad(?:e|es|ed)|raises? (?:price )?target|"
                    r"record|inflows?|wins?|approval|approved|partnership|buyback|outperform|bullish|breakout)\b", re.I)
EN_NEG = re.compile(r"\b(drops?|dropped|falls?|fell|down|slumps?|plunges?|sinks?|tumbles?|sell-?off|downgrad(?:e|es|ed)|cuts? (?:price )?target|"
                    r"misses?|missed|lawsuit|probe|investigation|outflows?|hack(?:ed)?|bearish|warns?|recall|layoffs?|delist(?:s|ed|ing)?)\b", re.I)
TR_UP = re.compile(r"(yüksel|arttı|artış|tavan|rekor|prim yap|güçlen)", re.I)
TR_DN = re.compile(r"(düştü|düşüş|geriledi|değer kaybı|taban|sert satış|zayıfla)", re.I)


def outlet_of(title: str, source: str) -> str:
    """Bağımsızlık ölçüsü yayıncıdır: Google başlıkları '... - Yayıncı' ile biter; Yahoo tek yayıncı sayılır."""
    if source.startswith("yahoo"):
        return "Yahoo Finance"
    if " - " in (title or ""):
        return title.rsplit(" - ", 1)[-1].strip()[:40].lower() or source
    return source


def _norm_key(title: str) -> str:
    return re.sub(r"\W+", "", (title or "").lower())[:100]


def relevant(title: str, ticker: str) -> bool:
    """Başlıkta ticker bağımsız kelime olarak geçmeli (≤3 harf: büyük harf/$ şartı)."""
    t = ticker.upper()
    if len(t) <= 2:
        return False
    flags = 0 if len(t) <= 3 else re.I
    return bool(re.search(rf"(?<![A-Za-z0-9])\$?{re.escape(t)}(?![A-Za-z0-9])", title or "", flags))


def build_queries(symbol: str, market: str) -> List[Dict[str, Any]]:
    s = symbol.upper().replace("BINANCE:", "").replace("CRYPTO:", "")
    g_en = "https://news.google.com/rss/search?q={q}+when:2d&hl=en-US&gl=US&ceid=US:en"
    g_tr = "https://news.google.com/rss/search?q={q}+when:2d&hl=tr&gl=TR&ceid=TR:tr"
    if market == "NASDAQ":
        return [{"source": "yahoo_symbol", "weight": 0.9, "ticker": s, "check": False,
                 "url": f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={quote_plus(s)}&region=US&lang=en-US"},
                {"source": "google_news", "weight": 0.7, "ticker": s, "check": True, "url": g_en.format(q=quote_plus(f"{s} stock"))}]
    if market == "BIST":
        return [{"source": "google_news_tr", "weight": 0.7, "ticker": s, "check": True, "url": g_tr.format(q=quote_plus(f"{s} hisse"))},
                {"source": "kap_haberleri", "weight": 0.8, "ticker": s, "check": True, "url": g_tr.format(q=quote_plus(f"{s} KAP bildirim"))}]
    base = s[:-4] if s.endswith("USDT") else s
    return [{"source": "google_news", "weight": 0.6, "ticker": base, "check": True, "url": g_en.format(q=quote_plus(f"{base} crypto"))}]


def classify_item(text: str) -> Dict[str, Any]:
    """news_pulse.classify + Türkçe sözlük (BIST başlıkları için)."""
    from services.engine.news_pulse import classify
    c = classify(text)
    low = (text or "").lower()
    pos = sum(1 for k in TR_POS if k in low)
    neg = sum(1 for k in TR_NEG if k in low)
    pos += len(EN_POS.findall(text or "")) + len(TR_UP.findall(low))
    neg += len(EN_NEG.findall(text or "")) + len(TR_DN.findall(low))
    if (pos or neg) and c["strength"] == 0.0:
        c["direction"] = round((pos - neg) / (pos + neg), 3)
        c["strength"] = round(min(0.8, 0.30 + 0.15 * (pos + neg)), 3)     # başlık kelimesi: makro kurallardan zayıf
    return c


def score_items(items: List[Dict[str, Any]], now: float) -> Dict[str, Any]:
    """Kanıta dayalı haber puanı. Yetersiz kanıt -> pts=0 (ödül/ceza yok)."""
    fresh = [i for i in items if now - i["ts"] <= MAX_AGE_S]
    informative = [i for i in fresh if abs(i["direction"]) * i["strength"] > 0]
    sources = {i.get("outlet") or i["source"] for i in informative}
    val = sum(i["direction"] * i["strength"] * i["weight"] * (0.5 ** (max(0.0, now - i["ts"]) / HALF_LIFE_S)) for i in informative)
    sc = round(math.tanh(val), 3)
    enough = len(informative) >= MIN_ITEMS and len(sources) >= MIN_SOURCES
    pts = round(max(PTS_MIN, min(PTS_MAX, sc * 4.0)), 2) if enough else 0.0
    return {"score": sc if enough else 0.0, "pts": pts, "n": len(fresh), "n_informative": len(informative),
            "sources": sorted({i.get("outlet") or i["source"] for i in fresh}), "evidence_ok": enough}


class SymbolNews:
    def __init__(self):
        self._lock = threading.RLock()
        self.cache: Dict[str, Dict[str, Any]] = {}          # sym -> {"ts": last_fetch, "items": [...], "market": m}
        self.health: Dict[str, Dict[str, Any]] = {}
        self.http_get: Callable[[str], str] = self._default_get
        self.universe_fn: Optional[Callable[[], List[Tuple[str, str, bool]]]] = None   # [(sym, market, priority)]
        self._rr = 0
        self._pause_until = 0.0

    @staticmethod
    def _default_get(url: str) -> str:
        import requests
        r = requests.get(url, headers={"User-Agent": UA}, timeout=8)
        r.raise_for_status()
        return r.text

    # ------------------------------------------------------------------ çekme
    def fetch_symbol(self, symbol: str, market: str, now: Optional[float] = None) -> int:
        from services.engine.news_pulse import parse_rss
        now = now or time.time()
        found: Dict[str, Dict[str, Any]] = {}
        for q in build_queries(symbol, market):
            h = self.health.setdefault(q["source"], {"ok": 0, "err": 0, "last_error": ""})
            try:
                entries = parse_rss(self.http_get(q["url"]))
                h["ok"] += 1
            except Exception as e:
                h["err"] += 1
                h["last_error"] = f"{type(e).__name__}: {str(e)[:100]}"
                if "429" in h["last_error"] or "503" in h["last_error"]:
                    self._pause_until = now + 600
                continue
            for e in entries:
                title = e.get("title") or ""
                # Alakasız haber puan vermez: ticker başlıkta ya da metinde geçmeli (Yahoo sembol akışı da dahil;
                # o akış genel piyasa manşetleri de taşır -> NVDA'ya UPS/Dell haberi yazılmaz).
                if not title or not relevant(f"{title}. {e.get('text', '')}", q["ticker"]):
                    continue
                ts = e.get("ts") or now
                if now - ts > MAX_AGE_S:
                    continue
                key = _norm_key(title)
                if key in found:
                    continue
                c = classify_item(title)
                found[key] = {"title": title[:200], "link": e.get("link") or "", "source": q["source"], "weight": q["weight"], "ts": ts,
                              "outlet": outlet_of(title, q["source"]),
                              "direction": c["direction"], "strength": c["strength"], "kind": c["kind"]}
        items = sorted(found.values(), key=lambda x: x["ts"], reverse=True)[:KEEP_PER_SYMBOL]
        with self._lock:
            self.cache[symbol.upper()] = {"ts": now, "items": items, "market": market}
        return len(items)

    def due(self, now: float) -> List[Tuple[str, str]]:
        """Bu turda taranacak semboller: önce bayatlamış öncelikliler, sonra evrende dönüşümlü."""
        uni = self.universe_fn() if self.universe_fn else []
        pri = [(s, m) for s, m, p in uni if p and now - self.cache.get(s.upper(), {}).get("ts", 0) > PRIORITY_TTL_S]
        rest = [(s, m) for s, m, p in uni if not p and now - self.cache.get(s.upper(), {}).get("ts", 0) > TTL_S]
        rest.sort(key=lambda sm: self.cache.get(sm[0].upper(), {}).get("ts", 0))        # en eski önce: herkes sıra alır
        return (pri + rest)[:MAX_FETCH_PER_CYCLE]

    def run_once(self, now: Optional[float] = None) -> int:
        now = now or time.time()
        if now < self._pause_until:
            return 0
        n = 0
        for s, m in self.due(now):
            try:
                self.fetch_symbol(s, m, now)
                n += 1
            except Exception as e:
                logger.warning(f"[SYMBOL NEWS] {s} hata: {e}")
        return n

    async def run_loop(self, poll_seconds: int = 45) -> None:
        import asyncio
        logger.info("📰 [SYMBOL NEWS] Sembol bazlı gerçek haber köprüsü başladı.")
        await asyncio.sleep(60)
        while True:
            try:
                await asyncio.get_running_loop().run_in_executor(None, self.run_once)
            except Exception as e:
                logger.error(f"[SYMBOL NEWS] döngü hatası: {e}")
            await asyncio.sleep(poll_seconds)

    # ------------------------------------------------------------------ okuma
    def get(self, symbol: str, now: Optional[float] = None) -> Dict[str, Any]:
        now = now or time.time()
        sym = symbol.upper()
        with self._lock:
            row = self.cache.get(sym)
        if not row:
            return {"symbol": sym, "scanned": False, "items": [], "score": 0.0, "pts": 0.0, "n": 0, "sources": [], "evidence_ok": False}
        out = score_items(row["items"], now)
        out.update({"symbol": sym, "scanned": True, "age_s": round(now - row["ts"]),
                    "items": [dict(i, age_min=round((now - i["ts"]) / 60.0, 1)) for i in row["items"] if now - i["ts"] <= MAX_AGE_S]})
        return out

    def coverage(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = now or time.time()
        uni = self.universe_fn() if self.universe_fn else []
        total = len(uni)
        scanned = sum(1 for s, _, _ in uni if now - self.cache.get(s.upper(), {}).get("ts", 0) <= TTL_S * 2)
        return {"universe": total, "scanned_recent": scanned, "health": self.health}


def _default_universe() -> List[Tuple[str, str, bool]]:
    """rank_bridge'deki tüm varlıklar; podyum adayları ve açık pozisyonlar öncelikli."""
    out: List[Tuple[str, str, bool]] = []
    try:
        from services.engine import rank_bridge
        with rank_bridge._lock:
            rows = list(rank_bridge._state["rows"].values())
        top: Dict[str, int] = {}
        for r in sorted(rows, key=lambda x: x.get("rank_index") or 9999):
            m = str(r.get("market"))
            top[m] = top.get(m, 0) + 1
            out.append((r["symbol"], m, top[m] <= 12))
    except Exception:
        pass
    try:
        from services.market_feed.live_stream import live_trade_manager
        held = {p.symbol.upper() for p in live_trade_manager.positions.values() if getattr(p, "status", "") == "OPEN"}
        out = [(s, m, p or s in held) for s, m, p in out]
    except Exception:
        pass
    return out


symbol_news = SymbolNews()
symbol_news.universe_fn = _default_universe
