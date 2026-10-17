"""
KAYNAK KARNESİ — hangi haber/sosyal kaynak ve hangi takip edilen kişi GERÇEKTEN öngörü taşıyor? (ML: kanıtla ağırlık ayarı)
==========================================================================================================================
Neden: haber/sosyal akışa her kaynak sabit ağırlıkla katılıyordu (ör. Reddit 0.4, Fed 1.5) ve hiç doğrulanmıyordu. 17 Eki ölçümü:
toplulaştırılmış haber nabzının 2 sa sonraki getiriyle ilişkisi YOK (işaret-getiri +%0.001, isabet %44, t=0.5) ve sosyal nabız
kapsaması %3.2 (tek sembol). Hangi kaynağın işe yaradığı bilinmiyordu; bu modül bunu kaynak/kişi bazında ölçer.

Nasıl:
  * record(): taze bir öğe (<=15 dk) varlık(lar)la eşleşmiş ve YÖNLÜ ise (|yön|>=0.3, güç>=0.4) o andaki fiyat kaydedilir.
  * evaluate(): 2 sa sonra fiyat okunur; getiri = yön işareti x (varlık getirisi - BTC getirisi) [kripto; hisse için ham getiri].
    Aynı (kaynak, sembol) 30 dk içinde bir kez sayılır (tekrarlayan gönderi şişirmesin). Fiyatı olmayan / piyasası kapalı olay atılır (uydurma yok).
  * stats(): kaynak başına n, ortalama net-olmayan alfa, isabet, SAAT-KÜMELİ t (aynı saatteki olaylar bağımsız sayılmaz).
  * update_multipliers(): ağırlık çarpanı [0.5, 1.5]; YALNIZ n>=30, >=8 farklı saat ve |t|>=2 ise kanıt yönünde 0.1 adım; kanıt yoksa
    çarpan 1.0'a geri döner (kanıtsız ayar kalıcı olmaz). Saatte bir.
Hiçbir kaynağı kapatmaz; yalnız ağırlığını [0.5, 1.5] bandında oynatır. Sonuç Darwin Ar-Ge günlüğüne ve /api/engine/source-scorecard'a yazılır.
"""
from __future__ import annotations

import json
import os
import statistics
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Optional

HORIZON_S = 2 * 3600
MIN_DIR = 0.3
MIN_STRENGTH = 0.4
DEDUP_S = 1800
PENDING_MAX = 3000
RESULTS_PER_SOURCE = 300
MIN_N = 30
MIN_HOURS = 8
MIN_T = 2.0
MULT_MIN, MULT_MAX, STEP = 0.5, 1.5, 0.1
UPDATE_EVERY_S = 3600


def _default_price(sym: str) -> Optional[float]:
    try:
        from services.market_feed.live_stream import live_trade_manager
        t = (getattr(live_trade_manager, "market_ticks", {}) or {}).get(sym)
        if isinstance(t, dict) and t.get("is_open") is not False:
            p = float(t.get("price") or 0.0)
            return p if p > 0 else None
    except Exception:
        pass
    return None


class SourceScorecard:
    def __init__(self, path: Optional[str] = None, price_fn: Optional[Callable[[str], Optional[float]]] = None):
        self._lock = threading.RLock()
        self.path = path or os.path.join(os.getcwd(), "data", "source_scorecard.json")
        self.price_fn = price_fn or _default_price
        self.state: Dict[str, Any] = {"pending": [], "results": {}, "mult": {}, "last_update": 0.0, "dedup": {}}
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                self.state.update(loaded)
        except Exception:
            pass

    # ── kayıt ─────────────────────────────────────────────────────────────────────────────────────
    def record(self, item: Dict[str, Any], now: Optional[float] = None) -> int:
        now = now if now is not None else time.time()
        d, st = float(item.get("direction") or 0.0), float(item.get("strength") or 0.0)
        if abs(d) < MIN_DIR or st < MIN_STRENGTH:
            return 0
        n = 0
        btc = None
        with self._lock:
            for sym in item.get("symbols") or []:
                key = f"{item.get('source')}|{sym}"
                if now - float(self.state["dedup"].get(key, -1e12)) < DEDUP_S:
                    continue
                p0 = self.price_fn(sym)
                if not p0:
                    continue
                if btc is None and str(sym).endswith("USDT"):
                    btc = self.price_fn("BTCUSDT")
                self.state["dedup"][key] = now
                self.state["pending"].append({"src": item.get("source"), "sym": sym, "dir": 1 if d > 0 else -1, "ts": now, "p0": p0,
                                              "b0": btc if str(sym).endswith("USDT") else None})
                n += 1
            self.state["pending"] = self.state["pending"][-PENDING_MAX:]
            if len(self.state["dedup"]) > 4000:
                cut = now - DEDUP_S
                self.state["dedup"] = {k: v for k, v in self.state["dedup"].items() if v > cut}
        return n

    def evaluate(self, now: Optional[float] = None) -> int:
        now = now if now is not None else time.time()
        done, keep = 0, []
        with self._lock:
            for ev in self.state["pending"]:
                age = now - ev["ts"]
                if age < HORIZON_S:
                    keep.append(ev)
                    continue
                if age > HORIZON_S + 3600:
                    continue                                    # geç kalmış değerlendirme: örnek atılır
                p1 = self.price_fn(ev["sym"])
                if not p1:
                    keep.append(ev) if age < HORIZON_S + 1800 else None
                    continue
                ret = (p1 / ev["p0"] - 1.0) * 100.0
                if ev.get("b0"):
                    b1 = self.price_fn("BTCUSDT")
                    if b1:
                        ret -= (b1 / ev["b0"] - 1.0) * 100.0
                    else:
                        keep.append(ev) if age < HORIZON_S + 1800 else None
                        continue
                rows = self.state["results"].setdefault(str(ev["src"]), [])
                rows.append([ev["ts"], round(ev["dir"] * ret, 4), ev["sym"]])
                self.state["results"][str(ev["src"])] = rows[-RESULTS_PER_SOURCE:]
                done += 1
            self.state["pending"] = keep
        if done:
            self.save()
        return done

    # ── istatistik / öğrenme ──────────────────────────────────────────────────────────────────────
    def stats(self, source: str) -> Dict[str, Any]:
        with self._lock:
            rows = list(self.state["results"].get(source) or [])
        n = len(rows)
        if not n:
            return {"n": 0, "level": "yetersiz"}
        vals = [r[1] for r in rows]
        by: Dict[int, List[float]] = {}
        for ts, v, _ in rows:
            by.setdefault(int(ts // 3600), []).append(v)
        hm = [statistics.fmean(v) for v in by.values()]
        t = None
        if len(hm) >= 3:
            sd = statistics.stdev(hm)
            t = round(statistics.fmean(hm) / (sd / len(hm) ** 0.5), 2) if sd > 1e-12 else None
        mean = statistics.fmean(vals)
        level = "ölçüldü" if (n >= MIN_N and len(hm) >= MIN_HOURS and t is not None and abs(t) >= MIN_T) else ("ipucu" if n >= 10 else "yetersiz")
        return {"n": n, "mean_alpha_pct": round(mean, 4), "hit_pct": round(100.0 * sum(1 for v in vals if v > 0) / n, 1),
                "hours": len(hm), "t": t, "level": level}

    def changes_since(self, ts: float) -> List[str]:
        with self._lock:
            return [c for t, c in (self.state.get("changes_log") or []) if t > ts]

    def multiplier(self, source: str) -> float:
        return float(self.state["mult"].get(source, 1.0))

    def update_multipliers(self, now: Optional[float] = None) -> List[str]:
        now = now if now is not None else time.time()
        if now - float(self.state.get("last_update", 0.0)) < UPDATE_EVERY_S:
            return []
        changes: List[str] = []
        with self._lock:
            self.state["last_update"] = now
            for src in list(self.state["results"].keys()):
                st = self.stats(src)
                cur = float(self.state["mult"].get(src, 1.0))
                if st["level"] == "ölçüldü":
                    new = cur + (STEP if st["mean_alpha_pct"] > 0 else -STEP)
                else:
                    new = cur + max(-STEP / 2, min(STEP / 2, 1.0 - cur))       # kanıt yok: 1.0'a dön
                new = round(max(MULT_MIN, min(MULT_MAX, new)), 3)
                if new != cur:
                    self.state["mult"][src] = new
                    changes.append(f"kaynak ağırlığı {src}: x{cur:g} -> x{new:g} ({st['level']}, n={st['n']}, t={st.get('t')})")
        if changes:
            with self._lock:
                log = self.state.setdefault("changes_log", [])
                log.extend([[now, c] for c in changes])
                self.state["changes_log"] = log[-60:]
        self.save()
        return changes

    def summary(self, top: int = 5) -> Dict[str, Any]:
        with self._lock:
            srcs = list(self.state["results"].keys())
            pend = len(self.state["pending"])
            mult = dict(self.state["mult"])
        rows = []
        for s in srcs:
            st = self.stats(s)
            rows.append({"source": s, "mult": mult.get(s, 1.0), **st})
        rows.sort(key=lambda r: r.get("mean_alpha_pct", 0.0), reverse=True)
        return {"pending": pend, "sources_scored": len(rows), "best": rows[:top], "worst": rows[-top:][::-1] if len(rows) > top else [],
                "all": rows, "rule": f"ağırlık yalnız n>={MIN_N}, >={MIN_HOURS} saat, |t|>={MIN_T} ile oynar; kanıt yoksa 1.0'a döner"}

    # ── kalıcılık ─────────────────────────────────────────────────────────────────────────────────
    def save(self) -> None:
        try:
            with self._lock:
                data = json.dumps(self.state, ensure_ascii=False)
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path) or ".", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(data)
            os.replace(tmp, self.path)
        except Exception:
            pass


source_scorecard = SourceScorecard()
