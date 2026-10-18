"""
STRATEJİ TURNUVASI (Darwin kendisiyle yarışır) — MOMENTUM mu, DİP DÖNÜŞÜ mü, yoksa NAKİT mi?
==============================================================================================
Kanıt (tools/late_gate_study.py, entry_exit_grid.py, darwin_meta_backtest.py; 60 çift x 21 gün, 2026-10-16):
  * Sabit bir giriş ailesi her dönemde kazanmıyor: ilk ~12 günde DİP dönüşü kârlı (+0.15..+0.22 net/işlem), MOMENTUM zararlı;
    son ~8 günde tersi (MOMENTUM +0.07..+0.22, DİP -0.33..-0.75). Kenar rejimle yer değiştiriyor.
  * 'Son 24 saatte kenarı pozitif olan aileye gir, ikisi de negatifse nakitte kal' (ileriye bakmadan) her zaman-açık
    ailelere göre toplam kaybı belirgin azalttı (-219 / -757 -> +116 toplam net puan) AMA son dönemde de negatif kaldı:
    KÂR KANITI DEĞİL, SAVUNMA (nakit) KANITI. Bu yüzden bu modül şimdilik GÖLGE modda: karar üretir ve gösterir, girişleri kapatmaz.
Canlı aile tanımları backtest'in YAKLAŞIĞIDIR (canlı tahtada 5 dk hacim ve taker oranı yok: router göreli hacmi ve XR kullanılır).
Saf fonksiyonlar (family_of / verdict); veri: board_learner etiketleri ('fam' alanı).
"""
from __future__ import annotations

import time
from typing import Any, Dict, Iterable, List, Optional

WINDOW_H = 24.0          # son 24 saatin sonucu kesinleşmiş etiketleri (backtest'te en iyi pencere)
MIN_N = 12               # aile başına asgari örnek; altı 'KANIT_YOK'
FAMILIES = ("MOM", "DIP")


def _f(v: Any) -> Optional[float]:
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def family_of(row: Dict[str, Any]) -> Optional[str]:
    """Tahta satırının aile etiketi (yoksa None). MOM: göreli güç + hacim + ölçülü yükseliş; DIP: aşırı satım + düşüş + alıcı baskısı."""
    chg, rsi, vol, rs4, xr = (_f(row.get(k)) for k in ("chg", "rsi", "vol", "rs_4h", "xr"))
    if None not in (chg, rsi, vol, rs4) and rs4 >= 1.0 and vol >= 2.0 and 1.8 < chg < 8.0 and rsi < 75.0:
        return "MOM"
    if None not in (chg, rsi) and rsi < 40.0 and chg < -2.0 and (xr is None or xr >= 1.0):
        return "DIP"
    return None


def verdict(labels: Iterable[Dict[str, Any]], now: Optional[float] = None, window_h: float = WINDOW_H, min_n: int = MIN_N) -> Dict[str, Any]:
    """Aile başına son pencere performansı ve duruş: MOM / DIP / NAKİT / KANIT_YOK.
    Etiketler board_learner'dan gelir; yalnız sonucu KESİNLEŞMİŞ satırlar dosyadadır (ileriye bakma yok)."""
    now = time.time() if now is None else now
    lo = now - window_h * 3600.0
    fam: Dict[str, List[float]] = {f: [] for f in FAMILIES}
    hits: Dict[str, int] = {f: 0 for f in FAMILIES}
    for r in labels:
        f = r.get("fam")
        ts = _f(r.get("ts"))
        net = _f(r.get("net"))
        if f in fam and ts is not None and ts >= lo and net is not None:
            fam[f].append(net)
            hits[f] += 1 if r.get("out") == "TP" else 0
    per = {}
    for f, v in fam.items():
        n = len(v)
        mean = round(sum(v) / n, 3) if n else None
        state = "KANIT_YOK" if n < min_n else ("KAZANIYOR" if mean > 0 else "KAYBEDİYOR")
        per[f] = {"n": n, "ort_net_%": mean, "isabet_%": round(hits[f] / n * 100, 1) if n else None, "durum": state}
    winners = [f for f in FAMILIES if per[f]["durum"] == "KAZANIYOR"]
    if all(per[f]["durum"] == "KANIT_YOK" for f in FAMILIES):
        stance, why = "KANIT_YOK", f"son {int(window_h)} saatte ailelerde yeterli kesinleşmiş örnek yok (asgari {min_n})"
    elif not winners:
        stance, why = "NAKİT", "ölçülen ailelerin son dönem kenarı negatif — nakit en güçlü pozisyon"
    elif len(winners) == 1:
        stance, why = winners[0], f"{winners[0]} ailesi son {int(window_h)} saatte pozitif kenarlı"
    else:
        best = max(winners, key=lambda f: per[f]["ort_net_%"])
        stance, why = best, f"iki aile de pozitif; {best} daha güçlü"
    return {"stance": stance, "why": why, "window_h": window_h, "families": per, "mode": "GÖLGE (girişleri kapatmaz)"}


def backfill_families(labels: List[Dict[str, Any]], snaps: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """'fam' alanı olmayan (aile etiketlemesinden ÖNCE yazılmış) etiketlere ailenin anlık görüntüden hesaplanması (saf).
    Eşleşme (ts, sembol) ile; eşleşmeyen etiket ailesiz kalır (uydurulmaz)."""
    need = {(round(float(L.get("ts") or 0), 1), L.get("sym")) for L in labels if "fam" not in L}
    if not need:
        return labels
    fams = {}
    for r in snaps:
        k = (round(float(r.get("ts") or 0), 1), r.get("symbol"))
        if k in need:
            fams[k] = family_of(r)
    out = []
    for L in labels:
        if "fam" not in L:
            k = (round(float(L.get("ts") or 0), 1), L.get("sym"))
            if k in fams:
                L = dict(L, fam=fams[k])
        out.append(L)
    return out


def _recent_snaps(path: str, since: float) -> List[Dict[str, Any]]:
    import json
    import os
    rows = []
    for p in (path + ".1", path):
        if not os.path.exists(p):
            continue
        with open(p, "r", encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if float(r.get("ts") or 0) >= since:
                    rows.append(r)
    return rows


_CUR_CACHE: Dict[str, Any] = {"ts": 0.0, "v": None}


def current_cached(ttl_s: float = 300.0) -> Dict[str, Any]:
    """current() en çok 5 dk'da bir (tahta döngüsü ve danışman sık çağırır; etiket dosyası her turda okunmaz)."""
    now = time.time()
    if _CUR_CACHE["v"] is None or now - _CUR_CACHE["ts"] > ttl_s:
        _CUR_CACHE["v"], _CUR_CACHE["ts"] = current(), now
    return _CUR_CACHE["v"]


def current() -> Dict[str, Any]:
    """Canlı: board_learner etiketlerinden karar (hata yutulur). Ailesiz eski etiketler anlık görüntüden tamamlanır."""
    try:
        from services.engine.board_learner import board_learner
        labels = board_learner.read_labels()
        if any("fam" not in L for L in labels):
            labels = backfill_families(labels, _recent_snaps(board_learner.snap_path, time.time() - (WINDOW_H + 6) * 3600.0))
        return verdict(labels)
    except Exception as e:
        return {"stance": "KANIT_YOK", "why": f"etiketler okunamadı: {e}", "families": {}, "mode": "GÖLGE (girişleri kapatmaz)"}
