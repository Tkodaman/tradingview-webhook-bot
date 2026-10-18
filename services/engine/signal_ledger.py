"""
SİNYAL DEFTERİ — hangi fırsat sinyali gerçekten yükseliyor? (18 Eki 2026)
========================================================================
Bot üç ayrı mantıkla fırsat işaretliyordu (MUAZZAM uyarısı, FLASH, DYL podyumu) ve her biri diğerinden habersizdi. Bu defter her olayı
(MUAZZAM uyarısı, FLASH önerisi, GİRİŞE HAZIR geçişi) o anda DİĞER sinyallerin durumuyla birlikte kaydeder, 3 saat sonra gerçek 5 dk
mumlarıyla etiketler (önce +%4 net mi, -%2 stop mu; aynı mumda ikisi = stop) ve sinyal kümesine göre raporlar.
Karar kuralı: n>=30, >=3 farklı gün, |t|>=2 VE deneme barajı (trial_bar; küme sayısına göre). Kanıt yokken hiçbir kural/eşik değişmez.
Bu modül emir vermez. Etiketleme ağ çağrısı yapar: arka plan iş parçacığında, en çok 10 dakikada bir.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional

from services.engine import outcome_label as OL
from services.engine import trial_bar
from services.engine.signal_map import combo_of, signals_of

PATH = os.path.join(os.getcwd(), "data", "signal_ledger.json")
KEEP = 2000
DEDUP_S = 3600.0
TP, SL, COST, HOLD_MIN = 4.0, 2.0, 0.2, 180.0
RESOLVE_EVERY_S = 600.0
EVIDENCE_N, T_SIG, MIN_DAYS = 30, 2.0, 3
CLUSTERS = ("MUAZZAM", "FLASH", "PODYUM", "MUAZZAM+FLASH", "MUAZZAM+PODYUM", "FLASH+PODYUM", "MUAZZAM+FLASH+PODYUM")
BASE = "https://data-api.binance.vision/api/v3"
FIELDS = ("momentum_phase", "rank_index", "tier", "runway_real", "tape", "rsi", "volume_ratio", "xray_ratio", "change_pct", "cmf", "decision_gate")


def _fetch(symbol: str, ts: float, n: int) -> List[tuple]:
    url = f"{BASE}/klines?symbol={symbol}&interval=5m&startTime={int(ts * 1000) + 1}&limit={n}"
    with urllib.request.urlopen(url, timeout=20) as r:
        return [(int(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4])) for k in json.loads(r.read())]


def _t(xs: List[float]) -> Optional[float]:
    n = len(xs)
    if n < 3:
        return None
    m = sum(xs) / n
    var = sum((x - m) ** 2 for x in xs) / (n - 1)
    return round(m / (var ** 0.5 / n ** 0.5), 2) if var > 0 else None


class SignalLedger:
    def __init__(self, path: str = PATH, fetch: Callable[[str, float, int], List[tuple]] = _fetch):
        self.path, self._fetch = path, fetch
        self._lock = threading.Lock()
        self._busy = False
        self._last_resolve = 0.0
        self.data: Dict[str, Any] = {"events": []}
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as fh:
                    self.data = json.load(fh)
        except Exception:
            self.data = {"events": []}

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            self.data["events"] = self.data["events"][-KEEP:]
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, ensure_ascii=False)
            os.replace(tmp, self.path)
        except Exception:
            pass

    def record(self, kind: str, symbol: str, price: Any, row: Optional[Dict[str, Any]] = None, now: Optional[float] = None,
               extra: Optional[Dict[str, Any]] = None) -> bool:
        """Olay anında diğer sinyallerin durumu satırdan (köprü satırı) okunur; satır yoksa 'bilinmiyor' (uydurma yok)."""
        if os.environ.get("FEED_HEALTH_NO_THREAD") == "1" and self.path == PATH:
            return False                                   # test modu: gerçek deftere (data/signal_ledger.json) sentetik olay yazılmaz
        try:
            px = float(price)
        except (TypeError, ValueError):
            return False
        sym, now = str(symbol).upper(), now or time.time()
        if px <= 0 or not sym.endswith("USDT"):
            return False                                   # etiket kaynağı Binance USDT mumları
        with self._lock:
            for e in reversed(self.data["events"]):
                if now - e["ts"] > DEDUP_S:
                    break
                if e["kind"] == kind and e["symbol"] == sym:
                    return False
            snap = {k: row.get(k) for k in FIELDS} if row else {}
            snap.update(extra or {})
            sigs = signals_of(row) if row else []
            if kind in ("MUAZZAM", "FLASH") and kind not in sigs:
                sigs = [s for s in ("MUAZZAM", "FLASH", "PODYUM") if s in sigs or s == kind]       # olayın kendisi her zaman o sinyaldir
            ev = {"ts": round(now, 1), "kind": kind, "symbol": sym, "price": px, "row_known": bool(row),
                  "signals": sigs, "podium": bool(row and row.get("podium_eligible") and not row.get("is_late_fomo")),
                  "late": bool(row and row.get("is_late_fomo")), "snap": snap, "outcome": None}
            self.data["events"].append(ev)
            self._save()
        return True

    def resolve(self, now: Optional[float] = None) -> int:
        now = now or time.time()
        with self._lock:
            todo = [e for e in self.data["events"] if e.get("outcome") is None and now - e["ts"] > HOLD_MIN * 60 + 300]
        n = 0
        for e in todo[:40]:
            try:
                c = self._fetch(e["symbol"], e["ts"], int(HOLD_MIN / 5) + 1)
            except Exception:
                continue
            lab = OL.label_path(e["price"], c, TP, SL, COST, HOLD_MIN)
            if lab:
                e["outcome"] = {k: lab[k] for k in ("outcome", "net_pct", "minutes", "mfe_pct", "mae_pct")}
                n += 1
            time.sleep(0.08)
        if n:
            with self._lock:
                self._save()
        return n

    def maybe_resolve_async(self, now: Optional[float] = None) -> None:
        now = now or time.time()
        if self._busy or now - self._last_resolve < RESOLVE_EVERY_S or (os.environ.get("FEED_HEALTH_NO_THREAD") == "1" and self.path == PATH):
            return
        self._busy, self._last_resolve = True, now

        def _run():
            try:
                self.resolve()
            finally:
                self._busy = False
        threading.Thread(target=_run, daemon=True).start()

    def report(self) -> Dict[str, Any]:
        ev = list(self.data["events"])
        done = [e for e in ev if e.get("outcome")]
        be = OL.breakeven_hit_rate(TP, SL, COST)

        def stat(sel: List[Dict[str, Any]]) -> Dict[str, Any]:
            n = len(sel)
            if not n:
                return {"n": 0}
            nets = [e["outcome"]["net_pct"] for e in sel]
            tp = sum(1 for e in sel if e["outcome"]["outcome"] == "TP")
            t = _t(nets)
            days = len({int(e["ts"] // 86400) for e in sel})
            b = trial_bar.bar(t, len(CLUSTERS))
            v = "kanıt yok"
            if n >= EVIDENCE_N and days >= MIN_DAYS and t is not None:
                v = "POZİTİF (kâğıda bağlamaya aday)" if (b["clears"] and sum(nets) > 0) else ("NEGATİF" if t <= -T_SIG else "belirsiz")
            return {"n": n, "tp": tp, "sl": sum(1 for e in sel if e["outcome"]["outcome"] == "SL"), "hit_pct": round(100.0 * tp / n, 1),
                    "net_mean": round(sum(nets) / n, 3), "t": t, "days": days, "bar": b, "verdict": v}

        by_kind = {k: stat([e for e in done if e["kind"] == k]) for k in ("MUAZZAM", "FLASH", "HAZIR")}
        by_cluster = {c: stat([e for e in done if "+".join(e.get("signals") or []) == c]) for c in CLUSTERS}
        none = stat([e for e in done if not e.get("signals")])
        # 'habersizlik' ölçüsü: MUAZZAM uyarısı verildiğinde DİĞER sinyaller ne durumdaydı?
        mu = [e for e in ev if e["kind"] == "MUAZZAM" and e.get("row_known")]
        conc = {"muazzam_events": len(mu),
                "also_flash": sum(1 for e in mu if "FLASH" in (e.get("signals") or [])),
                "also_podium": sum(1 for e in mu if e.get("podium")),
                "router_called_late": sum(1 for e in mu if e.get("late"))}
        return {"events": len(ev), "labeled": len(done), "pending": len(ev) - len(done), "breakeven_hit_pct": round(100 * be, 1),
                "label": f"önce +%{TP:g} net mi, -%{SL:g} stop mu; {HOLD_MIN:g} dk; maliyet %{COST:g}", "by_kind": by_kind, "by_cluster": by_cluster,
                "no_signal_at_event": none, "concordance": conc,
                "rule": f"hüküm n>={EVIDENCE_N}, >={MIN_DAYS} gün, deneme barajı ({len(CLUSTERS)} küme: t>={trial_bar.required_t(len(CLUSTERS)):.2f}); kanıt yokken kural/eşik değişmez"}


signal_ledger = SignalLedger()
