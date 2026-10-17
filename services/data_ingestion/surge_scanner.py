"""
TÜM EVREN SIÇRAMA TARAYICISI — 80'lik yarış havuzunun DIŞINDA hacimle sıçrayan varlık havuza (ve yarışa) girsin
==========================================================================================================
Sorun: asset_universe_manager 700+ çifti tarıyor ama havuzu 24 SAATLİK hacme göre sıralayıp 80'de kesiyordu. Yeni sıçramaya başlayan
varlığın 24 sa hacmi henüz düşük olduğundan tam o anda listeden düşüyordu; 24 sa istatistikleri son saatteki hareketi de görmez.

Bu modül: $5M barajını geçen VE denetimden geçmiş $2M-$5M ince katman (liquidity_tier) TÜM çiftler için Binance kayan pencereli 1 saatlik ticker'ı (windowSize=1h, type=MINI,
100 sembol/istek) çeker ve hareket radarının (surge_radar) eşikleriyle aynı tanımı uygular:
  saatlik hacim oranı = son 1 sa hacim / (24 sa hacim / 24) >= SURGE_VOL  VE  1 sa getiri >= CHG_1H["CRYPTO"]
Seçilenler havuzdaki ayrılmış yuvalara (en çok MAX_SLOTS) girer; yarışta diğer satırlar gibi değerlendirilir.
Giriş kapıları DEĞİŞMEZ (geç kalma, karantina, podyum). Araştırma (tools/surge_train_study.py, 17 Eki, 59 çift x 21 gün):
sıçramanın ilk anında girmek ortalamada başabaşın altında (isabet %17, net -%0.25); amaç görünürlük + canlı ölçüm, alım değil.
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, Iterable, List, Optional

from services.engine.surge_radar import CHG_1H, SURGE_VOL

BASE = "https://data-api.binance.vision/api/v3/ticker"
BATCH = 100
MAX_SLOTS = 10

_last: Dict[str, Any] = {"ts": 0.0, "picks": [], "scanned": 0, "error": ""}


def measure(rows_24h: Dict[str, float], rows_1h: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """rows_24h: sembol -> 24 sa quoteVolume; rows_1h: MINI ticker satırları. Ölçülemeyen satır atlanır (uydurma yok)."""
    out = []
    for r in rows_1h:
        sym = str(r.get("symbol") or "")
        try:
            o, last, qv1 = float(r["openPrice"]), float(r["lastPrice"]), float(r["quoteVolume"])
        except (KeyError, TypeError, ValueError):
            continue
        qv24 = rows_24h.get(sym) or 0.0
        if o <= 0 or qv24 <= 0:
            continue
        out.append({"symbol": sym, "chg_1h": round((last / o - 1) * 100, 2), "vol_ratio_1h": round(qv1 / (qv24 / 24.0), 2),
                    "qv_1h": round(qv1), "qv_24h": round(qv24)})
    return out


def pick(measured: Iterable[Dict[str, Any]], k: int = MAX_SLOTS) -> List[Dict[str, Any]]:
    """Radar eşiğini geçenler, saatlik hacim oranına göre (en güçlü önce)."""
    hits = [m for m in measured if m["vol_ratio_1h"] >= SURGE_VOL and m["chg_1h"] >= CHG_1H["CRYPTO"]]
    hits.sort(key=lambda m: -m["vol_ratio_1h"])
    return hits[:k]


def _fetch(symbols: List[str], timeout: float = 8.0) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i in range(0, len(symbols), BATCH):
        chunk = symbols[i:i + BATCH]
        q = urllib.parse.urlencode({"symbols": json.dumps(chunk, separators=(",", ":")), "windowSize": "1h", "type": "MINI"})
        req = urllib.request.Request(f"{BASE}?{q}", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            out.extend(json.loads(resp.read().decode("utf-8")))
    return out


def scan(valid_pairs: Iterable[Dict[str, Any]], k: int = MAX_SLOTS, fetch=None) -> List[Dict[str, Any]]:
    """valid_pairs: asset_universe_manager'ın likidite/junk süzgecinden geçmiş {'symbol','vol'(24 sa quoteVolume)}. Hata -> boş liste."""
    vols = {str(p["symbol"]): float(p.get("vol") or 0) for p in valid_pairs if p.get("symbol")}
    try:
        rows = (fetch or _fetch)(sorted(vols))
        picks = pick(measure(vols, rows), k)
        _last.update(ts=time.time(), picks=picks, scanned=len(rows), error="")
        return picks
    except Exception as e:
        _last.update(ts=time.time(), error=f"{type(e).__name__}: {str(e)[:120]}")
        return []


def snapshot() -> Dict[str, Any]:
    return dict(_last)
