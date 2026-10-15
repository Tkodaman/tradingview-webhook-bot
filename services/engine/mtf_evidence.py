"""
ÇOK ZAMAN DİLİMLİ KANIT (MTF) — adil yarış için katmanlı, KESİT-YÜZDELİKLİ, ölçümle uyarlanan skor
=================================================================================================
Admin: mikro (5m-15m: tetik), ara (1h: momentum/yön), makro (2h-4h-günlük: ana dalga, EMA200). XR, CMF, hacim vb. veriler
"ortalamaya göre mi, doğru veri mi" ve pay oranları ÖLÇÜLEREK adil yarış kurulsun; amaç muazzam fırsatları erken tespit.

Neden eski yapı yanlıştı (geri test: 80 sembol, 30 gün 15m + 166 gün 4h GERÇEK Binance mumları, tools/mtf_*.py):
  * RSI 15m/1h ORTALAMASI (0.4/0.6) kullanılıyor, CMF/MACD/ADX/EMA yalnız 15m, 4h/günlük HİÇ yok; hacim = günlük birikimli.
  * Mevcut skor sıralamada IC≈0 (-0.001/-0.010) ve muazzam hareket yakalamada rastgeleden KÖTÜ (lift 0.76-0.82).
  * Katmanlı + kesit-yüzdelikli + uyarlanan ağırlık: IC +0.026..+0.047 (t=2.8..8.5). Mikro tetik (hacim>=%90 & CMF>=%70) kendi
    oynaklığına göre standartlaştırılmış büyük yukarı hareketi 1.7-1.9 kat daha sık yakaladı. XR'nin AŞIRI ucu faydasız (lift ~1.0).
  * Hiçbir tasarım işlem maliyetini (%0.4) aşan net kâr üretmedi: bu modül kâr garantisi vermez; sıralama ve tetik kalitesini artırır.

Tasarım:
  1) Her gösterge KENDİ zaman diliminde (ortalama alınmaz); piyasa grubu kesitinde yüzdelik (-1..+1) -> piyasa geneli etkisi ve ölçek
     farkları (kripto/hisse) ortadan kalkar ("ortalamaya göre"), eşikler sabit mutlak sayı değildir.
  2) Üç katman, sabit pay: mikro %40 / ara %35 / makro %25. Katman İÇİ ağırlık ve İŞARET ön bilgiden başlar, canlı ölçümle
     (feature_lab: sıra korelasyonu, büzülme) güncellenir; veri azsa ön bilgi kalır.
  3) Eksik özellik: o özellik atlanır, ağırlıklar yeniden normalize edilir (uydurma değer yok); katman tamamen eksikse nötr.
  4) Kesit küçükse (<MIN_GROUP varlık) yüzdelik anlamsızdır: skor 'None' döner, çağıran eski mutlak-bant mantığına düşer.
  5) 'Muazzam tetik': hacim kesit yüzdeliği >= %90 VE CMF(15m) >= %70 (ölçülen en iyi kombinasyon); XR aşırı uç (>= %95)
     'tükeniş' uyarısıdır, olumlu tetik sayılmaz.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple

LAYER_SHARE = {"micro": 0.40, "inter": 0.35, "macro": 0.25}
MIN_GROUP = 15                 # kesit küçükse yüzdelik gürültülü (BIST ~21 varlık: 1 sıra = 0.1 yüzdelik adımı)
MIN_FEATURES = 4               # bir varlık için en az bu kadar özellik yoksa kanıt 'available' DEĞİL (yalnız XR ile skor çıkmaz)
LAYER_DEN_FLOOR = 0.5          # katman paydası en az ön ağırlık toplamının %50'si: öğrenilen ağırlıklar küçülünce katman genliği şişmez
SCORE_STRETCH = 1.6            # kesit yüzdeliklerinin ağırlıklı ortalaması sıkışır (std~0.1): tam aralığı kullanmak için açılır; SIRALAMAYI DEĞİŞTİRMEZ
# (özellik, katman, ön işaret, ön ağırlık): işaret/ağırlık TASARIM ilkesi (yükselmemiş + teyitli aday) ve geri test ile uyumlu
PRIOR: List[Tuple[str, str, int, float]] = [
    ("cmf_15", "micro", +1, 0.35), ("volr_5", "micro", +1, 0.45), ("xr", "micro", +1, 0.20),
    ("macd_1h", "inter", +1, 0.30), ("cmf_1h", "inter", +1, 0.30), ("rsi_1h", "inter", -1, 0.20), ("dist_ema20_1h", "inter", -1, 0.20),
    ("rsi_4h", "macro", -1, 0.35), ("cmf_4h", "macro", +1, 0.35), ("dist_ema200_1d", "macro", -1, 0.30),
]
FEATURES = [p[0] for p in PRIOR]
TRIGGER_VOL_Q, TRIGGER_CMF_Q, XR_EXHAUSTION_Q = 0.90, 0.70, 0.95
# Mutlak taban: yüzdelik tetik sakin günde de her kesitte 'en tepedekileri' işaretler (BIST'te hacim medyanı 0.74 iken 2 varlık 🎯 aldı).
# Taban değerleri TAHMİNDİR (geri testte ayrıca doğrulanmadı), yalnız sakin gün yanlış alarmını keser.
TRIGGER_MIN_VOLR, TRIGGER_MIN_CMF = 1.2, 0.0
MEASURED_MARKETS = ("CRYPTO",)         # geri test yalnız kriptoda yapıldı: NASDAQ/BIST tetiği 'ölçülmedi' (sıralama desteği YOK)
# Tetik sıralama desteği (kompozit 0-1 ölçeğinde). Geri test (30 gün, 60 sembol, +4sa): 0.00 -> en iyi-4 fazla getiri +0.14% (t 1.3),
# 0.10 -> +0.31% (t 2.5), olay yakalama 1.15 -> 1.35; 0.25'te kazanç doygun. Zaman bölünmüş (ilk yarı / ikinci yarı) yön AYNI ama t yalnız
# 1.0-1.5 (anlamlılık sınırda): parametre AYNI örnekte seçildi (tek rejim) -> orta değer (0.10), açıkça işaretli.
TRIGGER_BOOST = 0.10
# Geri test (30 gün, 60 sembol, hacim>=%90 & CMF>=%70; olaylar kendi oynaklığına göre standartlaştırılmış >=1.5σ)
# KAYNAK: tools/mtf_trigger_study.py (yeniden üretilebilir). Gün-blok bootstrap %95 GA: 1sa 1.94 [1.68-2.20], 4sa 1.72 [1.50-1.96] (mutlak tabanlı).
# Zaman bölünmüş: ilk yarı 1.76/1.57, ikinci yarı 2.14/1.90 (GA'lar 1'in üstünde); ilk yarıda seçilen eşik ikinci yarıda 2.0.
MEASURED = {"lift_1h": 1.94, "lift_4h": 1.72, "ci95_1h": (1.68, 2.20), "ci95_4h": (1.50, 1.96), "base_event_pct_1h": 6.5, "n_symbols": 59,
            "window": "29 gün 15m, YALNIZ kripto, tek rejim, hayatta kalma yanlılığı olası", "source": "tools/mtf_trigger_study.py"}


def _num(x: Any) -> Optional[float]:
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def extract(row: Dict[str, Any]) -> Dict[str, Optional[float]]:
    """Satırdan zaman-dilimine özel özellikler. `mtf` yoksa yalnız XR kalır (eski harman RSI/CMF 'rsi_1h' diye ETİKETLENMEZ: sahte zaman dilimi yok)."""
    m = row.get("mtf") or {}
    f = {k: _num(m.get(k)) for k in FEATURES if k != "xr"}
    f["xr"] = _num(row.get("xray_ratio"))
    return f


def _percentiles(values: Dict[str, Optional[float]]) -> Dict[str, Optional[float]]:
    """Kesit yüzdeliği -1..+1 (bağlar ortalama sıra). Geçerli değer sayısı MIN_GROUP altındaysa tümü None."""
    items = [(k, v) for k, v in values.items() if v is not None]
    n = len(items)
    out: Dict[str, Optional[float]] = {k: None for k in values}
    if n < MIN_GROUP:
        return out
    items.sort(key=lambda kv: kv[1])
    i = 0
    while i < n:
        j = i
        while j + 1 < n and items[j + 1][1] == items[i][1]:
            j += 1
        r = (i + j) / 2.0                       # ortalama sıra (0..n-1)
        for k in range(i, j + 1):
            out[items[k][0]] = (r / (n - 1)) * 2.0 - 1.0
        i = j + 1
    return out


_PRIOR_W = {p[0]: p[3] for p in PRIOR}


def _prior_w(f: str) -> float:
    return _PRIOR_W.get(f, 0.0)


def _weights(prior_override: Optional[Dict[str, float]]) -> List[Tuple[str, str, float]]:
    """[(özellik, katman, işaretli ağırlık)] — canlı ölçüm varsa onun işaretli ağırlığı, yoksa ön bilgi."""
    out = []
    for f, layer, s, w in PRIOR:
        sw = prior_override.get(f) if prior_override and f in prior_override else s * w
        out.append((f, layer, float(sw)))
    return out


def cross_section(rows: Dict[str, Dict[str, Any]], weights_fn: Optional[Callable[[str], Optional[Dict[str, float]]]] = None) -> Dict[str, Dict[str, Any]]:
    """rows: sembol -> satır (market alanlı). Dönen: sembol -> kanıt. Kesiti yetersiz grupların satırı için 'available': False."""
    groups: Dict[str, List[str]] = {}
    feats: Dict[str, Dict[str, Optional[float]]] = {}
    for sym, r in rows.items():
        groups.setdefault(str(r.get("market") or "?"), []).append(sym)
        feats[sym] = extract(r)
    out: Dict[str, Dict[str, Any]] = {}
    for mk, syms in groups.items():
        try:
            custom = weights_fn(mk) if weights_fn else None
        except Exception:                      # öğrenme katmanı bozulsa bile yarış çökmez: ön bilgiye dön
            custom = None
        wlist = _weights(custom)
        P = {f: _percentiles({s: feats[s][f] for s in syms}) for f in FEATURES}
        for s in syms:
            layers: Dict[str, Optional[float]] = {}
            cover: Dict[str, float] = {}
            detail: Dict[str, Optional[float]] = {}
            n_feat = sum(1 for f in FEATURES if P[f][s] is not None)
            if n_feat < MIN_FEATURES:
                out[s] = {"available": False, "market": mk, "layers": {}, "coverage": {}, "reason": f"özellik sayısı {n_feat} < {MIN_FEATURES}"}
                continue
            for layer in LAYER_SHARE:
                num = den = den_prior = 0.0
                n_all = n_ok = 0
                for f, l, w in wlist:
                    if l != layer:
                        continue
                    n_all += 1
                    p = P[f][s]
                    if p is None:
                        continue
                    n_ok += 1
                    num += w * p
                    den += abs(w)
                    den_prior += abs(_prior_w(f))
                    detail[f] = round(p, 3)
                # Payda: öğrenilen ağırlıklar t~0'a küçülünce katman yine tam genlikli kalmasın (kanıt yok = katman payı azalır)
                den_eff = max(den, LAYER_DEN_FLOOR * den_prior)
                layers[layer] = (num / den_eff) if den_eff > 0 else None
                cover[layer] = round(n_ok / n_all, 2) if n_all else 0.0
            avail = {l: LAYER_SHARE[l] for l, v in layers.items() if v is not None}
            if not avail:
                out[s] = {"available": False, "market": mk, "layers": layers, "coverage": cover}
                continue
            tot = sum(avail.values())
            comp = 0.5 + 0.5 * sum(LAYER_SHARE[l] / tot * layers[l] for l in avail)
            qv = None if P["volr_5"][s] is None else (P["volr_5"][s] + 1) / 2
            qc = None if P["cmf_15"][s] is None else (P["cmf_15"][s] + 1) / 2
            qx = None if P["xr"][s] is None else (P["xr"][s] + 1) / 2
            vraw, craw = feats[s].get("volr_5"), feats[s].get("cmf_15")
            trigger = bool(qv is not None and qc is not None and qv >= TRIGGER_VOL_Q and qc >= TRIGGER_CMF_Q
                           and vraw is not None and vraw >= TRIGGER_MIN_VOLR and craw is not None and craw > TRIGGER_MIN_CMF)
            out[s] = {
                "available": True, "market": mk, "composite": round(comp, 4),
                "layers": {l: (None if v is None else round(v, 3)) for l, v in layers.items()},
                "coverage": cover, "features_pct": detail,
                "trigger": {"muazzam": trigger, "vol_q": None if qv is None else round(qv, 3), "cmf_q": None if qc is None else round(qc, 3),
                            "xr_exhaustion": bool(qx is not None and qx >= XR_EXHAUSTION_Q), "measured": mk in MEASURED_MARKETS,
                            "actionable": False},      # router, rütbe/kapı belli olunca doldurur (rütbe 2+, giriş izni var, geç kalınmamış)
                "weights_mode": "ADAPTIVE" if custom else "PRIOR",
            }
    return out


def score01(e: Dict[str, Any]) -> float:
    """Sıralama kompoziti (0-1): katmanlı kanıt, ölçek açılmış (sıralamayı değiştirmez). Tetik desteği AYRI uygulanır (boost_pts)."""
    return max(0.0, min(1.0, 0.5 + (float(e["composite"]) - 0.5) * SCORE_STRETCH))


def boost_active(e: Dict[str, Any]) -> bool:
    """Tetik sıralama desteği: yalnız tetik + ölçülmüş piyasa (kripto) + rütbe/kapı uygun (actionable)."""
    t = e.get("trigger") or {}
    return bool(t.get("muazzam") and t.get("measured") and t.get("actionable"))


PANIC_REGIMES = ("PANIC_CRASH", "CRASH", "CAPITULATION")


def paper_lane_active(mode: str, market: str, mtf: Dict[str, Any], regime: str = "") -> bool:
    """MUAZZAM KÂĞIT ŞERİDİ kapısı: yalnız PAPER modda, yalnız kriptoda, tetik ölçülmüş + uygulanabilir iken ve
    piyasa çöküş rejiminde DEĞİLken. Gerçek borsa emri üretmez; çağıran taraf girişi gölge deftere yazar (auto_runner)."""
    return (str(mode or "").upper() == "PAPER" and str(market or "").upper() == "CRYPTO"
            and boost_active(mtf or {}) and str(regime or "").upper() not in PANIC_REGIMES)


def htf_context(ev: Dict[str, Any]) -> str:
    """Yüksek zaman dilimi durumu (bilgi): makro katman yüzdeliğine göre."""
    m = (ev.get("layers") or {}).get("macro")
    if m is None:
        return "UNKNOWN"
    return "UNEXTENDED" if m >= 0.2 else ("EXTENDED_STRONG" if m <= -0.2 else "NEUTRAL")
