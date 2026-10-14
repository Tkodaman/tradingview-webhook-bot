"""
MAKRO OLAY RADARI — takvim + beklenti/sürpriz skoru + kademeli savunma merdiveni
================================================================================
Amaç: "ABD enflasyonu beklentiyi aştı -> risk varlıkları düştü" türü olayları HAREKET BAŞLAMADAN hazırlıkla,
başlar başlamaz da dakikalar içinde yakalayıp savunmaya geçmek (RSS'in 15 dk gecikmesini beklemeden).

Savunma merdiveni (get_defense):
  L0  normal
  L1  dikkat   : yeni giriş büyüklüğü x0.7
  L2  koruma   : yeni GERÇEK girişler durur (gölge arena + açık pozisyon yönetimi sürer), manuel emir serbest
  L3  sert     : L2 + büyüklük x0.3 bilgisi (açık pozisyonların SL'ine DOKUNULMAZ; yalnızca giriş kapısı)

Seviye kaynakları (hepsinin en yükseği geçerli, süreleri dolunca düşer):
  * Olay öncesi pencere   : önem-3 olay için T-60..T+10 -> L1  (FOMC karar anı T-15..T+10 -> L2: blackout)
  * Olay sonrası sürpriz  : sıcak (şahin) sürpriz z>=1 -> L2 (90 dk), z>=2 -> L3 (90 dk) sonra L1 (90 dk)
  * Haber flaşı / öncü gösterge tripwire: news_pulse -> report_flash / report_tripwire (TTL'li)

Kullanıcı kararı korunur: TÜFE/NFP için SABİT KARARTMA YOKTUR (eskiden kapatılmıştı). Yalnızca BLACKOUT_KINDS
(varsayılan: FOMC karar) olay gününde kilitlenir. Eski kod HER hafta içi gün 18:45-19:10 UTC kilitliyordu (hata).

Veri (ücretsiz): data/macro_calendar.json (elle/POST) + isteğe bağlı faireconomy haftalık JSON takvimi
(ISO tarih+ofset içerir; belirsiz saat dilimi riski yok). 'Gerçekleşen' değer takvimde yoktur:
  - set_actual() / POST ile elle, ya da
  - news_pulse başlıktan "0.4% vs 0.3% expected" kalıbını ayrıştırıp verir (parse_actual_vs_expected).
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from core.logger import logger

TRT = timezone(timedelta(hours=3))

FREE_CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
BLACKOUT_KINDS = {"FOMC"}

PRE_WINDOW_S = 3600
POST_WINDOW_S = 600
BLACKOUT_PRE_S = 900
SURPRISE_L2 = 1.0
SURPRISE_L3 = 2.0
SURPRISE_HOLD_S = 5400           # 90 dk ana savunma
SURPRISE_TAIL_S = 5400           # sonraki 90 dk L1 kuyruğu

SIZE_MULT = {0: 1.0, 1: 0.7, 2: 0.4, 3: 0.3}

# tür -> (şahin yönü: gerçekleşen > beklenti ise piyasa için olumsuz mu?, sürpriz ölçeği)
KIND_RULES = {
    "CPI": (True, 0.1), "CORE_CPI": (True, 0.1), "PPI": (True, 0.1), "PCE": (True, 0.1),
    "NFP": (True, 75.0), "WAGES": (True, 0.1), "GDP": (True, 0.5), "RETAIL": (True, 0.4),
    "ISM": (True, 1.5), "JOBLESS": (False, 15.0), "UNEMPLOYMENT": (False, 0.1), "FOMC": (True, 0.25),
}

_KIND_PATTERNS = [
    ("CORE_CPI", r"core cpi|core consumer price"),
    ("CPI", r"\bcpi\b|consumer price"),
    ("PPI", r"\bppi\b|producer price"),
    ("PCE", r"\bpce\b|personal consumption"),
    ("NFP", r"non-?farm|nfp|payrolls"),
    ("UNEMPLOYMENT", r"unemployment rate"),
    ("JOBLESS", r"jobless claims|unemployment claims"),
    ("WAGES", r"average hourly earnings|wage"),
    ("GDP", r"\bgdp\b"),
    ("RETAIL", r"retail sales"),
    ("ISM", r"\bism\b|pmi"),
    ("FOMC", r"fomc|federal funds rate|interest rate decision|fed rate"),
]


def classify_kind(title: str) -> str:
    t = (title or "").lower()
    for kind, pat in _KIND_PATTERNS:
        if re.search(pat, t):
            return kind
    return "OTHER"


def _num(v: Any) -> Optional[float]:
    """'0.3%', '227K', '1.2M', '-0.1' -> float (K/M/B ölçeklenir, % atılır)."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "").replace("%", "")
    if not s:
        return None
    mult = 1.0
    if s[-1] in "KkMmBb":
        mult = {"k": 1e3, "m": 1e6, "b": 1e9}[s[-1].lower()]
        s = s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return None


_N = r"-?\d+(?:\.\d+)?[KkMmBb]?"
_ACT_VS_EXP = [
    re.compile(rf"(?P<a>{_N})\s*%?\s*(?:vs\.?|versus|against)\s*(?:an?\s+)?(?:est(?:imate)?\.?\s*)?(?P<e>{_N})\s*%?\s*(?:expected|forecast|consensus|estimate|est)", re.I),
    re.compile(rf"(?P<a>{_N})\s*%?\s*(?:,|;)?\s*(?:compared with|compared to|versus|vs\.?)\s*(?:the\s+)?(?:an?\s+)?(?P<e>{_N})\s*%?\s*(?:expected|forecast|consensus|estimate)", re.I),
    re.compile(rf"(?P<a>{_N})\s*%?\s*(?:,|;)?\s*(?:when|while|against)\s+(?:economists|analysts)?\s*(?:had\s+)?expect(?:ed|ing)\s*(?:a\s+)?(?P<e>{_N})", re.I),
    re.compile(rf"expect(?:ed|ations?)\s*(?:of|at|were)?\s*(?P<e>{_N})\s*%?.{{0,40}}?(?:came in at|rose|fell|printed|at|to)\s*(?P<a>{_N})", re.I),
]


def parse_actual_vs_expected(text: str) -> Optional[Dict[str, float]]:
    """Başlıktan (gerçekleşen, beklenti) çiftini çıkarır; bulamazsa None. Yanlış eşleşmeyi tercih etmez."""
    for rx in _ACT_VS_EXP:
        m = rx.search(text or "")
        if m:
            a, e = _num(m.group("a")), _num(m.group("e"))
            if a is not None and e is not None:
                return {"actual": a, "expected": e}
    return None


def surprise_score(kind: str, actual: Optional[float], forecast: Optional[float]) -> Optional[float]:
    """Pozitif = ŞAHİN/olumsuz sürpriz (risk varlıkları için kötü), negatif = güvercin/olumlu."""
    if actual is None or forecast is None:
        return None
    hawkish_if_above, scale = KIND_RULES.get(kind, (True, max(abs(forecast) * 0.25, 0.1)))
    z = (actual - forecast) / scale
    return round(z if hawkish_if_above else -z, 3)


def _atomic_write(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class MacroEventRadar:
    def __init__(self, data_dir: Optional[str] = None):
        self._lock = threading.RLock()
        self.data_dir = data_dir or os.path.join(os.getcwd(), "data")
        self.calendar_file = os.path.join(self.data_dir, "macro_calendar.json")
        self.http_get: Optional[Callable[[str], str]] = None
        self.on_level_change: Optional[Callable[[int, str], None]] = None
        self.events: List[Dict[str, Any]] = []
        self.flashes: List[Dict[str, Any]] = []        # {level, reason, until, source}
        self.calendar_ok_ts: float = 0.0
        self._last_level = 0
        self._load()

    # ------------------------------------------------------------------ takvim
    def _load(self) -> None:
        try:
            if os.path.exists(self.calendar_file):
                with open(self.calendar_file, "r", encoding="utf-8") as fh:
                    self.events = json.load(fh).get("events", [])
        except Exception as e:
            logger.warning(f"[MACRO RADAR] takvim okunamadı: {e}")

    def _save(self) -> None:
        try:
            _atomic_write(self.calendar_file, {"events": self.events[-400:]})
        except Exception as e:
            logger.warning(f"[MACRO RADAR] takvim yazılamadı: {e}")

    def add_event(self, title: str, ts_utc: float, importance: int = 3, forecast: Any = None,
                  previous: Any = None, kind: Optional[str] = None, event_id: Optional[str] = None) -> Dict[str, Any]:
        kind = kind or classify_kind(title)
        eid = event_id or f"{kind}-{int(ts_utc)}"
        with self._lock:
            for ev in self.events:
                if ev["id"] == eid:
                    ev.update({"title": title, "importance": importance})
                    if forecast is not None:
                        ev["forecast"] = _num(forecast)
                    if previous is not None:
                        ev["previous"] = _num(previous)
                    self._save()
                    return ev
            ev = {"id": eid, "title": title, "kind": kind, "ts": float(ts_utc), "importance": int(importance),
                  "forecast": _num(forecast), "previous": _num(previous), "actual": None, "surprise": None}
            self.events.append(ev)
            self._save()
            return ev

    def refresh_calendar(self) -> int:
        """Ücretsiz haftalık JSON takvimi (USD, orta/yüksek etki). Hata olursa mevcut takvim korunur."""
        if not self.http_get:
            return 0
        try:
            raw = json.loads(self.http_get(FREE_CALENDAR_URL))
        except Exception as e:
            logger.warning(f"[MACRO RADAR] takvim çekilemedi (mevcut takvim korunuyor): {e}")
            return 0
        n = 0
        for row in raw if isinstance(raw, list) else []:
            try:
                if str(row.get("country", "")).upper() != "USD":
                    continue
                impact = str(row.get("impact", "")).lower()
                imp = {"high": 3, "medium": 2}.get(impact)
                if not imp:
                    continue
                ts = datetime.fromisoformat(str(row["date"]).replace("Z", "+00:00")).timestamp()
                self.add_event(row.get("title", ""), ts, imp, row.get("forecast"), row.get("previous"))
                n += 1
            except Exception:
                continue
        if n:
            self.calendar_ok_ts = time.time()
        return n

    def set_actual(self, event_id: str, actual: Any, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            for ev in self.events:
                if ev["id"] == event_id:
                    ev["actual"] = _num(actual)
                    ev["actual_ts"] = now or time.time()
                    ev["surprise"] = surprise_score(ev["kind"], ev["actual"], ev.get("forecast"))
                    self._save()
                    logger.warning(f"📊 [MACRO RADAR] {ev['title']}: gerçekleşen={ev['actual']} beklenti={ev.get('forecast')} "
                                   f"sürpriz z={ev['surprise']}")
                    return ev
        return None

    def ingest_headline(self, text: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """Başlıkta 'gerçekleşen vs beklenti' varsa ve yakın zamanda bu türden bir olay varsa sürprizi işler."""
        pair = parse_actual_vs_expected(text)
        if not pair:
            return None
        kind = classify_kind(text)
        now = now or time.time()
        with self._lock:
            cands = [e for e in self.events if e["kind"] == kind and e.get("actual") is None
                     and -900 <= now - e["ts"] <= 6 * 3600]
            if not cands:
                return None
            ev = min(cands, key=lambda e: abs(now - e["ts"]))
            if ev.get("forecast") is None:
                ev["forecast"] = pair["expected"]
        return self.set_actual(ev["id"], pair["actual"], now)

    # ------------------------------------------------------------------ flaş / tripwire
    def report_flash(self, level: int, reason: str, ttl_s: float = 2700, source: str = "news", now: Optional[float] = None) -> None:
        now = now or time.time()
        with self._lock:
            self.flashes = [f for f in self.flashes if f["until"] > now and f["reason"] != reason]
            self.flashes.append({"level": int(level), "reason": reason, "until": now + ttl_s, "source": source})

    report_tripwire = report_flash

    # ------------------------------------------------------------------ seviye hesabı
    def get_defense(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = now or time.time()
        level, reasons, until = 0, [], 0.0

        def bump(lv, why, exp):
            nonlocal level, until
            if lv > level:
                level, until = lv, exp
            if lv >= 1:
                reasons.append(f"L{lv}: {why}")

        with self._lock:
            for ev in self.events:
                dt = ev["ts"] - now          # >0: olay henüz gelmedi
                imp = ev.get("importance", 1)
                if ev["kind"] in BLACKOUT_KINDS and imp >= 3 and -POST_WINDOW_S <= dt <= BLACKOUT_PRE_S:
                    bump(2, f"{ev['title']} karar penceresi (blackout)", ev["ts"] + POST_WINDOW_S)
                elif imp >= 3 and -POST_WINDOW_S <= dt <= PRE_WINDOW_S:
                    bump(1, f"{ev['title']} yaklaşıyor/yeni açıklandı", ev["ts"] + POST_WINDOW_S)
                z = ev.get("surprise")
                if z is not None and z > 0 and ev.get("actual_ts"):
                    age = now - ev["actual_ts"]
                    if z >= SURPRISE_L3 and age <= SURPRISE_HOLD_S:
                        bump(3, f"{ev['title']} ŞAHİN sürpriz z={z}", ev["actual_ts"] + SURPRISE_HOLD_S)
                    elif z >= SURPRISE_L2 and age <= SURPRISE_HOLD_S:
                        bump(2, f"{ev['title']} şahin sürpriz z={z}", ev["actual_ts"] + SURPRISE_HOLD_S)
                    elif z >= SURPRISE_L2 and age <= SURPRISE_HOLD_S + SURPRISE_TAIL_S:
                        bump(1, f"{ev['title']} sürpriz kuyruğu", ev["actual_ts"] + SURPRISE_HOLD_S + SURPRISE_TAIL_S)
            self.flashes = [f for f in self.flashes if f["until"] > now]
            for f in self.flashes:
                bump(f["level"], f"{f['source']}: {f['reason']}", f["until"])
            upcoming = sorted((e for e in self.events if e["ts"] >= now - 3600), key=lambda e: e["ts"])[:6]

        res = {
            "level": level, "size_mult": SIZE_MULT[level], "block_new_entries": level >= 2,
            "reasons": reasons[:6], "expires_ts": until or None,
            "upcoming": [{k: e.get(k) for k in ("id", "title", "kind", "ts", "importance", "forecast", "previous", "actual", "surprise")}
                         for e in upcoming],
            "calendar_age_s": (now - self.calendar_ok_ts) if self.calendar_ok_ts else None,
        }
        if level != self._last_level:
            prev, self._last_level = self._last_level, level
            logger.warning(f"🛡️ [MACRO RADAR] savunma L{prev} -> L{level}: {'; '.join(reasons[:2]) or 'normal'}")
            if self.on_level_change:
                try:
                    self.on_level_change(level, "; ".join(reasons[:2]))
                except Exception as e:
                    logger.warning(f"[MACRO RADAR] level callback hata: {e}")
        return res

    def is_blackout_window_active(self, now: Optional[float] = None) -> tuple:
        """Eski 'her gün 18:45-19:10 UTC' kilidinin yerine: yalnızca takvimdeki BLACKOUT_KINDS olayı için."""
        now = now or time.time()
        with self._lock:
            for ev in self.events:
                dt = ev["ts"] - now
                if ev["kind"] in BLACKOUT_KINDS and ev.get("importance", 1) >= 3 and -POST_WINDOW_S <= dt <= BLACKOUT_PRE_S:
                    return True, f"MAKRO ŞOK KALKANI: {ev['title']} karar penceresi."
        return False, ""


macro_event_radar = MacroEventRadar()
