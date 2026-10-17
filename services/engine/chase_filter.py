"""
KOVALAMA FİLTRESİ — kesitte son 1 saatin en güçlü %20'sini işaretler (GÖZLEM; ENFORCE ile podyumdan çıkarır)
=======================================================================================================
Kanıt (17 Eki 2026 konseyi, tools/board_backtest.py + 174 günlük 1 sa Binance mumu, 83 kripto):
  * Son 1 saatte en çok yükselen %20'nin sonraki 3 saatteki göreli getirisi İKİ rejimde de negatif
    (BTC 7g yukarı: -0.05, t -3.0; aşağı: -0.03, t -2.0; gün kümeli). Tahtada sıra 1-4 iki dönemde de göreli -0.26/-0.28.
  * Podyum ve ilk-4 tam bu kümeyi seçiyordu (kovalama). Büyüklük gidiş-dönüş maliyetinin (%0.4) onda biri:
    bu bir KÂR kuralı değil, kayıp azaltıcı negatif filtredir.
Ölçülmemiş chg_1h olan satır dokunulmaz (uydurma yok); en az MIN_ROWS ölçülmüş satır yoksa hiçbir şey yapılmaz.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

TOP_FRAC = 0.20
MIN_ROWS = 10
# GÖZLEM MODU (öz-denetim, 17 Eki): botun KENDİ podyumunda 46 sa tahta geri testi tutarsız çıktı (eğitim: podyum&kovalama -0.16 /
# podyum&değil -0.93; test: -0.61 / -0.37; tümü -0.41 / -0.72) -> podyumdan çıkarmak toplamda KÖTÜLEŞTİRİRDİ. Uzun dönem kanıtı tüm evren
# için; podyum alt kümesinde doğrulanmadı. Bu yüzden yalnız işaretlenir ve kaydedilir (board_recorder 'chase'); podyum uygunluğu değişmez.
# Zorlamaya geçiş şartı: etiket raporunda 'kovalama' dilimi iki rejimde n>=30 ile podyumu kötüleştiriyor olmalı.
ENFORCE = False


def _chg1h(m: Dict[str, Any]) -> Optional[float]:
    try:
        v = (m.get("mtf_raw") or {}).get("chg_1h")
        v = float(v)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def threshold(rows: List[Dict[str, Any]]) -> Optional[float]:
    vals = sorted(v for v in (_chg1h(m) for m in rows) if v is not None)
    if len(vals) < MIN_ROWS:
        return None
    k = int(len(vals) * (1.0 - TOP_FRAC))
    return vals[min(k, len(vals) - 1)]


def apply(rows: List[Dict[str, Any]]) -> int:
    """Eşiğin üstündeki (ve pozitif) satırlarda chase_block=True; ENFORCE ise ayrıca podium_eligible=False. Dönen: podyumdan çıkarılan sayısı."""
    thr = threshold(rows)
    n = 0
    for m in rows:
        m["chase_block"] = False
        v = _chg1h(m)
        if thr is None or v is None or v <= 0 or v < thr:
            continue
        m["chase_block"] = True
        if ENFORCE and m.get("podium_eligible"):
            m["podium_eligible"] = False
            m["reason"] = f"🏃 KOVALAMA (1s %{v:+.2f}, kesitin en güçlü %20'si: podyum dışı) | " + str(m.get("reason") or "")
            n += 1
    return n
