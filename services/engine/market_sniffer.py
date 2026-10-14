"""
PİYASA KOKLAMA MERKEZİ — gölge arenanın amacı: gerçek işlem gibi otonom al-sat, hatalarından süzülüp piyasayı KOKLAMAK
=====================================================================================================================
Admin amacı: saatlik/dönemsel piyasa döngülerini (Asya, Avrupa, ABD ve açılış/kapanış öncesi-sonrası tepkiler), küresel haber
akışını (savaş, salgın, tehdit...) ve rejimi gölge işlemlerle karşılaştırıp piyasayı denetlemek. Bu modül dört parçayı birleştirir:

  market_clock    : seans takvimi + ölçülmüş saatlik/seans bazlı getiri, yaygınlık, oynaklık
  threat_radar    : gerçek haber akışından küresel tehdit seviyesi
  event_reaction  : seans açılışı / tehdit / makro olay sonrası +15dk/+1sa/+4sa piyasa tepkisi (olay çalışması)
  bu modül        : her gölge işleme BAĞLAM (seans, faz, rejim, tehdit...) etiketler, kapanan işlemlerden bağlam bazlı
                    maliyet-düşülmüş beklentiyi öğrenir (küçük örnekte büzülme), gerçek motora SINIRLI tavsiye verir.

Gölge arena bir laboratuvardır: kötü bağlamda bile örnek toplamaya devam eder ("PROBE": düşük maruziyetle keşif); gerçek para ise
yalnız yeterli kanıt (n>=30) varsa ve [0.6, 1.15] aralığında ölçeklenir. Veri yoksa tavsiye nötrdür (1.0), uydurma yoktur.
"""
from __future__ import annotations

import time
from collections import defaultdict
from typing import Any, Dict, List, Optional

from core.logger import logger
from services.engine import loss_guard as lg
from services.engine import market_clock as mc
from services.engine import threat_radar as tr
from services.engine.event_reaction import event_ledger

K_SHRINK = 10.0              # büzülme: küçük örnekte beklenti sıfıra çekilir
MIN_N = 8                    # bir bağlam seviyesinin kullanılabilmesi için asgari işlem
SIZE_MIN_N = 30              # gerçek-para ölçeklemesi için asgari işlem
SIZE_LO, SIZE_HI = 0.6, 1.15
PROBE_MIN_N, PROBE_EDGE = 15, -0.15
RELEARN_S = 900
THREAT_TTL_S = 60


def _regime_stance():
    try:
        from services.engine.autonomous_council import autonomous_council
        st = autonomous_council.current_state or {}
        return str(st.get("active_regime") or "UNKNOWN"), str(st.get("active_stance") or "UNKNOWN")
    except Exception:
        return "UNKNOWN", "UNKNOWN"


class MarketSniffer:
    def __init__(self):
        self.clock = mc.market_clock
        self.ledger = event_ledger
        self.table: Dict[tuple, Dict[str, Any]] = {}
        self.rows_used = 0
        self._last_learn = 0.0
        self._threat: Dict[str, Any] = {}
        self._threat_ts = 0.0
        self._threat_levels: Dict[str, int] = {}
        self._recorded_opens: Dict[str, float] = {}
        self.rows_fn = None                      # arşiv satırları (test + canlı bağlama)

    # ------------------------------------------------------------------ bağlam
    def threat(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = now or time.time()
        if now - self._threat_ts > THREAT_TTL_S or not self._threat:
            self._threat, self._threat_ts = tr.current(now), now
        return self._threat

    def context(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = now or time.time()
        regime, stance = _regime_stance()
        th = self.threat(now)
        macro = 0
        try:
            from services.engine.macro_event_radar import macro_event_radar
            macro = int(macro_event_radar.get_defense(now).get("level", 0))
        except Exception:
            pass
        dt = mc._utc(now)
        return {"session": mc.primary_session(now), "phase": mc.session_phase(now), "hour_utc": dt.hour, "dow": dt.weekday(),
                "regime": regime, "stance": stance, "threat_level": int(th.get("level", 0)), "threat_top": th.get("top"),
                "macro_level": macro, "ts": int(now)}

    def entry_tag(self, now: Optional[float] = None) -> Dict[str, Any]:
        """Gölge işleme eklenen bağlam etiketi (arşivde saklanır; sonradan 'hangi bağlamda ne oldu' için)."""
        c = self.context(now)
        return {k: c[k] for k in ("session", "phase", "hour_utc", "regime", "threat_level", "threat_top", "macro_level")}

    # ------------------------------------------------------------------ öğrenme
    @staticmethod
    def _row_ctx(r: Dict[str, Any]) -> Dict[str, Any]:
        c = dict(r.get("context") or {})
        ts = lg._parse_ts(r.get("opened_at"))
        if ts is not None:
            c.setdefault("session", mc.primary_session(ts))
            c.setdefault("phase", mc.session_phase(ts))
            c.setdefault("hour_utc", mc._utc(ts).hour)
        c.setdefault("regime", (r.get("market_conditions") or {}).get("regime"))
        return c

    def learn(self, rows: List[Dict[str, Any]], now: Optional[float] = None) -> Dict[tuple, Dict[str, Any]]:
        acc: Dict[tuple, List[float]] = defaultdict(list)
        used = 0
        for r in rows:
            m = r.get("market_group")
            if not m:
                continue
            c = self._row_ctx(r)
            net = lg.net_pct(r)
            used += 1
            keys = [("L3", m, c.get("session"), c.get("regime")), ("L2s", m, c.get("session")), ("L2r", m, c.get("regime")),
                    ("L1h", m, c.get("hour_utc"))]
            if c.get("threat_level") is not None:
                keys.append(("L2t", m, int(c["threat_level"])))
            for k in keys:
                if None not in k[1:]:
                    acc[k].append(net)
        table = {}
        for k, v in acc.items():
            n = len(v)
            avg = sum(v) / n
            table[k] = {"n": n, "avg_net": round(avg, 3), "hit": round(100.0 * sum(1 for x in v if x > 0) / n, 1),
                        "total_net": round(sum(v), 2), "shrunk": round(avg * n / (n + K_SHRINK), 3)}
        self.table, self.rows_used = table, used
        self._last_learn = now or time.time()
        return table

    def edge(self, market: str, ctx: Dict[str, Any]) -> Dict[str, Any]:
        """Bağlam için en özel yeterli-örnekli beklenti (L3 -> seans -> rejim -> saat)."""
        cands = [("L3", market, ctx.get("session"), ctx.get("regime")), ("L2s", market, ctx.get("session")),
                 ("L2r", market, ctx.get("regime")), ("L1h", market, ctx.get("hour_utc"))]
        for k in cands:
            e = self.table.get(k)
            if e and e["n"] >= MIN_N:
                return dict(e, level=k[0], key=list(k[1:]))
        return {"level": None, "n": 0, "avg_net": None, "hit": None, "shrunk": 0.0, "key": None}

    def advice(self, market: str, now: Optional[float] = None) -> Dict[str, Any]:
        ctx = self.context(now)
        e = self.edge(market, ctx)
        size = 1.0
        if e["n"] >= SIZE_MIN_N:
            size = max(SIZE_LO, min(SIZE_HI, 1.0 + e["shrunk"] * 1.5))
        probe = e["n"] >= PROBE_MIN_N and e["shrunk"] < PROBE_EDGE
        notes = []
        if e["level"]:
            notes.append(f"{market} {ctx['session']}/{ctx['regime']}: n={e['n']} net ort %{e['avg_net']:+.2f} isabet %{e['hit']:.0f} ({e['level']})")
        else:
            notes.append("Bu bağlam için yeterli ölçüm yok (nötr).")
        return {"market": market, "context": ctx, "edge": e, "size_mult": round(size, 3), "probe_only": probe, "notes": notes}

    # ------------------------------------------------------------------ döngü
    def tick(self, ticks: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
        now = now or time.time()
        out: Dict[str, Any] = {}
        out["sample"] = self.clock.sample(ticks, now)
        th = self.threat(now)
        # yeni / yükselen tehdit kategorileri -> olay defteri + savunma
        for cat, v in th.get("categories", {}).items():
            if tr.CATEGORIES[cat]["bias"] < 0 and v["level"] >= 1 and v["level"] > self._threat_levels.get(cat, 0):
                self.ledger.record(f"THREAT_{cat}", now, {"level": v["level"], "evidence": [e["title"] for e in v["evidence"][:1]]}, self.clock)
        self._threat_levels = {c: v["level"] for c, v in th.get("categories", {}).items()}
        out["defense_flash"] = tr.feed_defense(th, now)
        # seans açılışları (periyodik döngü ölçümü)
        for name in mc.SESSIONS:
            o = mc.session_open_ts(name, now)
            if o and 0 <= now - o <= 600 and self._recorded_opens.get(name) != o:
                if self.ledger.record(f"SESSION_OPEN_{name}", o, {}, self.clock):
                    self._recorded_opens[name] = o
        # takvimdeki yüksek önemli makro olaylar
        try:
            from services.engine.macro_event_radar import macro_event_radar as mer
            for ev in list(mer.events):
                if ev.get("importance", 1) >= 3 and 0 <= now - ev["ts"] <= 600:
                    self.ledger.record(f"MACRO_{ev.get('kind', 'EVENT')}", ev["ts"], {"title": ev.get("title")}, self.clock)
        except Exception:
            pass
        out["reactions_measured"] = self.ledger.update(self.clock, now)
        if now - self._last_learn >= RELEARN_S:
            try:
                rows = self.rows_fn() if self.rows_fn else self._archive_rows()
                self.learn(rows, now)
            except Exception as e:
                logger.warning(f"[SNIFFER] öğrenme hatası: {e}")
        return out

    @staticmethod
    def _archive_rows() -> List[Dict[str, Any]]:
        from services.engine.shadow_archive_engine import shadow_archive_engine
        return list(shadow_archive_engine.archive_history)

    async def run_loop(self, tick_source, poll_seconds: int = 60) -> None:
        import asyncio
        logger.info("👃 [PİYASA KOKLAMA] seans/tehdit/olay-tepki laboratuvarı başladı.")
        await asyncio.sleep(45)
        while True:
            try:
                await asyncio.get_running_loop().run_in_executor(None, lambda: self.tick(tick_source() or {}))
            except Exception as e:
                logger.error(f"[PİYASA KOKLAMA] döngü hatası: {e}")
            await asyncio.sleep(poll_seconds)

    # ------------------------------------------------------------------ rapor
    def snapshot(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = now or time.time()
        if not self.table and not self._last_learn:
            try:
                self.learn(self.rows_fn() if self.rows_fn else self._archive_rows(), now)
            except Exception:
                pass
        ctx = self.context(now)
        ranked = sorted(((k, v) for k, v in self.table.items() if v["n"] >= MIN_N and k[0] in ("L3", "L2s", "L2r")), key=lambda kv: kv[1]["shrunk"])
        fmt = lambda kv: {"level": kv[0][0], "key": list(kv[0][1:]), **kv[1]}
        return {
            "context": ctx,
            "next_session_open": mc.next_event(now),
            "open_sessions": mc.open_sessions(now),
            "threat": {"level": self.threat(now).get("level"), "categories": self.threat(now).get("categories")},
            "clock": {g: self.clock.profile(g, now) for g in mc.GROUPS},
            "session_table": {g: self.clock.session_table(g) for g in mc.GROUPS},
            "hour_table_crypto": self.clock.hour_table("CRYPTO"),
            "event_reactions": self.ledger.profile(),
            "recent_events": self.ledger.recent(6),
            "edge_worst": [fmt(x) for x in ranked[:5]],
            "edge_best": [fmt(x) for x in ranked[::-1][:5]],
            "advice": {m: self.advice(m, now) for m in mc.GROUPS},
            "learning": {"rows_used": self.rows_used, "contexts": len(self.table), "clock_samples": len(self.clock.series)},
        }


market_sniffer = MarketSniffer()
