"""
SIRALAMA VARYANTI TURNUVASI — Darwin 2 saatte bir kendi sıralamasıyla yarışır (GÖLGE: girişleri DEĞİŞTİRMEZ)
=============================================================================================================
Neden (ölçüm 2026-10-16, 500 etiketli tahta örneği, +%4 / -%2 / 180 dk):
  * Router sırası ters: ilk 4 isabet %6.3, 11-20 %12.6. Bileşenler: günlük değişim ρ -0.31, RSI ρ -0.21, rütbe ρ -0.21.
  * Ceza kuralları (tools/penalty_rule_study.py): 'yavaş varlık' (atr_pct<0.5: %2.1 vs %14.8), düşük hacim, geç-kalma HAKLI;
    düşen gün / CMF<-0.08 / RSI>=68 cezaları bu rejimde KAZANANI bastırıyor. Kenar rejimle yer değiştiriyor (DİP <-> MOM),
    bu yüzden sabit kural değiştirilmez: varyantlar CANLI ve İLERİYE DÖNÜK yarıştırılır, kanıt birikir.
Her 30 dk'lık tahta kovasında her varyant podyumunu (ilk 4) seçer; seçilenler Binance 5 dk mumlarıyla board_learner ile AYNI
kuralla etiketlenir (önbellekli). AİLE_ANAHTARI varyantı o anda yalnız SONUCU KESİNLEŞMİŞ etiketlerle strateji turnuvası duruşunu
hesaplar (ileriye bakma yok) ve duruşa göre DİP / MOM seçer, NAKİT'te seçim yapmaz.
TERFİ ADAYI: bir varyant en az İKİ farklı rejimde (duruş) n>=30 ile TABAN'dan yüksek ortalama net verirse. Bu modül hiçbir şeyi
otomatik uygulamaz; terfi kullanıcı kararıdır. Kuruluştan önceki kovalar 'geriye' işaretlenir (varyantlar o veriyi görerek
tasarlandı: örneklem içi); karar yalnız 'ileri' kovalarla verilir.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from services.engine import outcome_label as OL

STATE_PATH = os.path.join("data", "rank_variant_tournament.json")
BUCKET_S = 1800.0
HOLD_MIN, TARGET, SL, COST = 180.0, 4.0, 2.0, 0.2
SETTLE_S = HOLD_MIN * 60 + 600.0
BACKFILL_H = 48.0
KEEP_S = 14 * 86400.0
MAX_FETCH_PER_RUN = 220
PODIUM_N = 4
PROMOTE_MIN_N = 30
MIN_TAHTA_KOVA = 10      # tahta referansıyla ortak en az bu kadar kova (yoksa terfi adaylığı verilmez)
STATE_VERSION = 3              # v3: erken sezgi varyantları (GERİ_ÇEKİLMİŞ, TEMİZ_YOL) eklendi -> kovalar yeniden hesaplanır
CREATED_TS = 1792154400.0     # 2026-10-16 12:40 UTC: bu andan önceki kovalar 'geriye' (örneklem içi)


def _f(v: Any, d: Optional[float] = None) -> Optional[float]:
    try:
        x = float(v)
        return x if x == x else d
    except (TypeError, ValueError):
        return d


def _rank(r: Dict[str, Any]) -> float:
    return _f(r.get("rank"), 9999.0)


def _reachable(r: Dict[str, Any]) -> bool:
    """+%4'e 3 saatte ulaşabilir mi: yavaş (atr_pct<0.5) ve sessiz (vol<0.8) varlık değil."""
    return (_f(r.get("atr_pct"), 0.0) or 0.0) >= 0.5 and (_f(r.get("vol"), 0.0) or 0.0) >= 0.8


def _dip_key(r: Dict[str, Any]) -> float:
    return (2.0 if (_f(r.get("chg"), 0.0) or 0.0) < 0 else 0.0) + (1.0 if (_f(r.get("rsi"), 50.0) or 50.0) < 49 else 0.0) \
        + (0.5 if (_f(r.get("cmf"), 0.0) or 0.0) < -0.05 else 0.0)


def _top(rows: List[Dict[str, Any]], key: Callable[[Dict[str, Any]], Any]) -> List[Dict[str, Any]]:
    return sorted(rows, key=key)[:PODIUM_N]


def pick_taban(rows):        # canlı podyum yaklaşığı: podyum-uygun satırlar, router sırasıyla
    return _top([r for r in rows if r.get("podium")], _rank)


def pick_sira(rows):         # podyum bayrağından bağımsız ilk 4
    return _top(rows, _rank)


def pick_ulasilir(rows):     # haklı çıkan cezalar sert filtre: yavaş/sessiz/geç kalınmış dışarıda
    return _top([r for r in rows if _reachable(r) and not r.get("late")], _rank)


def pick_dip(rows):          # dip eğimi: ulaşılabilir varlıklarda düşen gün / düşük RSI / negatif CMF öne
    return _top([r for r in rows if _reachable(r)], lambda r: (-_dip_key(r), _rank(r)))


# ERKEN SEZGİ (kullanıcı onayı 2026-10-16): ölçümde en üst beşte-birlik dilimler -> peak_dd >= 0.418: isabet %26,
# runway_real >= 1.56: %27 (tek rejim, örneklem içi). Eşikler o dilimlerin alt sınırıdır; ileri kovalarla doğrulanır.
PULLBACK_MIN_DD = 0.4
RUNWAY_MIN = 1.5


def pick_geri_cekilmis(rows):    # zirveden geri çekilmiş (henüz tepede değil), ulaşılabilir; en derin geri çekilme önce
    return _top([r for r in rows if _reachable(r) and (_f(r.get("peak_dd"), 0.0) or 0.0) >= PULLBACK_MIN_DD],
                lambda r: (-(_f(r.get("peak_dd"), 0.0) or 0.0), _rank(r)))


def pick_temiz_yol(rows):        # önünde gerçek yol (ATR + duvarlar) açık, ulaşılabilir; en açık yol önce
    return _top([r for r in rows if _reachable(r) and (_f(r.get("runway_real"), 0.0) or 0.0) >= RUNWAY_MIN],
                lambda r: (-(_f(r.get("runway_real"), 0.0) or 0.0), _rank(r)))


# YÜKSELİŞ POTANSİYELİ varyantları (kullanıcı hedefi 2026-10-18: DYL'nin tepesi 'yükselecek en iyi aday' olmalı).
# Ölçüm: DYL sırası IC~0, yüksek RSI ters çıktı. Bu varyantlar eklendikleri andan itibaren YALNIZ ileriye dönük yarışır
# (kova bazlı yeniden hesap yok: geriye veri görülerek tasarlanmadı sayılmaz, yine de karar n>=30 + iki rejim + deneme barajı).
LOW_RSI_MAX = 55.0
RISE_RSI_MAX = 68.0


def pick_dusuk_rsi(rows):        # ulaşılabilir, aşırı ısınmamış (RSI<55); en düşük RSI önce
    return _top([r for r in rows if _reachable(r) and (_f(r.get("rsi"), 99.0) or 99.0) < LOW_RSI_MAX],
                lambda r: (_f(r.get("rsi"), 99.0), _rank(r)))


def pick_ivme_1s(rows):          # ulaşılabilir, son 1 saat pozitif ivme, RSI<68 (tepede değil); en güçlü 1 sa önce
    return _top([r for r in rows if _reachable(r) and (_f(r.get("chg_1h"), 0.0) or 0.0) > 0
                 and (_f(r.get("rsi"), 99.0) or 99.0) < RISE_RSI_MAX],
                lambda r: (-(_f(r.get("chg_1h"), 0.0) or 0.0), _rank(r)))


def pick_flash_once(rows):       # flash satırları önce (ulaşılabilir), kalan yerler router sırasıyla
    return _top([r for r in rows if _reachable(r)], lambda r: (0 if r.get("is_flash") else 1, _rank(r)))


VOL_MIN = 1.3
TAHTA_N = 12


def pick_tahta(rows):
    """REFERANS (terfi adayı DEĞİL): kovanın tamamını sıra boyunca eşit aralıkla örnekler; 'tahta ortalaması' ne verdi? Kâr/zararı piyasa
    yönü belirler; her varyantın değeri bu referansa göre (aynı kovalarda) okunur."""
    srt = sorted(rows, key=_rank)
    step = max(1, len(srt) // TAHTA_N)
    return srt[::step][:TAHTA_N]


def _pctile(rows: List[Dict[str, Any]], key: str) -> Dict[int, float]:
    """Kova içi yüzdelik sıra (0..1); ölçülmemiş = 0 (uydurma pay yok)."""
    vals = sorted((_f(r.get(key)), i) for i, r in enumerate(rows) if _f(r.get(key)) is not None)
    return {i: (j / (len(vals) - 1) if len(vals) > 1 else 0.0) for j, (_, i) in enumerate(vals)}


def pick_hacim_yol(rows):        # 72 sa tahta ipucu (18 Eki): +%4 yükselişlerin başında hacim>=1.3x %51 (tüm satır %13), yol>=%3 %14 (%2)
    cand = [r for r in rows if _reachable(r) and (_f(r.get("vol"), 0.0) or 0.0) >= VOL_MIN]
    pv, pr = _pctile(cand, "vol"), _pctile(cand, "runway_real")
    order = sorted(range(len(cand)), key=lambda i: (-(pv.get(i, 0.0) + pr.get(i, 0.0)), _rank(cand[i])))
    return [cand[i] for i in order[:PODIUM_N]]


LATE_PHASE = "LATE_MOMENTUM"


def pick_gec_degil(rows):        # 23 Eki Ar-Ge (9 gün, 634 küme): LATE_MOMENTUM fazı alfa -0,147 (t -4,3, 7/9 gün negatif); yalnız bu faz dışarıda, kalan router sırasıyla
    return _top([r for r in rows if _reachable(r) and r.get("phase") != LATE_PHASE], _rank)


def pick_erken_bilesik(rows):    # erken tespit adayı: geç faz DEĞİL + aşırı ısınmamış (RSI<55) + hacim>=1.3x; hacim ve açık yol yüzdeliği toplamı
    cand = [r for r in rows if _reachable(r) and r.get("phase") != LATE_PHASE and (_f(r.get("rsi"), 99.0) or 99.0) < LOW_RSI_MAX
            and (_f(r.get("vol"), 0.0) or 0.0) >= VOL_MIN]
    pv, pr = _pctile(cand, "vol"), _pctile(cand, "runway_real")
    order = sorted(range(len(cand)), key=lambda i: (-(pv.get(i, 0.0) + pr.get(i, 0.0)), _rank(cand[i])))
    return [cand[i] for i in order[:PODIUM_N]]


def pick_dyl_olgun(rows):        # OTONOM YÜRÜTÜCÜNÜN KENDİ HUNİSİ (horizon_book.funnel): yürütücü neyi alıyorsa Darwin onu tahtaya karşı ölçer
    from services.engine.horizon_book import funnel
    return [r for r, _, _ in funnel(rows, require_gate=False)][:PODIUM_N]


# 24 Eki: arena 311 kapanışta (~25 sa) chg_4h<=-2 ~0 net görünmüştü. AYNI GÜN KONSEY ÇÜRÜTTÜ (tahta etiketleri 8,85 gün, türetim
# dönemi dışı): mutlak -0,24 (193 küme, 9 gün), tahtaya göre +0,04 (t 0,44); eşik duyarlılığı monoton değil; olumlu görünüm yalnız
# kendi 2 gününde. KANIT YOK — yalnız gölge kayıt olarak ileri kovalarla izlenir; sıralamaya/kâğıda bağlanmaz.
PULLBACK_4H_MAX = -2.0
# Varyant başına İLERİ başlangıç: tasarım verisinden (ve deploy anında henüz işlenmemiş kovalardan) sonrası ileri sayılır.
VARIANT_SINCE: Dict[str, float] = {"DERİN_4S": 1792836720.0, "DÜŞÜK_BETA": 1792846000.0}   # DERİN_4S: 24 Eki 10:12 UTC (tasarım penceresi sonu); DÜŞÜK_BETA: 24 Eki ~12:40 UTC (yalnız ileri)


def pick_derin_4s(rows):         # ulaşılabilir, geç faz değil, son 4 sa en az %2 geri çekilmiş; en derin önce
    return _top([r for r in rows if _reachable(r) and r.get("phase") != LATE_PHASE
                 and (_f(r.get("chg_4h"), 0.0) or 0.0) <= PULLBACK_4H_MAX],
                lambda r: (_f(r.get("chg_4h"), 0.0), _rank(r)))


# BTC BETASI (24 Eki, konsey S3: seçimlerin betası ~1,67; kazanç BTC yönüne bağlı). Walk-forward: beta YALNIZ tahtadan ÖNCEKİ
# anlık görüntülerle (5 dk kovası, BTC'ye karşı, en az BETA_MIN_PAIRS çift) hesaplanır; seçim düşük betalıdan başlar. Gölge varyant.
BETA_MIN_PAIRS = 200
BETA_BUCKET_S = 300.0


def rolling_betas(snaps: List[Dict[str, Any]], before_ts: float) -> Dict[str, float]:
    """SAF: sembol -> BTC'ye karşı beta; yalnız before_ts'ten ÖNCEKİ snapshot fiyatlarıyla (5 dk kovası, son gözlem)."""
    px: Dict[str, Dict[float, float]] = {}
    for r in snaps:
        t = _f(r.get("ts"))
        p = _f(r.get("price"))
        sym = r.get("symbol")
        if t is None or p is None or p <= 0 or not sym or t >= before_ts:
            continue
        k = math.floor(t / BETA_BUCKET_S) * BETA_BUCKET_S
        px.setdefault(sym, {})[k] = p
    def rets(series: Dict[float, float]) -> Dict[float, float]:
        ks = sorted(series)
        return {b: math.log(series[b] / series[a]) for a, b in zip(ks, ks[1:]) if b - a == BETA_BUCKET_S}
    btc = rets(px.get("BTCUSDT", {}))
    out: Dict[str, float] = {}
    for sym, series in px.items():
        if sym == "BTCUSDT" or not sym.endswith("USDT"):
            continue
        ra = rets(series)
        xs, ys = [], []
        for t, y in ra.items():
            if t in btc:
                xs.append(btc[t]); ys.append(y)
        if len(xs) < BETA_MIN_PAIRS:
            continue
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        vx = sum((x - mx) ** 2 for x in xs)
        if vx > 0:
            out[sym] = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / vx
    return out


def pick_dusuk_beta(rows: List[Dict[str, Any]], betas: Dict[str, float]):
    """Ulaşılabilir ve betası ölçülmüş satırlar; en düşük BTC betası önce (eşitlikte rütbe)."""
    return _top([r for r in rows if _reachable(r) and r.get("symbol") in betas],
                lambda r: (betas[r["symbol"]], _rank(r)))


VARIANTS: Dict[str, Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]] = {
    "TABAN": pick_taban, "SIRA_İLK4": pick_sira, "ULAŞILIR": pick_ulasilir, "DİP_EĞİMİ": pick_dip,
    "GERİ_ÇEKİLMİŞ": pick_geri_cekilmis, "TEMİZ_YOL": pick_temiz_yol,
    "DÜŞÜK_RSI": pick_dusuk_rsi, "İVME_1S": pick_ivme_1s, "FLASH_ÖNCE": pick_flash_once, "HACİM_YOL": pick_hacim_yol,
    "GEÇ_DEĞİL": pick_gec_degil, "ERKEN_BİLEŞİK": pick_erken_bilesik, "DYL_OLGUN": pick_dyl_olgun,
    "DERİN_4S": pick_derin_4s,
}


# ÖĞRENEN (kullanıcı hedefi 2026-10-18: "tüm bot yeteneği, öğrenim, karşılaştırma, değerlendirme sonucu sıralansın").
# Tahtanın tüm özellikleri kova içinde yüzdelik sıraya çevrilir; ridge (numpy, kapalı form) YALNIZ seçim anından önce sonucu
# KESİNLEŞMİŞ etiketlerle eğitilir (ileriye bakma yok) ve kovada beklenen neti en yüksek 4'ü seçer. Her turda yeniden eğitilir.
# Çevrimdışı ölçüm (tools/rise_model_study.py, 4 gün, yürüyen pencere): hareket BÜYÜKLÜĞÜNÜ öngörüyor (IC +0.35) ama bu ATR'den
# gelmiyor değil (ATR tek başına +0.43); YÖN/net için kanıt yok. Bu yüzden yalnız gölgede yarışır, terfi aynı kuralla.
LEARN_NUM = ("rsi", "chg", "chg_1h", "chg_4h", "vol", "xr", "cmf", "atr_pct", "runway", "runway_real", "peak_dd", "persist_s",
             "rs_4h", "squeeze_pct", "cell_pts", "rank_delta", "pf_p", "pf_be", "rank", "rank_key", "tier", "vol_d")
LEARN_BOOL = ("is_flash", "podium", "late", "entry_ready", "classic_podium", "chase", "thin", "surge", "pf_veto")
LEARN_MIN_N = 150
LEARN_ALPHA = 10.0


def feature_vectors(rows: List[Dict[str, Any]]) -> List[List[float]]:
    """SAF: kova içi yüzdelik sıra (eksik=0.5 + eksiklik göstergesi) + bool'lar. Rejimden bağımsız göreli ölçek."""
    n = len(rows)
    cols: List[List[float]] = []
    for k in LEARN_NUM:
        vals = [_f(r.get(k)) for r in rows]
        present = sorted((v, i) for i, v in enumerate(vals) if v is not None)
        col = [0.5] * n
        if len(present) >= 2:
            for j, (_, i) in enumerate(present):
                col[i] = j / (len(present) - 1)
        cols.append(col)
        cols.append([0.0 if v is not None else 1.0 for v in vals])
    for k in LEARN_BOOL:
        cols.append([1.0 if r.get(k) else 0.0 for r in rows])
    return [[round(c[i], 3) for c in cols] for i in range(n)]


def feature_names() -> List[str]:
    out: List[str] = []
    for k in LEARN_NUM:
        out += [k, k + "_yok"]
    return out + list(LEARN_BOOL)


def fit_ridge(X: List[List[float]], y: List[float], alpha: float = LEARN_ALPHA) -> Optional[List[float]]:
    """SAF: kesişimli ridge, kapalı form. Dönüş: [kesişim, w1..wn]; numpy yoksa / tekil ise None."""
    try:
        import numpy as np
        A = np.hstack([np.ones((len(X), 1)), np.asarray(X, dtype=float)])
        reg = alpha * np.eye(A.shape[1])
        reg[0, 0] = 0.0
        return [float(v) for v in np.linalg.solve(A.T @ A + reg, A.T @ np.asarray(y, dtype=float))]
    except Exception:
        return None


def pick_ogrenen(rows: List[Dict[str, Any]], vecs: List[List[float]], w: Optional[List[float]]) -> List[Dict[str, Any]]:
    if not w or not rows:
        return []
    sc = [w[0] + sum(a * b for a, b in zip(w[1:], v)) for v in vecs]
    order = sorted(range(len(rows)), key=lambda i: (-sc[i], _rank(rows[i])))
    return [rows[i] for i in order[:PODIUM_N]]


def stance_at(labels: List[Dict[str, Any]], t: float) -> str:
    """t anında strateji turnuvası duruşu, yalnız t'den önce KESİNLEŞMİŞ etiketlerle (ileriye bakma yok)."""
    from services.engine.strategy_tournament import verdict
    known = [L for L in labels if (_f(L.get("ts"), 0.0) or 0.0) + SETTLE_S <= t]
    return verdict(known, now=t)["stance"]


def pick_aile(rows, stance: str):
    if stance == "DIP":
        return pick_dip(rows)
    if stance == "MOM":
        return pick_ulasilir(rows)
    return []                                     # NAKİT / KANIT_YOK: seçim yok (nakitte kal)


def buckets(snaps: List[Dict[str, Any]]) -> Dict[float, List[Dict[str, Any]]]:
    """30 dk kovası başına İLK anlık görüntünün satırları (aynı ts'li satırlar = bir tahta)."""
    first: Dict[float, float] = {}
    for r in snaps:
        b = math.floor(float(r["ts"]) / BUCKET_S) * BUCKET_S
        if b not in first or float(r["ts"]) < first[b]:
            first[b] = float(r["ts"])
    out: Dict[float, List[Dict[str, Any]]] = {}
    for r in snaps:
        b = math.floor(float(r["ts"]) / BUCKET_S) * BUCKET_S
        if float(r["ts"]) == first[b]:
            out.setdefault(b, []).append(r)
    return out


def wilson_lo(k: int, n: int, z: float = 1.96) -> Optional[float]:
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    return (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / d


def summarize(picks: List[Dict[str, Any]], forward_only: bool = True) -> Dict[str, Any]:
    """SAF: varyant başına (toplam ve rejim/duruş başına) n, isabet, Wilson alt, ort. net; TABAN'a göre terfi adaylığı."""
    def _fwd(p: Dict[str, Any]) -> bool:          # kayıttaki bayrak + varyantın kendi ileri başlangıcı (eski kayıtlar için de geçerli)
        return bool(p.get("fwd")) and p.get("b", 0) >= VARIANT_SINCE.get(p.get("v"), 0.0)
    picks = [p for p in picks if not forward_only or _fwd(p)]
    rows = [p for p in picks if p.get("out")]
    per: Dict[str, Dict[str, Any]] = {}
    names = list(VARIANTS) + ["AİLE_ANAHTARI", "ÖĞRENEN", "TAHTA", "DÜŞÜK_BETA"]
    for v in names:
        mine = [p for p in rows if p["v"] == v]
        n = len(mine)
        tp = sum(1 for p in mine if p["out"] == "TP")
        lo = wilson_lo(tp, n)
        by_reg: Dict[str, Dict[str, Any]] = {}
        for reg in sorted({p.get("reg", "?") for p in mine}):
            rr = [p for p in mine if p.get("reg", "?") == reg]
            by_reg[reg] = {"n": len(rr), "ort_net_%": round(sum(p["net"] for p in rr) / len(rr), 3)}
        per[v] = {"n": n, "isabet_%": round(100 * tp / n, 1) if n else None, "alt_%": round(100 * lo, 1) if lo is not None else None,
                  "ort_net_%": round(sum(p["net"] for p in mine) / n, 3) if n else None, "rejim": by_reg,
                  "nakit_kova": sum(1 for p in picks if p["v"] == v and p.get("cash") and (not forward_only or p.get("fwd")))}
    # TAHTA REFERANSI: varyantın seçim yaptığı AYNI kovalarda, tahta örnekleminin ortalamasına göre fark (piyasa yönü ayıklanır)
    tahta_by_b: Dict[Any, List[float]] = {}
    for p in rows:
        if p["v"] == "TAHTA":
            tahta_by_b.setdefault(p["b"], []).append(p["net"])
    for v, s in per.items():
        mine = [p for p in rows if p["v"] == v]
        common = {p["b"] for p in mine} & set(tahta_by_b)
        mm = [p["net"] for p in mine if p["b"] in common]
        tt = [x for b in common for x in tahta_by_b[b]]
        s["tahta_kova"] = len(common)
        s["tahta_ort_%"] = round(sum(tt) / len(tt), 3) if tt else None
        s["tahtadan_fark_%"] = round(sum(mm) / len(mm) - sum(tt) / len(tt), 3) if mm and tt else None
    base = per.get("TABAN", {}).get("rejim", {})
    for v, s in per.items():
        if v == "TABAN":
            s["terfi"] = "taban"
            continue
        if v == "TAHTA":
            s["terfi"] = "referans (tahta ortalaması)"
            continue
        wins = [reg for reg, st in s["rejim"].items()
                if st["n"] >= PROMOTE_MIN_N and reg in base and base[reg]["n"] >= PROMOTE_MIN_N and st["ort_net_%"] > base[reg]["ort_net_%"]]
        fark = s.get("tahtadan_fark_%")
        if len(wins) < 2:
            s["terfi"] = f"kanıt birikiyor ({len(wins)}/2 rejim)"
        elif fark is None or s["tahta_kova"] < MIN_TAHTA_KOVA:
            s["terfi"] = f"tabanı yendi ama tahta karşılaştırması yetersiz (kova {s['tahta_kova']}/{MIN_TAHTA_KOVA})"
        elif fark <= 0:
            s["terfi"] = f"tabanı yendi ama TAHTA ortalamasını geçmedi (fark {fark:+.2f})"
        else:
            s["terfi"] = f"TERFİ ADAYI (iki rejimde tabanı yendi, tahtadan {fark:+.2f} iyi)"
    return per


class RankVariantTournament:
    def __init__(self, state_path: str = STATE_PATH):
        self.state_path = state_path
        self._lock = threading.Lock()
        self.state: Dict[str, Any] = {"v": STATE_VERSION, "done": [], "picks": [], "cache": {}, "last_run": 0.0, "last_note": ""}
        self._load()

    def _load(self) -> None:
        try:
            with open(self.state_path, encoding="utf-8") as fh:
                d = json.load(fh)
            if isinstance(d, dict) and isinstance(d.get("picks"), list):
                if d.get("v") != STATE_VERSION:          # eski sürüm: seçimler yeniden hesaplanır, mum önbelleği korunur
                    d = {"cache": d.get("cache") or {}}
                self.state.update(d)
                self.state["v"] = STATE_VERSION
        except Exception:
            pass

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.state_path) or ".", exist_ok=True)
            tmp = self.state_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.state, fh, ensure_ascii=False)
            os.replace(tmp, self.state_path)
        except Exception:
            pass

    def _label(self, r: Dict[str, Any], fetch: Callable, budget: List[int]) -> Optional[List[Any]]:
        key = f"{r['symbol']}|{r['ts']}"
        hit = self.state["cache"].get(key)
        if hit is not None:
            return hit
        if budget[0] <= 0:
            return None
        budget[0] -= 1
        try:
            c = fetch(r["symbol"], float(r["ts"]), int(HOLD_MIN / 5) + 1)
            lab = OL.label_path(float(r["price"]), c, TARGET, SL, COST, HOLD_MIN)
        except Exception:
            return None
        val = [lab["outcome"], float(lab["net_pct"])] if lab else ["?", 0.0]
        self.state["cache"][key] = val
        return val

    def run_once(self, now: Optional[float] = None, fetch: Optional[Callable] = None,
                 snaps: Optional[List[Dict[str, Any]]] = None, labels: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """Kesinleşmiş kovaları işle (ağ). Bütçe biterse kalan kovalar sonraki tura kalır (yarım kova yazılmaz)."""
        now = time.time() if now is None else now
        with self._lock:
            from services.engine.board_learner import board_learner, _binance_candles
            fetch = fetch or _binance_candles
            if snaps is None:
                from services.engine.strategy_tournament import _recent_snaps
                snaps = [r for r in _recent_snaps(board_learner.snap_path, now - BACKFILL_H * 3600.0)
                         if (_f(r.get("price"), 0.0) or 0.0) > 0]
            if labels is None:
                labels = board_learner.read_labels()
            if any("fam" not in L for L in labels):
                # aile alanı olmayan eski etiketler anlık görüntüden tamamlanır (yoksa duruş hep KANIT_YOK kalıyordu)
                from services.engine.strategy_tournament import backfill_families
                labels = backfill_families(labels, snaps)
            done = set(self.state["done"])
            budget = [MAX_FETCH_PER_RUN]
            new_b = 0
            cache = self.state["cache"]
            feats = self.state.setdefault("feats", {})
            all_b = buckets(snaps)
            for rows in all_b.values():                              # etiketi olup özellik vektörü olmayan satırlar (ÖĞRENEN öncesi) tamamlanır
                keys = [r["symbol"] + "|" + str(r["ts"]) for r in rows]
                if any(k in cache and k not in feats for k in keys):
                    for k, v in zip(keys, feature_vectors(rows)):
                        if k in cache and k not in feats:
                            feats[k] = v
            for b, rows in sorted(all_b.items()):
                if b in done or b + BUCKET_S + SETTLE_S > now:
                    continue
                stance = stance_at(labels, b + BUCKET_S)
                sel = {v: fn(rows) for v, fn in VARIANTS.items()}
                sel["AİLE_ANAHTARI"] = pick_aile(rows, stance)
                sel["DÜŞÜK_BETA"] = pick_dusuk_beta(rows, rolling_betas(snaps, b))
                sel["TAHTA"] = pick_tahta(rows)
                vecs = feature_vectors(rows)
                t0 = min(float(r["ts"]) for r in rows)
                train = [(v, cache[k][1]) for k, v in feats.items()
                         if k in cache and cache[k][0] != "?" and float(k.rsplit("|", 1)[1]) + SETTLE_S <= t0]
                w = fit_ridge([x for x, _ in train], [y for _, y in train]) if len(train) >= LEARN_MIN_N else None
                if w:
                    self.state["learn"] = {"n": len(train), "w": [round(x, 4) for x in w], "b": b}
                sel["ÖĞRENEN"] = pick_ogrenen(rows, vecs, w)
                need = {r["symbol"] + "|" + str(r["ts"]): r for lst in sel.values() for r in lst}
                labs = {k: self._label(r, fetch, budget) for k, r in need.items()}
                if any(v is None for v in labs.values()):
                    break                                            # bütçe bitti: kova sonraki turda bütünüyle işlenir
                vec_of = {r["symbol"] + "|" + str(r["ts"]): v for r, v in zip(rows, vecs)}
                for k in need:
                    feats[k] = vec_of[k]
                for v, lst in sel.items():
                    fwd = b >= max(CREATED_TS, VARIANT_SINCE.get(v, 0.0))
                    if not lst:
                        self.state["picks"].append({"b": b, "v": v, "cash": True, "reg": stance, "fwd": fwd})
                    for r in lst:
                        out, net = labs[r["symbol"] + "|" + str(r["ts"])]
                        if out == "?":
                            continue
                        self.state["picks"].append({"b": b, "v": v, "sym": r["symbol"], "out": out, "net": net, "reg": stance, "fwd": fwd})
                done.add(b)
                new_b += 1
            cut = now - KEEP_S
            self.state["done"] = sorted(x for x in done if x >= cut)
            self.state["picks"] = [p for p in self.state["picks"] if p["b"] >= cut]
            # yalnız zamana göre buda: yarım kalan kovanın etiketleri sonraki turda yeniden mum çekmesin
            self.state["cache"] = {k: v for k, v in self.state["cache"].items() if float(k.rsplit("|", 1)[1]) >= cut}
            self.state["feats"] = {k: v for k, v in feats.items() if k in self.state["cache"]}
            self.state["last_run"] = now
            self.state["last_note"] = f"{new_b} yeni kova, {MAX_FETCH_PER_RUN - budget[0]} mum isteği"
            self._save()
            return {"new_buckets": new_b, "fetches": MAX_FETCH_PER_RUN - budget[0]}

    def report(self) -> Dict[str, Any]:
        picks = self.state.get("picks", [])
        return {"mode": "GÖLGE (girişleri değiştirmez; terfi kullanıcı kararı)", "son_tur": self.state.get("last_note"),
                "ileri": summarize(picks, forward_only=True), "geriye_dahil": summarize(picks, forward_only=False),
                "kural": f"terfi: iki farklı rejimde n>={PROMOTE_MIN_N} ile TABAN'dan yüksek ort. net (yalnız ileri kovalar)",
                "ogrenen": self.learned_summary()}

    def learned_summary(self, top: int = 6) -> Dict[str, Any]:
        """ÖĞRENEN neyi öğrendi: en güçlü artı/eksi ağırlıklı özellikler (yüzdelik ölçek; + = yüksek değer daha iyi net)."""
        L = self.state.get("learn") or {}
        w = L.get("w") or []
        if len(w) != len(feature_names()) + 1:
            return {"durum": f"eğitim yok (en az {LEARN_MIN_N} kesinleşmiş etiket gerekir)"}
        pairs = sorted(zip(feature_names(), w[1:]), key=lambda p: p[1])
        return {"egitim_n": L.get("n"), "artı": [[k, v] for k, v in pairs[::-1][:top] if v > 0],
                "eksi": [[k, v] for k, v in pairs[:top] if v < 0]}


rank_variant_tournament = RankVariantTournament()


def scheduled_run() -> None:
    """Zamanlayıcı (2 saatte bir, thread): hata yutulur, ticaret hattını etkilemez."""
    try:
        from core.logger import logger
        res = rank_variant_tournament.run_once()
        rep = rank_variant_tournament.report()["ileri"]
        line = " | ".join(f"{v}: n={s['n']} net={s['ort_net_%']}" for v, s in rep.items())
        logger.info(f"🏁 [SIRALAMA TURNUVASI] {res['new_buckets']} kova, {res['fetches']} mum | ileri: {line}")
    except Exception as e:
        try:
            from core.logger import logger
            logger.warning(f"[SIRALAMA TURNUVASI] tur hatası: {e}")
        except Exception:
            pass
