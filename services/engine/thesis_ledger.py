"""
TEZ DEFTERİ — her kâğıt/otonom girişin "geçersizlik koşulları" ve hangisinin ne zaman bozulduğu (18 Eki 2026; wtfibought'un
'invalidation condition' fikrinden uyarlandı)
==================================================================================================================
Giriş anında tahtadaki satırdan (DYL ile aynı kaynak) tezin dayandığı koşullar çıkarılır; koşul yalnız girişte SAĞLANIYORSA eklenir
(sağlanmayan koşulun 'bozulması' anlamsız). Pozisyon açıkken her tahta turunda koşullar izlenir; ilk bozulma anı, o anki fiyat ve
kâr yüzdesi yazılır. Kapanışta sonuç eklenir. Bu modül ÇIKIŞ VERMEZ ve eşik değiştirmez: yalnız ölçer.
Soru: "koşul bozulduğunda çıksaydık ne olurdu?"  ->  exit_gain = (bozulma anı kâr% − maliyet) − gerçek net%.
exit_gain > 0: koşul bozulunca çıkmak, tutmaktan iyiymiş. Hüküm: n>=30, |t|>=2 VE deneme barajı (7 koşul: trial_bar).
Sabit eşikler (ayarlanmaz; veriye bakılıp kaydırılırsa kanıt sayılmaz).
"""
from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Dict, Iterable, List, Optional

from services.engine import trial_bar

PATH = os.path.join(os.getcwd(), "data", "thesis_ledger.json")
KEEP = 800
COST_PCT = 0.40            # gidiş-dönüş maliyet varsayımı (scale_arms ile aynı; kripto)
EVIDENCE_N, T_SIG = 30, 2.0

# koşul -> (girişte sağlanması gereken, bozulma testi). Satır alanları market_router/rank_bridge ile aynı.
COND_IDS = ("faz", "sıra", "yol", "yön", "hacim", "rsi", "geç_kalma")
COND_TEXT = {
    "faz": "momentum fazı girişteki fazdan farklı", "sıra": "tahta sırası ilk 10'dan çıktı", "yol": "gerçek yol %1.5 altına düştü",
    "yön": "piyasa yönü engeli açıldı (tape_block)", "hacim": "hacim oranı 0.8 altına düştü", "rsi": "RSI 78 üstüne çıktı",
    "geç_kalma": "varlık 'yükselmiş' (geç FOMO) oldu",
}


def _f(x: Any) -> Optional[float]:
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def conditions_for(row: Dict[str, Any]) -> List[str]:
    """Girişte SAĞLANAN koşullar (bozulabilecekler). Ölçülemeyen alan -> koşul eklenmez."""
    c: List[str] = []
    if row.get("momentum_phase"):
        c.append("faz")
    r = _f(row.get("rank_index"))
    if r is not None and r <= 10:
        c.append("sıra")
    rw = _f(row.get("runway_real"))
    if rw is not None and rw >= 2.5:
        c.append("yol")
    if row.get("tape_block") is False:
        c.append("yön")
    v = _f(row.get("volume_ratio"))
    if v is not None and v >= 1.2:
        c.append("hacim")
    rsi = _f(row.get("rsi"))
    if rsi is not None and rsi < 70:
        c.append("rsi")
    if row.get("is_late_fomo") is False:
        c.append("geç_kalma")
    return c


def broken(cond: str, entry: Dict[str, Any], row: Dict[str, Any]) -> bool:
    if cond == "faz":
        return bool(row.get("momentum_phase")) and row.get("momentum_phase") != entry.get("phase")
    if cond == "sıra":
        r = _f(row.get("rank_index"))
        return r is not None and r > 10
    if cond == "yol":
        rw = _f(row.get("runway_real"))
        return rw is not None and rw < 1.5
    if cond == "yön":
        return bool(row.get("tape_block"))
    if cond == "hacim":
        v = _f(row.get("volume_ratio"))
        return v is not None and v < 0.8
    if cond == "rsi":
        rsi = _f(row.get("rsi"))
        return rsi is not None and rsi >= 78
    if cond == "geç_kalma":
        return bool(row.get("is_late_fomo"))
    return False


def _t(xs: List[float]) -> Optional[float]:
    n = len(xs)
    if n < 3:
        return None
    m = sum(xs) / n
    var = sum((x - m) ** 2 for x in xs) / (n - 1)
    return round(m / (var ** 0.5 / n ** 0.5), 2) if var > 0 else None


class ThesisLedger:
    def __init__(self, path: str = PATH):
        self.path = path
        self._lock = threading.Lock()
        self.rows: Dict[str, Dict[str, Any]] = {}          # sembol -> son tahta satırı
        self.data: Dict[str, Any] = {"entries": {}}
        try:
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as fh:
                    self.data = json.load(fh)
        except Exception:
            self.data = {"entries": {}}

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            ents = self.data["entries"]
            if len(ents) > KEEP:
                for k in sorted(ents, key=lambda k: ents[k].get("ts", 0))[:len(ents) - KEEP]:
                    ents.pop(k, None)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, ensure_ascii=False)
            os.replace(tmp, self.path)
        except Exception:
            pass

    def open(self, pos: Any, now: Optional[float] = None) -> bool:
        """Giriş anı: tahtadaki son satırdan koşulları çıkarır. Satır yoksa kayıt açılmaz (uydurma yok)."""
        sym = str(getattr(pos, "symbol", "")).upper()
        row = self.rows.get(sym)
        if not row:
            return False
        conds = conditions_for(row)
        if not conds:
            return False
        with self._lock:
            self.data["entries"][str(pos.id)] = {
                "sym": sym, "ts": now or time.time(), "entry_price": float(getattr(pos, "entry_price", 0) or 0), "paper": bool(getattr(pos, "is_paper", False)),
                "entry": {"phase": row.get("momentum_phase"), "rank": row.get("rank_index"), "runway": row.get("runway_real"), "tape": row.get("tape"),
                          "vol": row.get("volume_ratio"), "rsi": row.get("rsi")},
                "conds": conds, "broken": {}, "closed": None}
            self._save()
        return True

    def observe(self, rows: Iterable[Dict[str, Any]], positions: Optional[Dict[str, Any]] = None, history: Optional[List[Dict[str, Any]]] = None,
                now: Optional[float] = None) -> None:
        now = now or time.time()
        for r in rows:
            s = str(r.get("symbol") or "").upper()
            if s:
                self.rows[s] = r
        with self._lock:
            changed = False
            for pid, e in self.data["entries"].items():
                if e.get("closed"):
                    continue
                pos = (positions or {}).get(pid)
                if pos is not None and str(getattr(pos, "status", "OPEN")) in ("OPEN", "PENDING_BROKER"):
                    row = self.rows.get(e["sym"])
                    px, ep = _f((row or {}).get("price")), e.get("entry_price") or 0
                    if row and px and ep > 0:
                        for c in e["conds"]:
                            if c not in e["broken"] and broken(c, e["entry"], row):
                                e["broken"][c] = {"ts": now, "price": px, "pnl_pct": round((px / ep - 1) * 100.0, 3), "text": COND_TEXT[c]}
                                changed = True
                    continue
                t = next((x for x in (history or []) if x.get("pos_id") == pid and not str(x.get("reason", "")).startswith("PARTIAL")), None)
                if t is not None:
                    cost_base = (e.get("entry_price") or 0) * (_f(t.get("quantity")) or 0)
                    net = _f(t.get("net_pnl"))
                    if cost_base > 0 and net is not None:
                        e["closed"] = {"ts": now, "net_pct": round(net / cost_base * 100.0, 3), "reason": t.get("reason")}
                        changed = True
                elif pos is None and now - e.get("ts", now) > 3 * 86400:
                    e["closed"] = {"ts": now, "net_pct": None, "reason": "KAYIP"}          # sonuç bulunamadı: hükme girmez
                    changed = True
            if changed:
                self._save()

    def report(self) -> Dict[str, Any]:
        ents = list(self.data["entries"].values())
        done = [e for e in ents if e.get("closed") and e["closed"].get("net_pct") is not None]
        out_c: Dict[str, Any] = {}
        for c in COND_IDS:
            has = [e for e in done if c in e["conds"]]
            br = [e for e in has if c in e["broken"]]
            ok = [e for e in has if c not in e["broken"]]
            gain = [(e["broken"][c]["pnl_pct"] - COST_PCT) - e["closed"]["net_pct"] for e in br]
            t = _t(gain)
            b = trial_bar.bar(t, len(COND_IDS))
            n = len(gain)
            verdict = "kanıt yok"
            if n >= EVIDENCE_N and t is not None:
                verdict = ("ÇIKIŞ KOŞULU ADAYI (bozulunca çıkmak daha iyi)" if (b["clears"] and sum(gain) > 0) else
                           "bozulma çıkışı ZARARLI" if (t <= -T_SIG) else "belirsiz")
            out_c[c] = {"text": COND_TEXT[c], "n_with": len(has), "n_broken": n,
                        "net_broken": round(sum(e["closed"]["net_pct"] for e in br) / n, 3) if n else None,
                        "net_intact": round(sum(e["closed"]["net_pct"] for e in ok) / len(ok), 3) if ok else None,
                        "exit_gain_mean": round(sum(gain) / n, 3) if n else None, "t": t, "bar": b, "verdict": verdict}
        return {"entries": len(ents), "closed": len(done), "open": sum(1 for e in ents if not e.get("closed")),
                "rule": f"hüküm n>={EVIDENCE_N} bozulan ve deneme barajı ({len(COND_IDS)} koşul: t>={trial_bar.required_t(len(COND_IDS)):.2f}); çıkış vermez",
                "conditions": out_c}


thesis_ledger = ThesisLedger()
