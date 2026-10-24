"""
TAHTA ÖĞRENİCİ — yarış listesinin kendi sonuçlarından SÜREKLİ ve OTOMATİK öğrenme (Darwinist döngü)
===================================================================================================
Döngü (öğrenme yöneticisi 10 dk'da bir çağırır; elle hiçbir şey tetiklenmez):
  1. TOPLA (collect, ağ): board_recorder'ın yazdığı anlık görüntülerden süresi dolanları (>= hold + tampon) seyrelt, Binance 5 dk mumlarıyla
     YOL-BAĞIMLI etiketle (önce TP mi SL mi; aynı mumda ikisi = SL) ve data/board_labels.jsonl'e yaz. Her örnek (hedef, stop) IZGARASI ile etiketlenir.
  2. ÖĞREN (learn, saf): son etiketlerden
       a) HÜCRE AYARI (cell_adj): faz / kalıcılık / gerçek yol / seans / piyasa yönü hücrelerinde n >= 30 ve KANITLI (Wilson sınırı başabaş isabetin
          dışında) ise puan ayarı: kanıtlı kötü -3, kanıtlı iyi +2; toplam [-6, +4]. Hücre ASLA tamamen kapatılmaz (keşif sürer, Darwinist:
          kötü hücre elenmez, yalnız geride kalır; kanıt değişirse ayar kendiliğinden kalkar).
       b) ÇIKIŞ ÇİFTİ (exit_tp_scale / exit_sl_scale): ızgarada net getirisi (4,2) tabanından eşleştirilmiş anlamlı iyi (t >= 1.64, fark >= 0.10, n >= 60)
          çift varsa ölçekler ona doğru en çok 0.1 adımla kayar.
       c) DEVAM eşik düğmesi (cont_slack): arena kanıtı yetersizse tahta etiketlerinden (DEVAM vs diğer podyum-uygun fazlar) aynı sınırlı kuralla.
  3. Karar ve kanıt `history`'ye yazılır (learning_governor). Kanıt yetersizse HİÇBİR ŞEY değişmez; dosya yoksa/bozuksa varsayılanlarla çalışır.
Router tarafında tek tüketici: hücre ayarı `cell_points()` (kırpılmış, hata = 0). Ticaret hattı bu modül çökse de etkilenmez.
"""
from __future__ import annotations

import json
import os
import statistics
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from services.engine import outcome_label as OL
from services.engine import trial_bar as TB

HOLD_MIN = 180.0
COST_PCT = 0.2
BUFFER_S = 600.0                 # süre dolduktan sonra mum verisinin yerleşmesi için tampon
THIN_GAP_S = 1800.0
MAX_PER_RUN = 60
LABEL_WINDOW = 3000
CELL_MIN_N = 30
# Etiketler birbirine bağlı (aynı varlık dakikalar arayla tekrar tekrar etiketlenir): satır sayısı bağımsız kanıt DEĞİLDİR.
# Hücre ayarı için kanıt en az bu kadar FARKLI saate ve FARKLI güne yayılmalı (canlıda phase=PANIC_DUMP +2 puanı tek bir 2 saatlik
# çöküşün 72 satırından doğmuştu: 3 saat, 1 gün; 17 Eki 2026 denetimi).
CELL_MIN_HOURS = 8
CELL_MIN_DAYS = 3
CELL_MIN_CLUSTERS = 30           # sembol-gün kümesi (bağımsız kanıt)
ADJ_BAD, ADJ_GOOD, ADJ_MIN, ADJ_MAX = -3.0, 2.0, -6.0, 4.0
EXIT_MIN_N, EXIT_MIN_T, EXIT_MIN_GAIN, EXIT_STEP = 60, 1.64, 0.10, 0.1
BAD_FETCH_SHARE = 0.5

# Hücre ayarında kullanılan boyutlar: router'ın puanlama anında BİLDİĞİ alanlar (sıra/rank_delta döngüsel olurdu, kullanılmaz).
ADJ_DIMS = ("phase", "persist", "runway", "sess", "tape")


def _b(v: Any, edges: Tuple[float, ...], labels: Tuple[str, ...]) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "?"
    if f != f:
        return "?"
    for e, lab in zip(edges, labels):
        if f < e:
            return lab
    return labels[-1]


def session_of(ts: float) -> str:
    """TSİ seansı: gece 23-07, sabah 07-12, öğle 12-16, ABD 16-23."""
    h = (time.gmtime(ts).tm_hour + 3) % 24
    return "gece" if (h >= 23 or h < 7) else ("sabah" if h < 12 else ("öğle" if h < 16 else "abd"))


def dims_of(row: Dict[str, Any]) -> Dict[str, str]:
    """Anlık görüntü / canlı satırdan hücre boyutları. Alan adları board_recorder satırıyla AYNIDIR (tek kaynak)."""
    return {
        "phase": str(row.get("phase") or "?"),
        "persist": _b(row.get("persist_s"), (120.0, 300.0), ("<2dk", "2-5dk", "5dk+")),
        "runway": _b(row.get("runway_real"), (3.0, 5.0, 7.0), ("<3", "3-5", "5-7", "7+")),
        "sess": session_of(float(row.get("ts") or time.time())),
        "tape": str(row.get("tape") or "?"),
    }


def cell_points(dims: Dict[str, str], cell_adj: Optional[Dict[str, float]] = None) -> float:
    """Canlı satır için toplam hücre puanı [ADJ_MIN, ADJ_MAX]. cell_adj verilmezse öğrenilmiş parametrelerden okunur. Hata/yok = 0."""
    try:
        if cell_adj is None:
            from services.engine import learned_params
            cell_adj = learned_params.get_cell_adj()
        tot = sum(float(cell_adj.get(f"{d}={dims.get(d)}", 0.0)) for d in ADJ_DIMS)
        return max(ADJ_MIN, min(ADJ_MAX, tot))
    except Exception:
        return 0.0


# ── saf öğrenme ────────────────────────────────────────────────────────────────────────────────────
def learn_cells(labels: List[Dict[str, Any]], cost_pct: float = COST_PCT) -> Tuple[Dict[str, float], Dict[str, Any]]:
    """Hücre -> puan ayarı. Kanıt: taban çift (4,2) etiketi; başabaş isabet = kayıp/(kazanç+kayıp). n < CELL_MIN_N hücre yok sayılır."""
    tp, sl = OL.BASE_PAIR
    be = OL.breakeven_hit_rate(tp, sl, cost_pct)
    cells: Dict[str, List[Tuple[str, float]]] = {}
    when: Dict[str, List[float]] = {}
    who: Dict[str, List[Tuple[Any, int]]] = {}
    for r in labels:
        g = (r.get("grid") or {}).get(OL.pair_key(tp, sl))
        if not g:
            continue
        for d in ADJ_DIMS:
            key = f"{d}={(r.get('dims') or {}).get(d, '?')}"
            cells.setdefault(key, []).append((g[0], float(g[1])))
            when.setdefault(key, []).append(float(r.get("ts") or 0.0))
            who.setdefault(key, []).append((r.get("sym"), int(float(r.get("ts") or 0.0) // 86400)))
    adj: Dict[str, float] = {}
    ev: Dict[str, Any] = {"breakeven_pct": round(100 * be, 1), "cells": {}, "thin_cells": {}}
    for k, lst in cells.items():
        n = len(lst)
        if n < CELL_MIN_N or k.endswith("=?"):
            continue
        hours = len({int(t // 3600) for t in when[k]})
        days = len({int(t // 86400) for t in when[k]})
        if hours < CELL_MIN_HOURS or days < CELL_MIN_DAYS:
            ev["thin_cells"][k] = {"n": n, "hours": hours, "days": days}      # satır çok ama bağımsız kanıt az: ayar verilmez
            continue
        # KANIT KAPISI (23 Eki 2026): küme t'si deneme barajını geçmeli; satır sayısı/2 gün yetmez (hücreler her gün pencere sınırında yer değiştiriyordu)
        cm: Dict[Any, List[float]] = {}
        for (_, x), w in zip(lst, who[k]):
            cm.setdefault(w, []).append(x)
        cmv = [statistics.fmean(v) for v in cm.values()]
        t_cl = None
        if len(cmv) >= 3:
            if statistics.pstdev(cmv) > 1e-12:
                t_cl = statistics.fmean(cmv) / (statistics.stdev(cmv) / (len(cmv) ** 0.5))
            elif abs(statistics.fmean(cmv)) > 1e-12:
                t_cl = 99.0 if statistics.fmean(cmv) > 0 else -99.0      # sıfır dağılım: her küme aynı sonuç
        req_t = TB.required_t(max(1, len(cells)))
        if len(cmv) < CELL_MIN_CLUSTERS or t_cl is None or abs(t_cl) < req_t:
            ev["thin_cells"][k] = {"n": n, "hours": hours, "days": days, "clusters": len(cmv), "t": None if t_cl is None else round(t_cl, 2), "required_t": req_t}
            continue
        wins = sum(1 for o, _ in lst if o == "TP")
        avg = statistics.fmean(x for _, x in lst)
        lo = OL.wilson_lower(wins, n)
        hi = 1.0 - OL.wilson_lower(n - wins, n)                  # isabet oranının üst sınırı
        if hi < be and avg < 0:
            adj[k] = ADJ_BAD
        elif lo > be and avg > 0:
            adj[k] = ADJ_GOOD
        ev["cells"][k] = {"n": n, "hours": hours, "days": days, "hit_pct": round(100.0 * wins / n, 1), "lo_pct": round(100 * lo, 1), "hi_pct": round(100 * hi, 1),
                          "avg_net": round(avg, 3), "adj": adj.get(k, 0.0)}
    ev["n_labels"] = len(labels)
    return adj, ev


def _clustered(diffs_by_ts: List[Tuple[float, float]]) -> Tuple[Optional[float], Optional[float], int, int]:
    """(ort fark, t, saat sayısı, gün sayısı). t SAAT ortalamaları üzerinden: üst üste binen etiketler bağımsız sayılmaz."""
    by: Dict[int, List[float]] = {}
    for ts, d in diffs_by_ts:
        by.setdefault(int(ts // 3600), []).append(d)
    hm = [statistics.fmean(v) for v in by.values()]
    days = len({int(ts // 86400) for ts, _ in diffs_by_ts})
    if len(hm) < 3:
        return None, None, len(hm), days
    m = statistics.fmean(hm)
    sd = statistics.stdev(hm)
    return m, (None if sd <= 1e-12 else m / (sd / (len(hm) ** 0.5))), len(hm), days


def learn_exit_scales(labels: List[Dict[str, Any]], cur_tp: float, cur_sl: float, bounds_tp: Tuple[float, float],
                      bounds_sl: Tuple[float, float]) -> Tuple[Optional[Tuple[float, float]], Dict[str, Any]]:
    """Izgarada taban (4,2)'ye göre SAAT-KÜMELİ anlamlı iyi çift varsa ölçeklere doğru küçük adım; anlamlı çift YOKSA ölçekler 1.0'a
    doğru geri döner (kanıtsız karar kalıcı olmaz). (yeni_tp_scale, yeni_sl_scale) | None.
    Neden: exit_tp_scale 1.5 / sl 1.25, 15 Eki'deki tek çöküş-toparlanmanın 3 saatlik etiketlerinden doğdu (tüm çiftler +%1.6..+2.9);
    sonraki 30 saatte hiçbir çift tabandan farklı değildi (hepsi -%0.33) ve karar geri alınmıyordu."""
    base_k = OL.pair_key(*OL.BASE_PAIR)
    rows = [(float(r.get("ts") or 0.0), r["grid"]) for r in labels if r.get("grid") and base_k in r["grid"]]
    ev: Dict[str, Any] = {"n": len(rows), "tp_scale": cur_tp, "sl_scale": cur_sl}
    if len(rows) < EXIT_MIN_N:
        ev["why"] = f"yetersiz kanıt (n={len(rows)} < {EXIT_MIN_N})"
        return None, ev
    best, best_mean, stats = None, 0.0, {}
    for tp in OL.GRID_TP:
        for sl in OL.GRID_SL:
            k = OL.pair_key(tp, sl)
            if k == base_k:
                continue
            d = [(ts, g[k][1] - g[base_k][1]) for ts, g in rows if k in g]
            if len(d) < EXIT_MIN_N:
                continue
            m, t, hours, days = _clustered(d)
            stats[k] = {"mean": None if m is None else round(m, 4), "t": None if t is None else round(t, 3), "hours": hours, "days": days}
            if (t is not None and t >= EXIT_MIN_T and m >= EXIT_MIN_GAIN and m > best_mean
                    and hours >= CELL_MIN_HOURS and days >= CELL_MIN_DAYS):
                best, best_mean = (tp, sl), m
    ev["pairs"] = stats
    step = lambda cur, tgt: round(cur + max(-EXIT_STEP, min(EXIT_STEP, tgt - cur)), 4)
    if best is None:
        new = (step(cur_tp, 1.0), step(cur_sl, 1.0))
        if new == (cur_tp, cur_sl):
            ev["why"] = "taban (4,2) çiftinden anlamlı (saat-kümeli, 8+ saat/2+ gün) iyi çift yok; ölçekler zaten 1.0"
            return None, ev
        ev["why"] = "taban (4,2) çiftinden anlamlı (saat-kümeli, 8+ saat/2+ gün) iyi çift yok -> kanıtsız ölçekler 1.0'a dönüyor"
        return new, ev
    tgt_tp = max(bounds_tp[0], min(bounds_tp[1], best[0] / OL.BASE_PAIR[0]))
    tgt_sl = max(bounds_sl[0], min(bounds_sl[1], best[1] / OL.BASE_PAIR[1]))
    new = (step(cur_tp, tgt_tp), step(cur_sl, tgt_sl))
    if new == (cur_tp, cur_sl):
        ev["why"] = "ölçekler zaten hedefte"
        return None, ev
    ev["why"] = f"çift {best[0]:g}/{best[1]:g} tabandan +{best_mean:.3f} (saat-kümeli t>={EXIT_MIN_T}) -> ölçek hedefi {tgt_tp:.2f}/{tgt_sl:.2f}"
    return new, ev


def as_cont_rows(labels: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """tune_cont_slack biçimi: yalnız podyum-uygun satırlar (DEVAM'ın doğru karşılaştırma grubu = diğer podyum-uygun fazlar)."""
    base_k = OL.pair_key(*OL.BASE_PAIR)
    out = []
    for r in labels:
        g = (r.get("grid") or {}).get(base_k)
        if g and r.get("podium"):
            out.append({"learn": True, "net_pct": float(g[1]), "probe": False, "feat": {"phase": r.get("phase")}})
    return out


# ── toplama (ağ) ───────────────────────────────────────────────────────────────────────────────────
def _fam_of(r: Dict[str, Any]) -> Optional[str]:
    try:
        from services.engine.strategy_tournament import family_of
        return family_of(r)
    except Exception:
        return None


def _binance_candles(symbol: str, ts: float, n: int) -> List[OL.Candle]:
    import requests
    r = requests.get("https://data-api.binance.vision/api/v3/klines",
                     params={"symbol": symbol, "interval": "5m", "startTime": int(ts * 1000) + 1, "limit": n}, timeout=20)
    r.raise_for_status()
    return [(int(k[0]), float(k[1]), float(k[2]), float(k[3]), float(k[4])) for k in r.json()]


class BoardLearner:
    def __init__(self, snap_path: Optional[str] = None, label_path: Optional[str] = None, state_path: Optional[str] = None,
                 fetch_fn: Optional[Callable[[str, float, int], List[OL.Candle]]] = None):
        d = os.path.join(os.getcwd(), "data")
        self.snap_path = snap_path or os.path.join(d, "board_snapshots.jsonl")
        self.label_path = label_path or os.path.join(d, "board_labels.jsonl")
        self.state_path = state_path or os.path.join(d, "board_learner_state.json")
        self.fetch = fetch_fn or _binance_candles
        self._lock = threading.Lock()
        self.state: Dict[str, Any] = {"watermark": 0.0, "last": {}, "labeled": 0, "runs": 0, "failed": 0, "last_run": 0.0}
        try:
            if os.path.exists(self.state_path):
                with open(self.state_path, "r", encoding="utf-8") as fh:
                    self.state.update(json.load(fh) or {})
        except Exception:
            pass

    # -- dosyalar
    def _read_snaps(self, since: float, until: float) -> List[Dict[str, Any]]:
        rows = []
        for p in (self.snap_path + ".1", self.snap_path):
            if not os.path.exists(p):
                continue
            with open(p, "r", encoding="utf-8") as fh:
                for line in fh:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if since < r.get("ts", 0) <= until and (r.get("price") or 0) > 0:
                        rows.append(r)
        rows.sort(key=lambda r: r["ts"])
        return rows

    def read_labels(self, limit: int = LABEL_WINDOW) -> List[Dict[str, Any]]:
        if not os.path.exists(self.label_path):
            return []
        out: List[Dict[str, Any]] = []
        with open(self.label_path, "r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
        return out[-limit:]

    def _save_state(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.state_path) or ".", exist_ok=True)
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.state, fh)
            os.replace(tmp, self.state_path)
        except Exception:
            pass

    # -- toplama
    def collect(self, now: Optional[float] = None, max_n: int = MAX_PER_RUN, hold_min: float = HOLD_MIN, cost_pct: float = COST_PCT) -> Dict[str, Any]:
        """Süresi dolan anlık görüntüleri etiketler (ağ: iş parçacığında çağırın). Dönen özet. Hata sessiz."""
        now = now if now is not None else time.time()
        res = {"labeled": 0, "skipped_thin": 0, "failed": 0, "considered": 0}
        with self._lock:
            try:
                until = now - hold_min * 60.0 - BUFFER_S
                rows = self._read_snaps(float(self.state.get("watermark", 0.0)), until)
                last: Dict[str, float] = self.state.setdefault("last", {})
                new_wm = float(self.state.get("watermark", 0.0))
                out_rows: List[Dict[str, Any]] = []
                tried: Dict[str, float] = {}
                attempted = 0
                for r in rows:
                    if attempted >= max_n:
                        break
                    new_wm = r["ts"]
                    res["considered"] += 1
                    k = f"{r['symbol']}|{r.get('phase')}"
                    if (k in last and r["ts"] - last[k] < THIN_GAP_S) or (k in tried and r["ts"] - tried[k] < THIN_GAP_S):
                        res["skipped_thin"] += 1
                        continue
                    tried[k] = r["ts"]          # başarısız olsa da aynı turda aynı (sembol, faz) için tekrar denenmez
                    attempted += 1
                    try:
                        c = self.fetch(r["symbol"], r["ts"], int(hold_min / 5) + 1)
                    except Exception:
                        res["failed"] += 1
                        continue
                    grid = OL.label_grid(float(r["price"]), c, cost_pct, hold_min)
                    last[k] = r["ts"]
                    if grid is None:
                        continue
                    base = grid[OL.pair_key(*OL.BASE_PAIR)]
                    # konsey 24 Eki (S5): çıkıştan bağımsız tam yol (180 dk mfe/mae, ham getiri) + temel çiftte aynı mumda TP&SL belirsizliği
                    # kayda girer; böylece yeni çıkış/erken takip kuralları mum yeniden çekmeden sınanabilir
                    try:
                        _raw = OL.label_path(float(r["price"]), c, 1e9, 1e9, 0.0, hold_min) or {}
                        _bp = OL.label_path(float(r["price"]), c, *OL.BASE_PAIR, cost_pct, hold_min) or {}
                    except Exception:
                        _raw, _bp = {}, {}
                    out_rows.append({"ts": r["ts"], "sym": r["symbol"], "phase": r.get("phase"), "tier": r.get("tier"), "podium": bool(r.get("podium")),
                                     "rank": r.get("rank"), "ready": bool(r.get("entry_ready")), "dims": dims_of(r), "out": base[0], "net": base[1], "grid": grid,
                                     "mfe": _raw.get("mfe_pct"), "mae": _raw.get("mae_pct"), "ret": _raw.get("net_pct"), "amb": bool(_bp.get("ambiguous")),
                                     "fam": _fam_of(r)})     # strateji turnuvası (MOM/DIP) ailesi: anlık görüntünün HAM değerlerinden
                    time.sleep(0.05)
                if attempted and (res["failed"] == attempted or (attempted >= 5 and res["failed"] / attempted >= BAD_FETCH_SHARE)):
                    return {**res, "note": "mum alımı büyük oranda başarısız: filigran ilerletilmedi (sonraki turda tekrar denenecek)"}
                if out_rows:
                    os.makedirs(os.path.dirname(self.label_path) or ".", exist_ok=True)
                    with open(self.label_path, "a", encoding="utf-8") as fh:
                        for o in out_rows:
                            fh.write(json.dumps(o, ensure_ascii=False, separators=(",", ":")) + "\n")
                res["labeled"] = len(out_rows)
                self.state["watermark"] = new_wm
                self.state["labeled"] = int(self.state.get("labeled", 0)) + len(out_rows)
                self.state["failed"] = int(self.state.get("failed", 0)) + res["failed"]
                self.state["runs"] = int(self.state.get("runs", 0)) + 1
                self.state["last_run"] = now
                if len(last) > 5000:                                   # sınırsız büyümesin: eski (>6 sa) anahtarları at
                    self.state["last"] = {k_: v for k_, v in last.items() if now - v < 6 * 3600}
                self._save_state()
            except Exception as e:
                res["error"] = str(e)
        return res


board_learner = BoardLearner()
