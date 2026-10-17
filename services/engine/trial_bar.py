"""
DENEME BARAJI — "bu sonuç, kaç denemenin en şanslısı?" (18 Eki 2026; fidetolabs/qanat Bar 'count' kuralından uyarlandı)
==================================================================================================================
Aynı t değeri tek denemede anlamlı, yirmi denemenin en iyisi olarak seçildiğinde gürültüdür: 20 kol |t|>=2 ile sınanırsa
yalnız şansla ~1 kolun geçmesi beklenir. Baraj, tek test için istenecek anlamlılığı deneme sayısına böler (Bonferroni, çift yönlü):
    gerekli t = Φ⁻¹(1 − α / (2·deneme))      α = 0.05 -> 1 deneme 1.96, 2 deneme 2.24, 20 deneme 3.02
Deflated Sharpe'a göre kaba ama güvenli yöne hata yapar (qanat notu). Deneme sayısı = kazananın SEÇİLDİĞİ kümenin büyüklüğü.
Bu modül yalnız hesaplar ve açıklar; kimin kapı olarak kullandığı çağıran modülde yazılıdır.
"""
from __future__ import annotations

from statistics import NormalDist
from typing import Any, Dict, Optional

SIGNIFICANCE = 0.05
T_FLOOR = 2.0          # botun eski tek-test kuralı (|t|>=2): baraj bunun altına inmez


def required_t(trials: int, significance: float = SIGNIFICANCE) -> float:
    n = max(1, int(trials or 1))
    return round(max(T_FLOOR, NormalDist().inv_cdf(1.0 - significance / (2.0 * n))), 2)


def bar(t: Optional[float], trials: int, significance: float = SIGNIFICANCE) -> Dict[str, Any]:
    """{'trials', 'required', 'clears' (None = t yok), 'note'}: sonucun neyi geçmesi gerektiği ve geçip geçmediği."""
    n = max(1, int(trials or 1))
    req = required_t(n, significance)
    out: Dict[str, Any] = {"trials": n, "required": req, "clears": None if t is None else float(t) >= req}
    out["note"] = f"{n} deneme: t >= {req:.2f} gerekli" + ("" if t is None else f" (t={float(t):.2f})")
    return out
