"""
BIST TAM LİSTE YARIŞI — tüm Borsa İstanbul hisseleri tek taramada analiz edilir, yükselmeye en uygun adaylar sıralanır
======================================================================================================================
Neden: eski BIST yarışı yalnız sabit 30 hisseden (BIST30) 20'sini izliyordu; listenin dışındaki fırsatlar hiç görülmüyordu.

Akış (her tur):
  1) TradingView turkey/scan ile BIST'teki TÜM hisseler (~500+) tek istekte, göstergeleriyle çekilir
     (fiyat, değişim, işlem hacmi TL, göreli hacim, RSI(+önceki), MACD/sinyal, ADX, Stoch, EMA20/50, SMA200, ATR,
      Bollinger, haftalık/aylık/3 aylık performans, 52 hf zirvesi, TradingView teknik/MA/osilatör puanları, sektör).
  2) Likidite süzgeci (günlük işlem hacmi >= MIN_TURNOVER_TL, fiyat >= 1 TL) -> sığ/manipülasyona açık kâğıtlar elenir.
  3) Teknik puan (0..100): trend, momentum, hacim, kırılım yakınlığı, TradingView puanı; aşırı ısınma (RSI>75, tavana
     yakın gün, haftalık +%25) CEZA alır -> "yükselmiş olanı" değil "yükselmeye aday olanı" öne alır.
  4) Göreli güç: hissenin günü ve haftası, tüm BIST'in medyanına göre.
  5) Haber puanı: haber nabzındaki (KAP haberleri, BloombergHT, AA, global akış) başlıklar kod/şirket adıyla eşlenir;
     ilk 15 aday için hisseye özel Google Haber taraması da yapılır.
  6) Küresel/makro puan: haber nabzının makro yönü, olay radarı alarmı ve BIST genişliği (yükselen hisse oranı)
     tüm listeye aynı oranda uygulanır (sıralamayı değil, "bugün yükseliş ortamı var mı" güvenini değiştirir).
  7) LLM hakemi (isteğe bağlı, saatte en fazla 1, günde en fazla 10 çağrı): ilk 15 aday kanıt kartıyla modele verilir,
     model her adaya -5..+5 düzeltme ve kısa gerekçe döner. Model yoksa / hata verirse düzeltme 0 (sistem bozulmaz).
  8) Çıktı: data/bist_race.json (sıralı liste + gerekçe). İlk RACE_FEED_N aday canlı tick listesine eklenir; mevcut Darwin
     arenası onları da yarıştırır. BIST'te gerçek emir YOKTUR (order_router: yalnız simülasyon) -> risk yok.
  9) Dürüst ölçüm: her turun ilk 10'u data/bist_race_log.jsonl'a yazılır; ertesi işlem günü fiyatıyla BIST medyanına göre
     getirileri hesaplanır (data/bist_race_eval.json). Puanın işe yarayıp yaramadığı buradan okunur.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("bist_full_race")

SCAN_URL = "https://scanner.tradingview.com/turkey/scan"
COLUMNS = [
    "name", "description", "close", "change", "volume", "Value.Traded", "relative_volume_10d_calc",
    "market_cap_basic", "RSI", "RSI[1]", "MACD.macd", "MACD.signal", "ADX", "Stoch.K",
    "Recommend.All", "Recommend.MA", "Recommend.Other", "EMA20", "EMA50", "SMA200", "ATR",
    "BB.upper", "BB.lower", "Perf.W", "Perf.1M", "Perf.3M", "price_52_week_high", "sector",
]
MIN_TURNOVER_TL = 20_000_000.0     # günlük işlem hacmi alt sınırı (TL)
MIN_PRICE_TL = 1.0
TOP_N = 40                         # dosyaya yazılan sıralı aday sayısı
RACE_FEED_N = 20                   # canlı tick listesine (arena) eklenen aday sayısı
NEWS_TOP_N = 15                    # hisseye özel haber taraması yapılan aday sayısı
LLM_TOP_N = 15
LLM_MIN_GAP_S = 3600
LLM_MAX_PER_DAY = 10
FRESH_S = 2 * 3600                 # bist_race.json bu süreden eskiyse besleme yapılmaz
NEWS_HALF_LIFE_S = 6 * 3600
GNEWS = "https://news.google.com/rss/search?q={q}+when:2d&hl=tr&gl=TR&ceid=TR:tr"
TRT = timezone(timedelta(hours=3))


def _f(v: Any, d: Optional[float] = None) -> Optional[float]:
    try:
        if v is None:
            return d
        x = float(v)
        return x if math.isfinite(x) else d
    except (TypeError, ValueError):
        return d


def _clip(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def scan_payload() -> Dict[str, Any]:
    return {
        "filter": [
            {"left": "exchange", "operation": "equal", "right": "BIST"},
            {"left": "type", "operation": "in_range", "right": ["stock", "dr"]},
        ],
        "markets": ["turkey"],
        "symbols": {"query": {"types": []}, "tickers": []},
        "options": {"lang": "tr"},
        "columns": COLUMNS,
        "sort": {"sortBy": "Value.Traded", "sortOrder": "desc"},
        "range": [0, 1000],
    }


def parse_rows(data: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = []
    for it in data or []:
        d = it.get("d") or []
        if len(d) < len(COLUMNS):
            continue
        r = dict(zip(COLUMNS, d))
        r["ticker"] = str(it.get("s") or "")
        r["code"] = str(r.get("name") or r["ticker"].split(":")[-1]).upper()
        if not r["code"]:
            continue
        rows.append(r)
    return rows


def liquid(r: Dict[str, Any], min_turnover: float = MIN_TURNOVER_TL) -> bool:
    px, vt = _f(r.get("close")), _f(r.get("Value.Traded"))
    return px is not None and px >= MIN_PRICE_TL and vt is not None and vt >= min_turnover


def tech_score(r: Dict[str, Any]) -> Dict[str, Any]:
    """0..100 teknik puan + parça dökümü. Eksik gösterge o parçayı nötr bırakır (uydurma değer yok)."""
    px = _f(r.get("close"), 0.0) or 0.0
    parts: Dict[str, float] = {}
    why: List[str] = []
    # --- trend (0..25)
    e20, e50, s200 = _f(r.get("EMA20")), _f(r.get("EMA50")), _f(r.get("SMA200"))
    t = 0.0
    if e20 and px > e20:
        t += 7
    if e20 and e50 and e20 > e50:
        t += 7
    if s200 and px > s200:
        t += 6
    adx = _f(r.get("ADX"))
    macd, sig = _f(r.get("MACD.macd")), _f(r.get("MACD.signal"))
    if adx is not None and adx >= 20 and macd is not None and sig is not None and macd > sig:
        t += 5
    parts["trend"] = t
    if t >= 20:
        why.append("güçlü trend")
    # --- momentum (0..20)
    rsi, rsi1 = _f(r.get("RSI")), _f(r.get("RSI[1]"))
    m = 0.0
    if rsi is not None:
        if 50 <= rsi <= 68:
            m += 9
        elif 45 <= rsi < 50 or 68 < rsi <= 72:
            m += 4
    if rsi is not None and rsi1 is not None and rsi > rsi1:
        m += 4
    if macd is not None and sig is not None and macd > sig:
        m += 4
    stk = _f(r.get("Stoch.K"))
    if stk is not None and 40 <= stk <= 85:
        m += 3
    parts["momentum"] = m
    # --- hacim (0..20)
    rv = _f(r.get("relative_volume_10d_calc"))
    v = 0.0
    if rv is not None:
        if 1.3 <= rv <= 4.0:
            v += 14
            why.append(f"hacim {rv:.1f}x")
        elif 1.0 <= rv < 1.3:
            v += 7
        elif rv > 4.0:
            v += 8          # çok aşırı hacim: haber/manipülasyon riski, tam puan yok
    vt = _f(r.get("Value.Traded"), 0.0) or 0.0
    v += _clip(math.log10(max(vt, 1.0)) - 7.3, 0.0, 1.0) * 6     # 20M TL -> 0, 200M TL+ -> 6
    parts["volume"] = v
    # --- kırılım yakınlığı (0..15)
    k = 0.0
    hi52 = _f(r.get("price_52_week_high"))
    if hi52 and px > 0:
        gap = (hi52 - px) / hi52 * 100
        if 0 <= gap <= 3:
            k += 9
            why.append("52 hf zirvesine yakın")
        elif gap <= 8:
            k += 6
        elif gap <= 15:
            k += 3
    bu, bl = _f(r.get("BB.upper")), _f(r.get("BB.lower"))
    if bu and bl and bu > bl:
        pos = (px - bl) / (bu - bl)
        if 0.55 <= pos <= 0.95:
            k += 6
        elif 0.95 < pos <= 1.05:
            k += 3
    parts["breakout"] = k
    # --- TradingView puanı (0..10)
    ra = _f(r.get("Recommend.All"))
    parts["tv_rating"] = _clip(((ra if ra is not None else 0.0) + 1) / 2 * 10, 0, 10)
    # --- aşırı ısınma cezası
    pen = 0.0
    chg = _f(r.get("change"), 0.0) or 0.0
    pw = _f(r.get("Perf.W"), 0.0) or 0.0
    if rsi is not None and rsi > 75:
        pen += (rsi - 75) * 1.2
        why.append("RSI aşırı alım")
    if chg >= 8.5:
        pen += 10          # tavana yakın: girişte tavan kilidi / ertesi gün geri verme riski
        why.append("tavana yakın")
    elif chg >= 6:
        pen += 4
    if pw > 25:
        pen += min(12.0, (pw - 25) * 0.5)
        why.append("haftalık aşırı yükseliş")
    parts["penalty"] = -pen
    total = _clip(sum(parts.values()), 0.0, 100.0)
    return {"score": round(total, 2), "parts": {k_: round(v_, 2) for k_, v_ in parts.items()}, "why": why}


def _median(xs: List[float]) -> float:
    s = sorted(xs)
    if not s:
        return 0.0
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def breadth(rows: List[Dict[str, Any]]) -> Dict[str, float]:
    ch = [x for x in (_f(r.get("change")) for r in rows) if x is not None]
    pw = [x for x in (_f(r.get("Perf.W")) for r in rows) if x is not None]
    up = sum(1 for x in ch if x > 0)
    return {"n": len(ch), "up_ratio": round(up / len(ch), 3) if ch else 0.5,
            "med_change": round(_median(ch), 3), "med_week": round(_median(pw), 3)}


def rel_strength(r: Dict[str, Any], b: Dict[str, float]) -> float:
    """-5..+10: günün ve haftanın BIST medyanına göre farkı (aşırı farka tavan)."""
    d = (_f(r.get("change"), 0.0) or 0.0) - b.get("med_change", 0.0)
    w = (_f(r.get("Perf.W"), 0.0) or 0.0) - b.get("med_week", 0.0)
    return round(_clip(d * 0.8, -3, 4) + _clip(w * 0.3, -2, 6), 2)


def _name_keys(r: Dict[str, Any]) -> List[str]:
    keys = [r["code"].lower()]
    desc = str(r.get("description") or "").lower()
    first = re.split(r"[\s.,]+", desc)[0] if desc else ""
    generic = {"turkiye", "türkiye", "turk", "türk", "anadolu", "is", "iş", "bank", "global", "yatirim", "yatırım"}
    if len(first) >= 4 and first not in generic:
        keys.append(first)
    return keys


def news_score(r: Dict[str, Any], items: List[Dict[str, Any]], now: float) -> Dict[str, Any]:
    """-10..+10. Başlıkta kod ya da şirket adının ilk kelimesi geçen haberler; yön*şiddet*kaynak ağırlığı*tazelik."""
    keys = _name_keys(r)
    acc, n, heads = 0.0, 0, []
    for it in items:
        txt = f"{it.get('title') or ''} {it.get('text') or ''}".lower()
        if not any(re.search(rf"\b{re.escape(k)}\b", txt) for k in keys):
            continue
        age = max(0.0, now - _f(it.get("ts"), now))
        decay = 0.5 ** (age / NEWS_HALF_LIFE_S)
        acc += (_f(it.get("direction"), 0.0) or 0.0) * (_f(it.get("strength"), 0.0) or 0.0) * (_f(it.get("weight"), 1.0) or 1.0) * decay
        n += 1
        if len(heads) < 3:
            heads.append((it.get("title") or it.get("text") or "")[:120])
    return {"score": round(math.tanh(acc) * 10, 2), "n": n, "heads": heads}


def macro_score(macro_dir: float, radar_level: int, b: Dict[str, float]) -> Dict[str, Any]:
    """-10..+10, tüm listeye ortak: küresel haber yönü + olay radarı + BIST genişliği."""
    s = _clip(macro_dir, -1, 1) * 4 - 3 * max(0, radar_level) + (b.get("up_ratio", 0.5) - 0.5) * 12
    s = _clip(s, -10, 10)
    label = "YÜKSELİŞE UYGUN" if s >= 3 else ("TEMKİNLİ" if s <= -3 else "NÖTR")
    return {"score": round(s, 2), "label": label}


def parse_llm_adjust(text: str, allowed: List[str]) -> Dict[str, Dict[str, Any]]:
    """Model çıktısından {"KOD": {"adj": -5..5, "why": "..."}}. JSON dışı metin/ bilinmeyen kod / aralık dışı -> atılır."""
    if not text:
        return {}
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
    except Exception:
        return {}
    out = {}
    ok = {a.upper() for a in allowed}
    for k, v in (data.items() if isinstance(data, dict) else []):
        code = str(k).upper()
        if code not in ok:
            continue
        adj = _f(v.get("adj") if isinstance(v, dict) else v)
        if adj is None:
            continue
        why = str(v.get("why") or "")[:140] if isinstance(v, dict) else ""
        out[code] = {"adj": round(_clip(adj, -5, 5), 2), "why": why}
    return out


def combine(rows: List[Dict[str, Any]], items: List[Dict[str, Any]], macro_dir: float, radar_level: int,
            now: float, llm_adj: Optional[Dict[str, Dict[str, Any]]] = None,
            extra_news: Optional[Dict[str, List[Dict[str, Any]]]] = None) -> Dict[str, Any]:
    liq = [r for r in rows if liquid(r)]
    b = breadth(liq or rows)
    mac = macro_score(macro_dir, radar_level, b)
    llm_adj = llm_adj or {}
    extra_news = extra_news or {}
    out = []
    for r in liq:
        t = tech_score(r)
        rs = rel_strength(r, b)
        nw = news_score(r, items + extra_news.get(r["code"], []), now)
        la = llm_adj.get(r["code"], {})
        total = t["score"] + rs + nw["score"] + mac["score"] * 0.5 + (la.get("adj") or 0.0)
        out.append({
            "code": r["code"], "ticker": r["ticker"], "name": str(r.get("description") or "")[:60],
            "sector": r.get("sector"), "close": _f(r.get("close")), "change": _f(r.get("change")),
            "turnover_m": round((_f(r.get("Value.Traded"), 0.0) or 0.0) / 1e6, 1),
            "rsi": _f(r.get("RSI")), "rel_vol": _f(r.get("relative_volume_10d_calc")),
            "perf_w": _f(r.get("Perf.W")), "atr": _f(r.get("ATR")),
            "score": round(total, 2), "tech": t["score"], "tech_parts": t["parts"], "rs": rs,
            "news": nw["score"], "news_n": nw["n"], "news_heads": nw["heads"],
            "llm_adj": la.get("adj", 0.0), "llm_why": la.get("why", ""), "why": t["why"],
        })
    out.sort(key=lambda x: (-x["score"], -(x["turnover_m"] or 0)))
    for i, x in enumerate(out, 1):
        x["rank"] = i
    return {"ts": now, "universe": len(rows), "liquid": len(liq), "breadth": b, "macro": mac, "list": out}


# ------------------------------------------------------------------------------------------ ölçüm
def evaluate_log(log_rows: List[Dict[str, Any]], prices: Dict[str, float], now: float, min_age_s: float = 18 * 3600, max_age_s: float = 5 * 86400) -> Dict[str, Any]:
    """Geçmiş turların ilk 10'unun bugünkü fiyata göre getirisi; kıyas: aynı andan bu yana tüm likit BIST'in medyan getirisi
    (kayıttaki 'univ' fiyat listesi). edge > 0 ve hit > 0.5 kalıcıysa puan işe yarıyor demektir."""
    res = []
    for snap in log_rows:
        age = now - _f(snap.get("ts"), now)
        if age < min_age_s or age > max_age_s:
            continue
        univ = snap.get("univ") or {}
        u_rets = [(prices[c] / p - 1) * 100 for c, p in univ.items() if c in prices and p]
        if not u_rets:
            continue
        med = _median(u_rets)
        picks = [(prices[p["code"]] / p["close"] - 1) * 100 for p in snap.get("top", []) if p.get("code") in prices and p.get("close")]
        if not picks:
            continue
        avg = sum(picks) / len(picks)
        res.append({"ts": snap["ts"], "top_avg": round(avg, 3), "univ_med": round(med, 3), "edge": round(avg - med, 3),
                    "hit": round(sum(1 for x in picks if x > med) / len(picks), 3)})
    if not res:
        return {"n": 0, "note": "henüz ölçülecek kadar eski tur yok (en az 1 işlem günü gerekir)"}
    return {"n": len(res), "avg_edge": round(sum(x["edge"] for x in res) / len(res), 3),
            "avg_hit": round(sum(x["hit"] for x in res) / len(res), 3), "last": res[-10:]}


# ------------------------------------------------------------------------------------------ servis
class BistFullRace:
    def __init__(self, data_dir: Optional[str] = None):
        self.data_dir = data_dir or os.path.join(os.getcwd(), "data")
        self.out_file = os.path.join(self.data_dir, "bist_race.json")
        self.log_file = os.path.join(self.data_dir, "bist_race_log.jsonl")
        self.eval_file = os.path.join(self.data_dir, "bist_race_eval.json")
        self._lock = threading.RLock()
        self.post: Callable[[str, Dict[str, Any]], Dict[str, Any]] = self._default_post
        self.get: Callable[[str], str] = self._default_get
        self.llm: Optional[Callable[[List[Dict[str, str]], int], str]] = None
        self.last: Dict[str, Any] = {}
        self._llm_ts = float("-inf")
        self._llm_day = ""
        self._llm_calls = 0
        self._llm_cache: Dict[str, Dict[str, Any]] = {}
        self._news_cache: Dict[str, Any] = {"ts": 0.0, "by": {}}

    @staticmethod
    def _default_post(url: str, body: Dict[str, Any]) -> Dict[str, Any]:
        import requests
        r = requests.post(url, json=body, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        return r.json()

    @staticmethod
    def _default_get(url: str) -> str:
        import requests
        r = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        return r.text

    # -- girdiler
    def _news_inputs(self):
        try:
            from services.engine.news_pulse import news_pulse
            with news_pulse._lock:
                items = list(news_pulse.items)
            macro = (news_pulse.aggregate().get("_macro") or {}).get("macro", 0.0)
        except Exception:
            items, macro = [], 0.0
        lvl = 0
        try:
            from services.engine.macro_event_radar import macro_event_radar as radar
            lvl = int(_f((radar.get_defense() or {}).get("level"), 0) or 0)
        except Exception:
            lvl = 0
        return items, float(macro or 0.0), lvl

    def _symbol_news(self, codes: List[Dict[str, Any]], now: float) -> Dict[str, List[Dict[str, Any]]]:
        """İlk adaylar için hisseye özel Google Haber (30 dk önbellek)."""
        if now - self._news_cache["ts"] < 1800 and self._news_cache["by"]:
            return self._news_cache["by"]
        by: Dict[str, List[Dict[str, Any]]] = {}
        try:
            from services.engine.news_pulse import parse_rss, classify
        except Exception:
            return by
        for x in codes[:NEWS_TOP_N]:
            try:
                q = f"{x['code']}+hisse"
                entries = parse_rss(self.get(GNEWS.format(q=q)))[:10]
                rows = []
                for e in entries:
                    c = classify(e.get("text") or e.get("title") or "")
                    rows.append({"ts": e.get("ts") or now, "title": e.get("title") or "", "text": e.get("text") or "",
                                 "weight": 0.7, "direction": c["direction"], "strength": c["strength"]})
                by[x["code"]] = rows
            except Exception as e:
                logger.debug(f"[BIST RACE] {x['code']} haber hata: {e}")
        self._news_cache = {"ts": now, "by": by}
        return by

    def _llm_review(self, top: List[Dict[str, Any]], mac: Dict[str, Any], now: float) -> Dict[str, Dict[str, Any]]:
        day = datetime.fromtimestamp(now, TRT).strftime("%Y-%m-%d")
        if day != self._llm_day:
            self._llm_day, self._llm_calls = day, 0
        if now - self._llm_ts < LLM_MIN_GAP_S or self._llm_calls >= LLM_MAX_PER_DAY:
            return self._llm_cache
        fn = self.llm
        if fn is None:
            try:
                from services.ai.llm_gateway import llm_chat, with_evidence_rule
                fn = lambda msgs, mt: llm_chat(msgs, max_tokens=mt)  # noqa: E731
                sysp = with_evidence_rule("Sen Borsa İstanbul için kısa vadeli (1-5 gün) aday değerlendiren temkinli bir analistsin.")
            except Exception:
                return self._llm_cache
        else:
            sysp = "test"
        cards = []
        for x in top[:LLM_TOP_N]:
            cards.append(f"{x['code']} ({x['name']}, {x['sector']}): puan {x['score']}, teknik {x['tech']}, değişim %{x['change']}, "
                         f"hafta %{x['perf_w']}, RSI {x['rsi']}, göreli hacim {x['rel_vol']}, ciro {x['turnover_m']}M TL, "
                         f"haber puanı {x['news']} ({x['news_n']} haber) {' | '.join(x['news_heads'][:2])}")
        user = ("Piyasa ortamı: " + mac["label"] + f" (makro puan {mac['score']}).\nAdaylar:\n" + "\n".join(cards) +
                "\n\nHer aday için yalnız bu kartlardaki bilgiye dayanarak -5..+5 arası düzeltme ver (haber riski, aşırı ısınma, "
                "sektör/küresel uyum). YALNIZ JSON döndür: {\"KOD\": {\"adj\": sayı, \"why\": \"kısa gerekçe\"}}")
        self._llm_ts = now
        self._llm_calls += 1
        try:
            txt = fn([{"role": "system", "content": sysp}, {"role": "user", "content": user}], 1200)
            adj = parse_llm_adjust(txt, [x["code"] for x in top[:LLM_TOP_N]])
            if adj:
                self._llm_cache = adj
        except Exception as e:
            logger.warning(f"[BIST RACE] LLM hakem hata: {e}")
        return self._llm_cache

    # -- tur
    def run_once(self, now: Optional[float] = None, use_llm: bool = True) -> Dict[str, Any]:
        now = now or time.time()
        data = self.post(SCAN_URL, scan_payload())
        rows = parse_rows((data or {}).get("data") or [])
        if not rows:
            raise RuntimeError("tarama boş döndü")
        items, macro_dir, lvl = self._news_inputs()
        first = combine(rows, items, macro_dir, lvl, now)
        extra = self._symbol_news(first["list"], now)
        second = combine(rows, items, macro_dir, lvl, now, extra_news=extra)
        llm_adj = self._llm_review(second["list"], second["macro"], now) if use_llm else {}
        final = combine(rows, items, macro_dir, lvl, now, llm_adj=llm_adj, extra_news=extra)
        final["llm_used"] = bool(llm_adj)
        final["list"] = final["list"][:TOP_N]
        self._write(final)
        self._log_and_eval(final, rows, now)
        with self._lock:
            self.last = final
        top5 = ", ".join(f"{x['code']}({x['score']:.0f})" for x in final["list"][:5])
        logger.info(f"🇹🇷 [BIST TAM YARIŞ] {final['universe']} hisse tarandı, {final['liquid']} likit | ortam {final['macro']['label']} | ilk 5: {top5}")
        return final

    def _write(self, data: Dict[str, Any]) -> None:
        try:
            from services.engine.json_store import atomic_write_json
            atomic_write_json(self.out_file, data)
        except Exception as e:
            logger.warning(f"[BIST RACE] yazma hata: {e}")

    def _log_and_eval(self, final: Dict[str, Any], rows: List[Dict[str, Any]], now: float) -> None:
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            prices = {r["code"]: _f(r.get("close")) for r in rows if liquid(r) and _f(r.get("close"))}
            log_rows = []
            if os.path.exists(self.log_file):
                with open(self.log_file, encoding="utf-8") as fh:
                    for ln in fh.readlines()[-400:]:
                        try:
                            log_rows.append(json.loads(ln))
                        except Exception:
                            pass
            last_ts = _f(log_rows[-1].get("ts"), 0.0) if log_rows else 0.0
            if now - (last_ts or 0.0) >= 3600:          # saatte bir kayıt yeterli
                snap = {"ts": now, "top": [{"code": x["code"], "close": x["close"], "score": x["score"]} for x in final["list"][:10]],
                        "univ": prices}
                with open(self.log_file, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(snap, ensure_ascii=False) + "\n")
                if os.path.getsize(self.log_file) > 5_000_000:      # ~2 ay; eskiler kırpılır
                    with open(self.log_file, encoding="utf-8") as fh:
                        keep = fh.readlines()[-300:]
                    tmp = self.log_file + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as fh:
                        fh.writelines(keep)
                    os.replace(tmp, self.log_file)
            ev = evaluate_log(log_rows, prices, now)
            from services.engine.json_store import atomic_write_json
            atomic_write_json(self.eval_file, ev)
        except Exception as e:
            logger.warning(f"[BIST RACE] ölçüm hata: {e}")

    # -- dışarıya
    def top_tickers(self, n: int = RACE_FEED_N, now: Optional[float] = None) -> List[str]:
        now = now or time.time()
        data = self.last
        if not data:
            try:
                with open(self.out_file, encoding="utf-8") as fh:
                    data = json.load(fh)
            except Exception:
                return []
        if now - (_f(data.get("ts"), 0.0) or 0.0) > FRESH_S:
            return []
        out = []
        for x in data.get("list", [])[:n]:
            code = str(x.get("code") or "").upper()
            if re.fullmatch(r"[A-Z0-9]{2,8}", code):
                out.append(f"BIST:{code}")
        return out

    def status(self) -> Dict[str, Any]:
        d = self.last or {}
        ev = {}
        try:
            with open(self.eval_file, encoding="utf-8") as fh:
                ev = json.load(fh)
        except Exception:
            pass
        return {"ts": d.get("ts"), "universe": d.get("universe"), "liquid": d.get("liquid"), "macro": d.get("macro"),
                "breadth": d.get("breadth"), "llm_used": d.get("llm_used"), "list": d.get("list", []), "eval": ev}

    @staticmethod
    def session_state(now: float) -> str:
        t = datetime.fromtimestamp(now, TRT)
        if t.weekday() >= 5:
            return "CLOSED"
        hm = t.hour * 60 + t.minute
        if 9 * 60 + 55 <= hm <= 18 * 60 + 15:
            return "OPEN"
        return "CLOSED"

    async def run_loop(self) -> None:
        import asyncio
        await asyncio.sleep(90)
        last_closed_run = 0.0
        while True:
            now = time.time()
            st = self.session_state(now)
            try:
                if st == "OPEN" or now - last_closed_run >= 3 * 3600:
                    await asyncio.to_thread(self.run_once, now, st == "OPEN")
                    if st != "OPEN":
                        last_closed_run = now
            except Exception as e:
                logger.warning(f"[BIST RACE] tur hata: {e}")
            await asyncio.sleep(600 if st == "OPEN" else 900)


bist_full_race = BistFullRace()
