"""
VERİ AKIŞI SAĞLIĞI — kaynak başına "son başarılı veri" yaşı, bayatsa tek uyarı, toparlanınca tek bildirim
========================================================================================================
Fikir `dovudo/tradingview-websocket` sağlık izleyicisinden (abonelik başına son mum zamanı, beklenen aralık x çarpan eşiği, toparlanma
bildirimi) alındı ve botun HTTP tabanlı akışına uyarlandı. WebSocket'e özgü kısım (abonelikleri yeniden kurma / tam yeniden bağlanma)
alınmadı: bot oturum tutmaz, her çekim yeni istektir; takılan istek zaten zaman aşımına uğrar.

Neden gerekli: kaynak sessizce ölürse yaş kapıları satırları STALE yapar ve yeni sinyal üretilmez, ama bunu kimse görmez/duymaz.
Bu modül görünürlük + uyarı verir; veri uydurmaz, kapıları gevşetmez, hiçbir kararı kendisi değiştirmez.

KURALLAR
  * Kaynak durumu: OK | ISINMA (süreç yeni başladı, ilk veri bekleniyor) | BEKLEMEDE (şu an beklenmiyor: kapalı seans vb.) | BAYAT | VERI_YOK
  * BAYAT: son başarılı çekimden bu yana geçen süre > STALE_MULT x beklenen aralık. VERI_YOK: ısınma süresi bitti, hiç başarılı çekim yok.
  * Bayatlık OLAYI başına tek alarm (aynı kaynak için 30 dk'da en çok bir; bastırılan alarm süre dolunca hâlâ bayatsa gönderilir); toparlanınca tek bildirim.
  * Saf karar fonksiyonu `evaluate` test edilir; ağ/Telegram yalnız `FeedHealth.tick` içinde ve ayrı iş parçacığında.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional

STALE_MULT = 3.0
GRACE_S = 180.0
ALERT_COOLDOWN_S = 1800.0
TICK_S = 60.0

# beklenen aralık (sn): kaynağın normalde en geç bu sürede bir kez başarılı veri vermesi
SOURCES: Dict[str, Dict[str, Any]] = {
    "TV_CRYPTO": {"label": "TradingView kripto", "expected_s": 30.0},
    "TV_US": {"label": "TradingView NASDAQ", "expected_s": 30.0},
    "TV_BIST": {"label": "TradingView BIST", "expected_s": 30.0},
    "NASDAQ_FRESH": {"label": "NASDAQ taze göstergeler (Alpaca IEX)", "expected_s": 40.0},
    "BINANCE_XRAY": {"label": "Binance taker akışı (WSS daemon)", "expected_s": 40.0},
}


def evaluate(last_ok: Dict[str, float], fail_streak: Dict[str, int], now: float, started: float, active: Dict[str, bool],
             sources: Optional[Dict[str, Dict[str, Any]]] = None, mult: float = STALE_MULT, grace: float = GRACE_S) -> Dict[str, Dict[str, Any]]:
    """SAF. Kaynak başına {state, age_s, expected_s, fail_streak, label}."""
    out: Dict[str, Dict[str, Any]] = {}
    for name, cfg in (sources or SOURCES).items():
        exp = float(cfg["expected_s"])
        ts = last_ok.get(name)
        age = None if ts is None else max(0.0, now - ts)
        if not active.get(name, True):
            state = "BEKLEMEDE"
        elif ts is None:
            state = "ISINMA" if now - started < grace else "VERI_YOK"
        else:
            state = "OK" if age <= mult * exp else "BAYAT"
        out[name] = {"state": state, "age_s": None if age is None else round(age, 1), "expected_s": exp,
                     "fail_streak": int(fail_streak.get(name, 0)), "label": cfg.get("label", name)}
    return out


BAD_STATES = ("BAYAT", "VERI_YOK")


def plan_alerts(cur: Dict[str, Dict[str, Any]], episode: set, last_alert: Dict[str, float], now: float,
                cooldown: float = ALERT_COOLDOWN_S) -> Dict[str, Any]:
    """SAF. Olay (episode) tabanlı uyarı kararı: bir bayatlık olayı için en çok BİR alarm; bekleme süresinde bastırılan alarm, kaynak hâlâ
    bayatsa süre dolunca gönderilir (sessiz kalmaz). Alarm verilmiş olay OK olunca BİR toparlanma bildirimi verir.
    Dönen: {alarms: [ad], recovers: [ad], episode: yeni küme}."""
    alarms: List[str] = []
    recovers: List[str] = []
    ep = set(episode)
    for name, c in cur.items():
        st = c["state"]
        if st in BAD_STATES:
            if name not in ep:
                last = last_alert.get(name)
                if last is None or now - last >= cooldown:
                    alarms.append(name)
                    ep.add(name)
        elif st == "OK":
            if name in ep:
                recovers.append(name)
                ep.discard(name)
        else:                                     # ISINMA / BEKLEMEDE: olay kapanır, bildirim yok
            ep.discard(name)
    return {"alarms": alarms, "recovers": recovers, "episode": ep}


def _xray_age(now: float) -> Optional[float]:
    """WSS daemon besleme dosyasındaki EN TAZE kaydın yaşı (sn); dosya/kayıt yoksa None."""
    from services.data_ingestion import xray_feed
    data = xray_feed.load_cache(now=now)
    best = None
    for row in data.values():
        try:
            ts = float(row["ts"])
        except (KeyError, TypeError, ValueError):
            continue
        best = ts if best is None else max(best, ts)
    return None if best is None else max(0.0, now - best)


def _active(now: float) -> Dict[str, bool]:
    act = {n: True for n in SOURCES}
    try:
        from datetime import datetime, timezone
        from services.risk_engine.market_hours import get_us_session
        from services.data_ingestion import nasdaq_fresh
        act["NASDAQ_FRESH"] = (nasdaq_fresh._instance is not None
                               and get_us_session(datetime.fromtimestamp(now, timezone.utc)).get("session") == "REGULAR")
    except Exception:
        act["NASDAQ_FRESH"] = False
    try:
        from services.data_ingestion import xray_feed
        act["BINANCE_XRAY"] = os.path.exists(xray_feed.CACHE_FILE)        # daemon yoksa (yerel geliştirme) beklenmez
    except Exception:
        act["BINANCE_XRAY"] = False
    return act


class FeedHealth:
    def __init__(self, started: Optional[float] = None):
        self._lock = threading.Lock()
        self.started = started if started is not None else time.time()
        self.last_ok: Dict[str, float] = {}
        self.fail_streak: Dict[str, int] = {}
        self._episode: set = set()
        self._last_alert: Dict[str, float] = {}
        self._thread: Optional[threading.Thread] = None

    def beat(self, name: str, ok: bool = True, now: Optional[float] = None) -> None:
        now = now if now is not None else time.time()
        with self._lock:
            if ok:
                self.last_ok[name] = now
                self.fail_streak[name] = 0
            else:
                self.fail_streak[name] = self.fail_streak.get(name, 0) + 1
        self._ensure_thread()

    def status(self, now: Optional[float] = None, active: Optional[Dict[str, bool]] = None) -> Dict[str, Any]:
        now = now if now is not None else time.time()
        with self._lock:
            last_ok, streak = dict(self.last_ok), dict(self.fail_streak)
        act = active if active is not None else _active(now)
        try:                                              # yoklama (probe) tabanlı kaynak: dosyadaki en taze kayıt = son başarılı veri
            age = _xray_age(now)
            if age is not None:
                last_ok["BINANCE_XRAY"] = now - age
        except Exception:
            pass
        sources = evaluate(last_ok, streak, now, self.started, act)
        bad = [n for n, s in sources.items() if s["state"] in ("BAYAT", "VERI_YOK")]
        return {"ts": round(now), "uptime_s": round(now - self.started), "ok": not bad, "bad": bad, "sources": sources,
                "rule": f"BAYAT = son başarılı veriden bu yana > {STALE_MULT:g} x beklenen aralık; uyarı geçişte tek, aynı kaynak için {int(ALERT_COOLDOWN_S / 60)} dk'da en çok bir"}

    def tick(self, now: Optional[float] = None, send: Optional[Callable[[str], Any]] = None, active: Optional[Dict[str, bool]] = None) -> List[str]:
        """Bir kontrol turu. Gönderilen (ya da gönderilecek) mesajlar döner."""
        now = now if now is not None else time.time()
        st = self.status(now, active)
        cur = st["sources"]
        msgs: List[str] = []
        plan = plan_alerts(cur, self._episode, self._last_alert, now)
        self._episode = plan["episode"]
        for n in plan["alarms"]:
            c = cur[n]
            self._last_alert[n] = now
            age = "hiç veri gelmedi" if c["age_s"] is None else f"son başarılı veri {c['age_s'] / 60:.1f} dk önce"
            msgs.append(f"⚠️ <b>Veri akışı bayat: {c['label']}</b>\n{age} (eşik {STALE_MULT * c['expected_s']:.0f} sn, ardışık hata {c['fail_streak']}).\n"
                        f"<i>Yaş kapıları ilgili satırları STALE yapar; yeni sinyal bu kaynaktan üretilmez. Karar kapıları değişmedi.</i>")
        for n in plan["recovers"]:
            c = cur[n]
            msgs.append(f"✅ Veri akışı toparlandı: {c['label']} (son veri {c['age_s']:.0f} sn önce).")
        if send:
            for m in msgs:
                try:
                    send(m)
                except Exception:
                    pass
        return msgs

    def _ensure_thread(self) -> None:
        if self._thread is not None or os.environ.get("FEED_HEALTH_NO_THREAD") == "1":
            return
        with self._lock:
            if self._thread is not None:
                return
            self._thread = threading.Thread(target=self._loop, daemon=True, name="FeedHealth")
            self._thread.start()

    def _loop(self) -> None:
        from services.engine.telegram_notifier import send_telegram_alert
        while True:
            time.sleep(TICK_S)
            try:
                self.tick(send=send_telegram_alert)
            except Exception:
                pass


feed_health = FeedHealth()
