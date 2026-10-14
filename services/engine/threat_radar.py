"""
KÜRESEL TEHDİT RADARI — savaş / salgın / terör / yaptırım / afet / siber / bankacılık şokları (GERÇEK haber akışından)
===================================================================================================================
Kaynak: news_pulse'ın topladığı gerçek RSS/sosyal kayıtlar (Fed, BLS, CoinDesk, Bloomberg HT, AA, CNBC, MarketWatch, Reddit...).
Sınıflama anahtar-kelime/ifade kuralıdır (TAHMİN); yanlış alarmı azaltmak için:
  * dışlama ifadeleri ("trade war", "price war", "star wars" savaş sayılmaz),
  * seviye 2+ için en az 2 BAĞIMSIZ kaynak, seviye 3 için en az 3 kaynak,
  * zaman sönümü (yarı ömür 3 saat), eski haber etkisizleşir.
Çıktı: kategori başına seviye (0-3) + kanıt başlıkları; toplam risk-off seviyesi; yatıştırıcı haberler (ateşkes/aşı onayı) seviyeyi düşürür.
Seviye >=2 ise macro_event_radar'a flaş bildirilir (mevcut savunma merdiveni: giriş büyüklüğü küçülür/yeni giriş durur).
"""
from __future__ import annotations

import re
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional

HALF_LIFE_S = 3 * 3600
MAX_AGE_S = 12 * 3600
LEVEL_THRESHOLDS = {1: 1.2, 2: 3.0, 3: 6.0}          # ağırlıklı kanıt puanı
MIN_SOURCES = {1: 1, 2: 2, 3: 3}

CATEGORIES: Dict[str, Dict[str, Any]] = {
    "WAR": {"sev": 3, "bias": -1, "tr": "Savaş / askeri çatışma",
            "any": ["invasion", "invades", "airstrike", "air strike", "missile", "shelling", "declares war", "war escalat", "nuclear threat",
                    "military strike", "naval blockade", "troops", "drone attack", "saldırı düzenledi", "füze", "işgal", "savaş ilan"],
            "not": ["trade war", "price war", "bidding war", "culture war", "war chest", "star wars", "tarife savaşı", "ticaret savaşı"]},
    "PANDEMIC": {"sev": 3, "bias": -1, "tr": "Salgın / halk sağlığı",
                 "any": ["outbreak", "pandemic", "epidemic", "new virus", "public health emergency", "lockdown", "quarantine", "h5n1", "ebola",
                         "salgın", "karantina", "pandemi"],
                 "not": ["outbreak of optimism", "disease-modifying"]},
    "TERROR": {"sev": 3, "bias": -1, "tr": "Terör / suikast / darbe",
               "any": ["terror attack", "terrorist", "bombing", "hostage", "assassination", "coup attempt", "terör saldırısı", "darbe"],
               "not": []},
    "SANCTIONS": {"sev": 2, "bias": -1, "tr": "Yaptırım / ticaret kısıtı",
                  "any": ["sanctions", "embargo", "export ban", "tariff hike", "new tariffs", "trade restrictions", "yaptırım", "ambargo"],
                  "not": ["sanctions relief"]},
    "DISASTER": {"sev": 2, "bias": -1, "tr": "Doğal afet",
                 "any": ["magnitude 7", "magnitude 8", "magnitude 9", "major earthquake", "tsunami", "category 4", "category 5 hurricane", "deprem", "tsunami"],
                 "not": []},
    "CYBER": {"sev": 2, "bias": -1, "tr": "Siber saldırı / borsa hack",
              "any": ["cyberattack", "cyber attack", "ransomware", "exchange hacked", "bridge exploit", "drained", "exploit", "siber saldırı"],
              "not": []},
    "FINANCIAL": {"sev": 2, "bias": -1, "tr": "Bankacılık / temerrüt şoku",
                  "any": ["bank run", "bank collapse", "bank fails", "sovereign default", "debt ceiling", "government shutdown", "default on"],
                  "not": []},
    "DEESCALATION": {"sev": 2, "bias": +1, "tr": "Yatıştırıcı (ateşkes / barış / aşı)",
                     "any": ["ceasefire", "peace deal", "truce", "de-escalation", "vaccine approved", "talks resume", "ateşkes", "barış anlaşması"],
                     "not": ["ceasefire collapse", "ceasefire violated"]},
}
_RX = {k: re.compile("|".join(re.escape(w) for w in v["any"]), re.I) for k, v in CATEGORIES.items()}
_RX_NOT = {k: (re.compile("|".join(re.escape(w) for w in v["not"]), re.I) if v["not"] else None) for k, v in CATEGORIES.items()}


def classify_text(text: str) -> List[str]:
    out = []
    for k, rx in _RX.items():
        if rx.search(text or "") and not (_RX_NOT[k] and _RX_NOT[k].search(text or "")):
            out.append(k)
    return out


def _outlet(item: Dict[str, Any]) -> str:
    t = item.get("title") or ""
    if " - " in t:
        return t.rsplit(" - ", 1)[-1].strip().lower()[:30]
    return str(item.get("source") or "")


def evaluate(items: List[Dict[str, Any]], now: Optional[float] = None) -> Dict[str, Any]:
    """items: news_pulse kayıtları ({ts, source, weight, text, title, link}). Dönen: kategori durumları + toplam seviye."""
    now = now or time.time()
    score: Dict[str, float] = defaultdict(float)
    srcs: Dict[str, set] = defaultdict(set)
    ev: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    seen_titles = set()
    for it in items:
        age = now - float(it.get("ts") or 0.0)
        if age < 0 or age > MAX_AGE_S:
            continue
        text = f"{it.get('title') or ''}. {it.get('text') or ''}"
        key = re.sub(r"\W+", "", (it.get("title") or it.get("text") or "").lower())[:90]
        if key in seen_titles:
            continue
        seen_titles.add(key)
        for cat in classify_text(text):
            w = float(it.get("weight") or 1.0) * CATEGORIES[cat]["sev"] * (0.5 ** (age / HALF_LIFE_S)) / 2.0
            score[cat] += w
            srcs[cat].add(_outlet(it))
            ev[cat].append({"title": (it.get("title") or it.get("text") or "")[:120], "link": it.get("link", ""), "source": it.get("source"),
                            "age_min": round(age / 60.0)})
    cats: Dict[str, Any] = {}
    calm = score.get("DEESCALATION", 0.0)                            # ateşkes / barış / aşı onayı kanıtı
    for cat in CATEGORIES:
        # Yatıştırıcı kanıt olumsuz kategorinin puanından (0.75 katsayıyla) düşer: sürekli, eşiksiz dengeleme
        eff = score[cat] - (0.75 * calm if CATEGORIES[cat]["bias"] < 0 else 0.0)
        lvl = 0
        for L in (3, 2, 1):
            if eff >= LEVEL_THRESHOLDS[L] and len(srcs[cat]) >= MIN_SOURCES[L]:
                lvl = L
                break
        if score[cat] > 0:
            cats[cat] = {"level": lvl, "score": round(score[cat], 2), "net_score": round(eff, 2), "sources": len(srcs[cat]),
                         "label": CATEGORIES[cat]["tr"], "evidence": sorted(ev[cat], key=lambda e: e["age_min"])[:3]}
    neg = [v["level"] for k, v in cats.items() if CATEGORIES[k]["bias"] < 0]
    raw = max(neg) if neg else 0
    level = raw
    return {"level": level, "raw_level": raw, "categories": cats, "ts": now,
            "top": next(iter(sorted(((k, v) for k, v in cats.items() if CATEGORIES[k]["bias"] < 0), key=lambda kv: -kv[1]["score"])), (None, None))[0]}


def current(now: Optional[float] = None) -> Dict[str, Any]:
    try:
        from services.engine.news_pulse import news_pulse
        with news_pulse._lock:
            items = list(news_pulse.items)
    except Exception:
        items = []
    return evaluate(items, now)


def feed_defense(state: Dict[str, Any], now: Optional[float] = None) -> Optional[int]:
    """Seviye >=2 ise mevcut makro savunma merdivenine flaş bildirir (2->L1, 3->L2). Dönen: bildirilen flaş seviyesi."""
    lvl = int(state.get("level", 0))
    if lvl < 2:
        return None
    try:
        from services.engine.macro_event_radar import macro_event_radar
        top = state.get("top") or "THREAT"
        cat = state["categories"].get(top, {})
        reason = f"TEHDİT RADARI {top}: {cat.get('label', '')} (kaynak {cat.get('sources', 0)})"
        macro_event_radar.report_flash(1 if lvl == 2 else 2, reason, ttl_s=2700, source="tehdit", now=now)
        return 1 if lvl == 2 else 2
    except Exception:
        return None
