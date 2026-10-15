"""
KAÇIRILAN YÜKSELENLER DEFTERİ — "son 2 saatte en çok yükselenler neden podyumda değil?" (kanıt biriktiren izleme şeridi)
======================================================================================================================
Panel şeridi: son 2 saatte en çok yükselen varlıklar, her biri için podyum durumu ve ELENME NEDENLERİ (hangi kapı?).
Defter (kalıcı, data/missed_risers.json): ilk görüldüğü fiyat/neden kodları saklanır; 2 saat sonra gerçekleşen hareket ölçülür:
  * 'KAÇIRILDI'  : elendi ve sonraki 2 saatte hâlâ >= +HIT_PCT yükseldi (kapı pahalıya mal oldu)
  * 'DOĞRU'      : elendi ve sonraki 2 saatte <= +FLAT_PCT kaldı/düştü (kapı korudu)
Kapı bazlı istatistik YALNIZ 'tek engel' girişlerden (tek başına elenmeye yeten kapı) çıkar: eşik gevşetme önerisi ancak n >= MIN_N ve
isabetli-elenme oranı yüksekse üretilir (kanıtsız eşik değişmez). Öneri otomatik UYGULANMAZ; öğrenme yöneticisi/kullanıcı kararı içindir.
Saf mantık (ağ yok); fiyat/2s değişim girdileri dışarıdan verilir.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional

MIN_PCT_2H = 1.5          # şeride girmek için asgari 2 saatlik yükseliş %
TOP_N = 8
RESOLVE_AFTER_S = 2 * 3600.0
HIT_PCT, FLAT_PCT = 1.5, 0.5
MIN_N = 30                # kapı önerisi için asgari çözülmüş 'tek engel' örneği
KEEP_S = 7 * 86400.0
MAX_ENTRIES = 600
DEDUP_S = 3 * 3600.0      # aynı sembol bu süre içinde tekrar deftere yazılmaz
SAVE_EVERY_S = 60.0

GATE_LABELS = {
    "CHG": "Değişim tavanı", "RSI": "RSI tavanı", "WICK": "İğne (kâr alma)", "POS": "Aralık tepesi", "RUNWAY": "Yol / duvar",
    "VOL": "Hacim", "CMF": "Para çıkışı", "FLOW": "Alım akışı kanıtı", "GREEN": "Kısa vade yön", "TRAP": "Dağıtım tuzağı",
    "TAPE": "Piyasa zayıf", "ACCEL": "İvme aşırı", "PANIC": "Günlük satış baskısı", "TIER": "Podyum eşiği altı", "MULTI": "Çoklu engel",
}


def reasons_for(row: Dict[str, Any]) -> List[Dict[str, str]]:
    """Satırın elenme nedenleri. DEVAM teşhisi varsa o; yoksa faz/rütbeden."""
    cf = row.get("cont_fail")
    if cf:
        return [dict(x) for x in cf]
    ph = row.get("momentum_phase")
    if ph == "PANIC_DUMP":
        return [{"code": "PANIC", "text": f"Günlük düşüş/satış baskısı (%{float(row.get('change_pct') or 0):+.1f}) — toparlanma henüz kanıtsız"}]
    if ph == "TRAP_DISTRIBUTION":
        return [{"code": "TRAP", "text": "Dağıtım tuzağı (taker satış baskın)"}]
    try:
        t = int(row.get("tier"))
    except (TypeError, ValueError):
        t = 0
    if t < 2:
        return [{"code": "TIER", "text": f"Podyum eşiğinin altında (rütbe {t}, faz {ph})"}]
    return []


def status_of(row: Dict[str, Any], reasons: List[Dict[str, str]]) -> str:
    return "ADAY" if not reasons else "ELENDİ"


class MissedRisers:
    def __init__(self, path: Optional[str] = None):
        self.path = path
        self._lock = threading.Lock()
        self.entries: List[Dict[str, Any]] = []
        self._last_save = 0.0
        self._dirty = False
        self._load()

    # ── kalıcılık ────────────────────────────────────────────────────────────────
    def _load(self) -> None:
        try:
            if self.path and os.path.exists(self.path):
                with open(self.path, "r", encoding="utf-8") as fh:
                    now = time.time()
                    self.entries = [e for e in (json.load(fh) or []) if now - float(e.get("ts", 0)) <= KEEP_S][-MAX_ENTRIES:]
        except Exception:
            self.entries = []

    def save(self) -> None:
        if not self.path:
            return
        with self._lock:
            snap = list(self.entries)
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.path) or ".", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(snap, fh, ensure_ascii=False)
            os.replace(tmp, self.path)
            self._last_save, self._dirty = time.time(), False
        except Exception:
            pass

    # ── güncelleme ───────────────────────────────────────────────────────────────
    def update(self, rows: List[Dict[str, Any]], now: Optional[float] = None) -> Dict[str, Any]:
        """rows: canlı matris satırları (mtf_raw.chg_2h, price, momentum_phase, tier, cont_fail ...). Dönen: panel yükü."""
        now = now if now is not None else time.time()
        price = {str(r.get("symbol")): float(r.get("price") or 0.0) for r in rows}
        cands = []
        for r in rows:
            c2 = (r.get("mtf_raw") or {}).get("chg_2h")
            if c2 is None or c2 < MIN_PCT_2H or not (r.get("price") or 0) > 0:
                continue
            cands.append((float(c2), r))
        cands.sort(key=lambda x: -x[0])
        items = []
        for c2, r in cands[:TOP_N]:
            rs = reasons_for(r)
            st = status_of(r, rs)
            items.append({
                "symbol": r.get("symbol"), "market": r.get("market"), "price": r.get("price"), "pct_2h": round(c2, 2),
                "pct_day": r.get("change_pct"), "status": st, "phase": r.get("momentum_phase"), "tier": r.get("tier"),
                "badge": r.get("badge"), "reasons": rs, "breakout_try": bool(r.get("breakout_try")),
                "rsi": r.get("rsi"), "vol": r.get("volume_ratio"),
                "band": ({k: (r.get("band") or {}).get(k) for k in ("vol_d", "k_vol", "scale", "tape", "btc_adj", "src")}
                         if r.get("band") else None),
            })
        resolved_now = []
        with self._lock:
            seen = {e["sym"]: e["ts"] for e in self.entries}
            for it in items:
                if it["status"] != "ELENDİ" or now - seen.get(it["symbol"], 0.0) < DEDUP_S:
                    continue
                codes = [x["code"] for x in it["reasons"]]
                self.entries.append({"sym": it["symbol"], "ts": now, "px0": it["price"], "pct2h": it["pct_2h"], "codes": codes,
                                     "sole": codes[0] if len(codes) == 1 else "MULTI", "phase": it["phase"], "after": None})
                self._dirty = True
            for e in self.entries:
                if e["after"] is None and now - e["ts"] >= RESOLVE_AFTER_S:
                    px = price.get(e["sym"])
                    if px and px > 0 and e["px0"]:
                        e["after"] = round((px / e["px0"] - 1.0) * 100.0, 3)
                        resolved_now.append(dict(e))
                        self._dirty = True
            self.entries = [e for e in self.entries if now - e["ts"] <= KEEP_S][-MAX_ENTRIES:]
        for it in items:                      # şerit satırına defter sonucu (varsa) eklenir
            hist = self.last_for(it["symbol"])
            if hist:
                it["since_seen_pct"] = None if not hist["px0"] else round((it["price"] / hist["px0"] - 1.0) * 100.0, 2)
                it["first_seen_ago_min"] = int((now - hist["ts"]) / 60.0)
                it["verdict"] = self.verdict(hist["after"])
        if self._dirty and now - self._last_save >= SAVE_EVERY_S:
            self.save()
        self._announce(resolved_now)
        return {"items": items, "gates": self.gate_stats(now), "min_pct_2h": MIN_PCT_2H, "min_n": MIN_N, "updated": int(now)}

    @staticmethod
    def verdict(after: Optional[float]) -> Optional[str]:
        if after is None:
            return None
        return "KAÇIRILDI" if after >= HIT_PCT else ("DOĞRU" if after <= FLAT_PCT else "BELİRSİZ")

    def last_for(self, sym: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            for e in reversed(self.entries):
                if e["sym"] == sym:
                    return dict(e)
        return None

    def gate_stats(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        """Kapı bazlı kanıt (yalnız çözülmüş 'tek engel' girişler). Öneri yalnız n >= MIN_N."""
        with self._lock:
            done = [e for e in self.entries if e["after"] is not None]
        by: Dict[str, List[float]] = {}
        for e in done:
            by.setdefault(e["sole"], []).append(e["after"])
        out = []
        for code, vals in by.items():
            n = len(vals)
            hit = sum(1 for v in vals if v >= HIT_PCT)
            avg = sum(vals) / n
            rate = hit / n
            if n < MIN_N:
                rec = f"kanıt birikiyor {n}/{MIN_N}"
            elif code == "MULTI":
                rec = "tek kapı değil — gevşetme önerilmez"
            elif rate >= 0.5 and avg >= HIT_PCT:
                rec = "GEVŞETME ADAYI (kapı pahalıya mal oluyor)"
            elif rate <= 0.25:
                rec = "kapı doğru çalışıyor — dokunma"
            else:
                rec = "belirsiz — izlemeye devam"
            out.append({"code": code, "label": GATE_LABELS.get(code, code), "n": n, "missed": hit, "rate": round(rate, 2),
                        "avg_after": round(avg, 2), "advice": rec})
        out.sort(key=lambda g: -g["n"])
        return out

    def _announce(self, resolved: List[Dict[str, Any]]) -> None:
        """Kaçırılan (elendi ama sonra yükseldi) satırlar düşünce akışına yazılır (panel + admin aynı akışı görür)."""
        for e in resolved:
            if self.verdict(e["after"]) != "KAÇIRILDI":
                continue
            try:
                from services.engine.bot_thought_stream import bot_thought_stream
                codes = ", ".join(GATE_LABELS.get(c, c) for c in e["codes"]) or "?"
                bot_thought_stream.add_throttled(
                    "🔍 KAÇIRILAN YÜKSELEN", e["sym"],
                    f"{e['sym']} elendiğinde (2sa %{e['pct2h']:+.1f}) engel: {codes}. Sonraki 2 saatte %{e['after']:+.1f} daha yükseldi — kapı kanıtı deftere işlendi.",
                    "WARNING", cooldown_sec=3600, category_cooldown_sec=120)
            except Exception:
                pass


missed_risers = MissedRisers(os.path.join(os.getcwd(), "data", "missed_risers.json"))
