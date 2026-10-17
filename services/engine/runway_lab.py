"""
YOL LABORATUVARI + YOL RADARI — "≥%4 yolu olan, YÜKSELECEK varlığı ÖNCEDEN teşhis" Ar-Ge'si (17 Eki 2026)
======================================================================================================
Botun amacı: yükselmeden ÖNCE, önünde en az %4-5 yol olan varlığı bulmak. Önceki Ar-Ge'nin dersi (16 Eki): "henüz yükselmedi" ≠
"yükselecek" (router 'erken' kümesi isabet ~%1) ve kenar rejimle yer değiştiriyor. Bu yüzden kural UYDURULMAZ, ölçülür:

1) LABORATUVAR (geriye dönük, günde bir): Binance'in en likit ~80 USDT çiftinin 75 günlük 1 sa mumları. Her varlıkta 3 saatte bir örnek:
   * ETİKET 'YOL': sonraki 24 sa içinde +%4'e, -%2'ye DEĞMEDEN ulaştı mı (aynı mumda ikisi = stop; behavior_atlas.first_touch).
     Ayrıca o işlemin maliyet (%0.40) sonrası neti (TP %4 / SL %2 / 24 sa zaman aşımı).
   * ÖZELLİKLER yalnız GEÇMİŞ mumlardan: 1/4/24/72 sa getiri, 24/72 sa zirveden uzaklık ('yerel tepe'), 24 sa aralıkta konum, hacim
     oranı (son 4 sa / 7 g ortalaması), sıkışma (ADR3/ADR14), ADR14, BTC'ye göre güç (24 sa), BTC 4 sa, BTC 7 g rejimi.
   * ZAMANDA AYRIK sınama: ilk %60 eğitim, son %40 test. Her özellik eğitimde beşe bölünür; dilim isabeti tabana oranlanır (kaldıraç).
     Birleşik puan = dilim log-kaldıraçlarının toplamı (büzülmüş; naif Bayes). Hüküm YALNIZ test döneminde: puanın en üst %10'u
     tabandan anlamlı iyi mi (isabet, net, t) ve İKİ rejimde de mi?
2) RADAR (ileriye dönük kâğıt, saatte bir): laboratuvar modeliyle canlı evren puanlanır; eşiği geçen en iyi 5 aday + aynı saatten
   RASTGELE 5 kontrol varlığı kaydedilir; 24 sa sonra gerçek mumlarla sonuçlanır. "Erken teşhis çalışıyor mu" sorusunun tek dürüst
   cevabı: radar isabeti/neti kontrolden ve başabaştan n>=30, |t|>=2, en az 3 gün ile iyi mi.
Hiçbir emir/ayar değiştirmez. Çıktı: data/runway_lab.json, data/runway_radar.json (deploy dışı). Panel + Co-Pilot okur.
"""
from __future__ import annotations

import bisect
import json
import math
import os
import random
import re
import threading
import time
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from services.engine import trial_bar as _tb
from services.engine.behavior_atlas import adr_at, first_touch

BASE = "https://data-api.binance.vision/api/v3"
FUT = "https://fapi.binance.com"
ANN = "https://www.binance.com/bapi/composite/v1/public/cms/article/list/query"
FUT_DAYS = 29                         # Binance açık pozisyon / long-short geçmişi yalnız son ~30 gün
LAB_PATH = os.path.join(os.getcwd(), "data", "runway_lab.json")
RADAR_PATH = os.path.join(os.getcwd(), "data", "runway_radar.json")
TP, SL, H = 4.0, 2.0, 24
# Etiket çeşitleri (17 Eki ilk koşu: +4/-2'de üst dilim isabeti x1.28 ama stop da arttı, net tabandan kötü -> öncüller OYNAKLIK öngörüyor).
# 4/4 saf YÖN sınamasıdır (simetrik). Radar testte en iyi neti veren etiketin modelini kullanır.
LEVELS = [(4.0, 2.0), (4.0, 4.0), (5.0, 3.0)]
COST = 0.40
EVERY = 3
DAYS = 75
UNIVERSE_N = 80
TRAIN_FRAC = 0.6
SHRINK = 50.0                         # dilim isabetinin tabana doğru büzülmesi (sözde örnek)
BINS = 5
LAB_REFRESH_S = 24 * 3600.0
RADAR_EVERY_S = 3600.0
RADAR_TOP, RADAR_CTRL, RADAR_RULE = 5, 5, 5
EVIDENCE_N, T_SIG, MIN_DAYS = 30, 2.0, 3
FORWARD_TRIALS = 2          # ileriye dönük sınanan hipotez sayısı (RADAR + KURAL): deneme barajı (trial_bar) buna göre
STABLE = {"USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDP", "EUR", "AEUR", "USDE", "USD1", "BFUSD", "XUSD", "PAXG", "EURI", "USDS", "PYUSD"}
# YÖN ÖNCÜLLERİ (17 Eki 3. koşu: fiyat/hacim/emir akışı hareketi buluyor, yönü değil): vadeli piyasa konumlanması ve katalizör.
FUT_FEATS = ("fund", "fund_chg", "oi4", "oi24", "lsr", "lsr_chg24", "ftaker4", "basis", "basis_chg24", "hour")
CAT_FEATS = ("cat_pos", "cat_neg")
FEATS = ("ret1h", "ret4h", "ret24h", "ret72h", "off_hi24", "off_hi72", "pos24", "vol_ratio", "squeeze", "adr", "rs24", "btc4h",
         "tbr4", "tbr24", "tbr_delta") + FUT_FEATS + CAT_FEATS
LABELS = {"ret1h": "1 sa getiri", "ret4h": "4 sa getiri", "ret24h": "24 sa getiri", "ret72h": "72 sa getiri",
          "off_hi24": "24 sa zirveden uzaklık", "off_hi72": "72 sa zirveden uzaklık", "pos24": "24 sa aralıkta konum",
          "vol_ratio": "hacim oranı (4 sa / 7 g)", "squeeze": "sıkışma (ADR3/ADR14)", "adr": "ADR14 (oynaklık)",
          "rs24": "BTC'ye göre güç (24 sa)", "btc4h": "BTC 4 sa", "regime": "BTC 7 g rejimi",
          "tbr4": "agresif alıcı payı (4 sa)", "tbr24": "agresif alıcı payı (24 sa)", "tbr_delta": "alıcı payı değişimi (4 sa - 7 g)",
          "fund": "fonlama oranı (bps)", "fund_chg": "fonlama değişimi (son - 3 g ort.)", "oi4": "açık pozisyon değişimi 4 sa %",
          "oi24": "açık pozisyon değişimi 24 sa %", "lsr": "long/short hesap oranı", "lsr_chg24": "long/short oranı değişimi 24 sa",
          "ftaker4": "vadeli alıcı/satıcı oranı (4 sa)", "basis": "vadeli prim (bps)", "basis_chg24": "vadeli prim değişimi 24 sa",
          "hour": "günün saati (UTC, kapanış)", "cat_pos": "olumlu duyuru ≤72 sa (listeleme)", "cat_neg": "olumsuz duyuru ≤7 g (delist/izleme)"}

Bar = Sequence[float]                 # (t_ms, o, h, l, c, quote_vol, taker_buy_quote_vol)


# ── saf hesaplar ──────────────────────────────────────────────────────────────────────────────────
def t_stat(xs: Sequence[float]) -> Optional[float]:
    n = len(xs)
    if n < 3:
        return None
    m = sum(xs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
    return round(m / (sd / math.sqrt(n)), 2) if sd > 0 else None


def btc_index(btc: Sequence[Bar]) -> Dict[int, int]:
    return {int(b[0]): i for i, b in enumerate(btc)}


def features(bars: Sequence[Bar], i: int, btc: Sequence[Bar], bidx: Dict[int, int]) -> Optional[Dict[str, Any]]:
    """i. barın KAPANIŞINDA bilinenler (i dahil, sonrası yok)."""
    if i < 24 * 15 or i >= len(bars):
        return None
    c = bars[i][4]
    if c <= 0:
        return None
    r = lambda k: (c / bars[i - k][4] - 1) * 100.0 if bars[i - k][4] > 0 else 0.0
    w24, w72 = bars[i - 23:i + 1], bars[i - 71:i + 1]
    hi24, lo24, hi72 = max(b[2] for b in w24), min(b[3] for b in w24), max(b[2] for b in w72)
    qv4 = sum(b[5] for b in bars[i - 3:i + 1])
    qv7 = sum(b[5] for b in bars[i - 167:i + 1]) / 42.0
    adr14, adr3 = adr_at(bars, i, 14), adr_at(bars, i, 3)
    # EMİR AKIŞI (17 Eki 2. koşu: fiyat öncülleri yönü ayırmıyor): agresif alıcının (taker buy) hacim payı; mumda yoksa nötr 0.5
    def tbr(seg):
        q = sum(b[5] for b in seg)
        return (sum(b[6] for b in seg) / q) if q > 0 and all(len(b) > 6 for b in seg) else 0.5
    tb4, tb24, tb7 = tbr(bars[i - 3:i + 1]), tbr(bars[i - 23:i + 1]), tbr(bars[i - 167:i + 1])
    j = bidx.get(int(bars[i][0]))
    if j is None or j < 169 or not adr14:
        return None
    bc = btc[j][4]
    f = {"ret1h": r(1), "ret4h": r(4), "ret24h": r(24), "ret72h": r(72),
         "off_hi24": (hi24 / c - 1) * 100.0, "off_hi72": (hi72 / c - 1) * 100.0,
         "pos24": (c - lo24) / (hi24 - lo24) if hi24 > lo24 else 0.5,
         "vol_ratio": qv4 / qv7 if qv7 > 0 else 1.0, "squeeze": (adr3 / adr14) if adr3 else 1.0, "adr": adr14,
         "rs24": r(24) - (bc / btc[j - 24][4] - 1) * 100.0, "btc4h": (bc / btc[j - 4][4] - 1) * 100.0,
         "regime": "YUKARI" if bc > btc[j - 168][4] else "AŞAĞI", "tbr4": tb4, "tbr24": tb24, "tbr_delta": tb4 - tb7}
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in f.items()}


def outcome(bars: Sequence[Bar], i: int, tp: float = TP, sl: float = SL, h: int = H, cost: float = COST) -> Optional[Tuple[str, float]]:
    o = first_touch(bars, i, tp, sl, h)
    if o is None:
        return None
    g = tp if o == "TP" else (-sl if o == "SL" else (bars[i + h][4] / bars[i][4] - 1) * 100.0)
    return o, round(g - cost, 4)


def _asof(series: Sequence[Tuple[int, float]], t_ms: int, max_age_ms: int) -> Optional[float]:
    """t_ms anında bilinen SON değer (zaman damgası <= t_ms ve en çok max_age_ms eski); yoksa None."""
    if not series:
        return None
    k = bisect.bisect_right(_keys(series), t_ms) - 1
    if k < 0 or t_ms - series[k][0] > max_age_ms:
        return None
    return series[k][1]


_KEYS: Dict[int, Tuple[Any, List[int]]] = {}


def _keys(series: Sequence[Tuple[int, float]]) -> List[int]:
    hit = _KEYS.get(id(series))
    if hit is None or hit[0] is not series or len(hit[1]) != len(series):
        hit = (series, [x[0] for x in series])
        _KEYS[id(series)] = hit
        if len(_KEYS) > 2000:
            _KEYS.clear()
            _KEYS[id(series)] = hit
    return hit[1]


def fut_features(fs: Dict[str, List[Tuple[int, float]]], t_ms: int) -> Dict[str, Optional[float]]:
    """Vadeli konumlanma öncülleri t_ms anında (yalnız geçmiş). Varlık vadelide yoksa ya da veri yoksa None (uydurulmaz)."""
    H1, H8 = 3600_000, 8 * 3600_000
    fu, oi, ls, tk = fs.get("fund") or [], fs.get("oi") or [], fs.get("lsr") or [], fs.get("taker") or []
    out: Dict[str, Optional[float]] = {k: None for k in FUT_FEATS}
    out["hour"] = float((t_ms // 3600_000) % 24)                   # vadeli değil ama dışsal zaman öncülü (her varlıkta var)
    pr = fs.get("prem") or []
    p_now, p24 = _asof(pr, t_ms, 2 * H1), _asof(pr, t_ms - 24 * H1, 2 * H1)
    if p_now is not None:
        out["basis"] = round(p_now, 4)
        out["basis_chg24"] = round(p_now - p24, 4) if p24 is not None else None
    f_now = _asof(fu, t_ms, H8 + H1)
    if f_now is not None:
        out["fund"] = round(f_now, 4)
        prev = [v for ts, v in fu if t_ms - 3 * 86400_000 <= ts < t_ms - H8]
        out["fund_chg"] = round(f_now - sum(prev) / len(prev), 4) if prev else None
    o_now, o4, o24 = _asof(oi, t_ms, 2 * H1), _asof(oi, t_ms - 4 * H1, 2 * H1), _asof(oi, t_ms - 24 * H1, 2 * H1)
    if o_now and o4:
        out["oi4"] = round((o_now / o4 - 1) * 100.0, 4)
    if o_now and o24:
        out["oi24"] = round((o_now / o24 - 1) * 100.0, 4)
    l_now, l24 = _asof(ls, t_ms, 2 * H1), _asof(ls, t_ms - 24 * H1, 2 * H1)
    if l_now is not None:
        out["lsr"] = round(l_now, 4)
        out["lsr_chg24"] = round(l_now - l24, 4) if l24 is not None else None
    tks = [v for ts, v in tk if t_ms - 4 * H1 < ts <= t_ms]
    out["ftaker4"] = round(sum(tks) / len(tks), 4) if tks else None
    return out


def cat_features(events: Sequence[Tuple[int, str, frozenset]], base: str, t_ms: int) -> Dict[str, float]:
    """Binance duyurusu (yalnız t_ms'den ÖNCE yayımlanan): son 72 sa olumlu (listeleme/vadeli listeleme), son 7 g olumsuz (delist/izleme)."""
    pos = any(k == "POS" and base in toks and t_ms - 72 * 3600_000 <= ts <= t_ms for ts, k, toks in events)
    neg = any(k == "NEG" and base in toks and t_ms - 7 * 86400_000 <= ts <= t_ms for ts, k, toks in events)
    return {"cat_pos": 1.0 if pos else 0.0, "cat_neg": 1.0 if neg else 0.0}


def samples_for(sym: str, bars: Sequence[Bar], btc: Sequence[Bar], bidx: Dict[int, int], every: int = EVERY,
                ext: Optional[Callable[[int], Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    out = []
    for i in range(24 * 15, len(bars) - H - 1, every):
        f = features(bars, i, btc, bidx)
        if not f:
            continue
        if ext:
            f.update(ext(int(bars[i][0]) + 3600_000))              # mum KAPANIŞ anı
        lv = {}
        for tp, sl in LEVELS:
            oc = outcome(bars, i, tp, sl)
            if oc:
                lv[f"{tp:g}/{sl:g}"] = oc
        if len(lv) != len(LEVELS):
            continue
        p0 = lv[f"{TP:g}/{SL:g}"]
        out.append({"ts": int(bars[i][0]) // 1000, "sym": sym, "f": f, "o": p0[0], "net": p0[1], "lv": lv})
    return out


def edges_of(vals: List[float], bins: int = BINS) -> List[float]:
    s = sorted(vals)
    return [s[int(len(s) * k / bins)] for k in range(1, bins)] if len(s) >= bins * 10 else []


def bucket(v: float, edges: Sequence[float]) -> int:
    b = 0
    for e in edges:
        if v > e:
            b += 1
    return b


def fit(train: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Özellik başına dilim sınırları + büzülmüş log-kaldıraç. Rejim kategorik özellik."""
    n = len(train)
    base = sum(1 for s in train if s["o"] == "TP") / n if n else 0.0
    model: Dict[str, Any] = {"base": round(base, 4), "n": n, "feats": {}}
    if not n or base <= 0:
        return model
    for k in FEATS + ("regime",):
        if k == "regime":
            keys = ["AŞAĞI", "YUKARI"]
            idx = lambda s: keys.index(s["f"]["regime"])
            edges: List[float] = []
        else:
            edges = edges_of([s["f"][k] for s in train if s["f"].get(k) is not None])
            if not edges:
                continue
            keys = [str(b) for b in range(len(edges) + 1)]
            idx = lambda s, e=edges, kk=k: bucket(s["f"][kk], e)
        cnt = [[0, 0, 0.0] for _ in keys]                           # n, TP, net toplamı
        for s in train:
            if k != "regime" and s["f"].get(k) is None:            # ölçülmemiş (vadeli yok / geçmiş yok): sayılmaz
                continue
            c = cnt[idx(s)]
            c[0] += 1
            c[1] += s["o"] == "TP"
            c[2] += s["net"]
        ll = []
        for c in cnt:
            p = (c[1] + SHRINK * base) / (c[0] + SHRINK)
            ll.append(round(math.log(p / base), 4))
        model["feats"][k] = {"edges": [round(e, 4) for e in edges], "keys": keys, "ll": ll,
                             "n": [c[0] for c in cnt], "hit": [round(c[1] / c[0], 4) if c[0] else None for c in cnt],
                             "net": [round(c[2] / c[0], 3) if c[0] else None for c in cnt]}
    return model


def score(model: Dict[str, Any], f: Dict[str, Any]) -> float:
    s = 0.0
    for k, m in (model.get("feats") or {}).items():
        if k == "regime":
            if f.get("regime") in m["keys"]:
                s += m["ll"][m["keys"].index(f["regime"])]
        elif f.get(k) is not None:
            s += m["ll"][bucket(f[k], m["edges"])]
    return round(s, 4)


def _stats(sel: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(sel)
    if not n:
        return {"n": 0}
    nets = [s["net"] for s in sel]
    return {"n": n, "hit": round(sum(1 for s in sel if s["o"] == "TP") / n, 4), "sl": round(sum(1 for s in sel if s["o"] == "SL") / n, 4),
            "net_mean": round(sum(nets) / n, 3), "t": t_stat(nets), "days": len({s["ts"] // 86400 for s in sel})}


def breakeven_hit(tp: float = TP, sl: float = SL, cost: float = COST) -> float:
    """Zaman aşımını yok sayan kaba başabaş: p*(tp-c) = (1-p)*(sl+c)."""
    return round((sl + cost) / (tp + sl), 4)


def evaluate(samples: Sequence[Dict[str, Any]], train_frac: float = TRAIN_FRAC, tp: float = TP, sl: float = SL) -> Dict[str, Any]:
    ss = sorted(samples, key=lambda s: s["ts"])
    if len(ss) < 500:
        return {"ok": False, "error": f"örnek az ({len(ss)})"}
    cut_ts = ss[int(len(ss) * train_frac)]["ts"]
    train = [s for s in ss if s["ts"] < cut_ts]
    test = [s for s in ss if s["ts"] >= cut_ts]
    model = fit(train)
    tr_scores = sorted(score(model, s["f"]) for s in train)
    thr = tr_scores[int(len(tr_scores) * 0.9)] if tr_scores else 0.0
    for s in test:
        s["score"] = score(model, s["f"])
    top = [s for s in test if s["score"] >= thr]
    feat_rows = []
    for k, m in model["feats"].items():
        if k == "regime":
            te_idx = lambda s: m["keys"].index(s["f"]["regime"])
        else:
            te_idx = lambda s, e=m["edges"], kk=k: bucket(s["f"][kk], e)
        te = [[0, 0] for _ in m["keys"]]
        for s in test:
            if k != "regime" and s["f"].get(k) is None:
                continue
            c = te[te_idx(s)]
            c[0] += 1
            c[1] += s["o"] == "TP"
        base_te = sum(1 for s in test if s["o"] == "TP") / len(test)
        tl = [round((c[1] / c[0]) / base_te, 3) if c[0] and base_te else None for c in te]
        trl = [round(h / model["base"], 3) if h is not None and model["base"] else None for h in m["hit"]]
        # tutarlılık: eğitim ve testte en iyi dilim aynı yönde mi (en iyi dilimin test kaldıracı > 1.1)
        best = max(range(len(m["ll"])), key=lambda b: m["ll"][b])
        feat_rows.append({"feat": k, "label": LABELS.get(k, k), "edges": m["edges"], "keys": m["keys"], "train_lift": trl, "test_lift": tl,
                          "best_bucket": best, "best_train_lift": trl[best], "best_test_lift": tl[best],
                          "consistent": bool(tl[best] and trl[best] and tl[best] > 1.1 and trl[best] > 1.1)})
    feat_rows.sort(key=lambda r: -(r["best_test_lift"] or 0))
    by_rg = {rg: {"top": _stats([s for s in top if s["f"]["regime"] == rg]), "all": _stats([s for s in test if s["f"]["regime"] == rg])}
             for rg in ("YUKARI", "AŞAĞI")}
    st_top, st_all = _stats(top), _stats(test)
    prof = {k: round(sorted(s["f"][k] for s in top)[len(top) // 2], 3) for k in ("ret24h", "off_hi24", "pos24", "vol_ratio", "squeeze")} if top else {}
    verdict = _verdict(st_top, st_all, by_rg)
    return {"ok": True, "n": len(ss), "n_train": len(train), "n_test": len(test), "cut_ts": cut_ts, "threshold": thr,
            "base_train": model["base"], "test_all": st_all, "test_top": st_top, "by_regime": by_rg, "top_profile": prof,
            "breakeven_hit": breakeven_hit(tp, sl), "features": feat_rows, "verdict": verdict, "model": model, "tp": tp, "sl": sl,
            "level": f"{tp:g}/{sl:g}",
            "rule": f"+%{tp:g} önce / -%{sl:g} önce / {H} sa; maliyet %{COST:g}; hüküm yalnız TEST döneminde (zamanda ayrık)"}


def _verdict(top: Dict[str, Any], allt: Dict[str, Any], by_rg: Dict[str, Any]) -> str:
    if top.get("n", 0) < EVIDENCE_N:
        return "kanıt yok (test üst dilimi n<30)"
    both = all((by_rg[rg]["top"].get("n", 0) >= EVIDENCE_N and by_rg[rg]["top"]["hit"] > by_rg[rg]["all"].get("hit", 1))
               for rg in ("YUKARI", "AŞAĞI") if by_rg[rg]["all"].get("n"))
    if (top.get("t") or 0) >= T_SIG and top["net_mean"] > 0:
        return "POZİTİF (testte kârlı)" + ("; iki rejimde de tabandan iyi" if both else "; tek rejim — radar teyidi şart")
    if top["hit"] > allt.get("hit", 1) and top["net_mean"] > allt.get("net_mean", 0):
        return "SIRALAMA VAR ama kâr yok (tabandan iyi, maliyet sonrası negatif/anlamsız)"
    if top["hit"] > allt.get("hit", 1) * 1.1 and top.get("sl", 0) > allt.get("sl", 1):
        return "OYNAKLIK SEÇİYOR (hedef isabeti tabandan iyi ama stop da arttı; net tabandan kötü — yön öngörüsü yok)"
    return "NEGATİF/ayırmıyor (testte üst dilim tabandan iyi değil)"


# TASFİYE DÖNÜŞÜ kuralı (17 Eki admin onayı; eşikler SABİT, öğrenilmiyor). Hipotez: kaldıraçlı alıcılar silinince (dip + prim düşüşü +
# açık pozisyon düşüşü) fiyat dönebilir. Bu, modelden bağımsız ayrı bir kâğıt kuralıdır. KİMLİK: TASFIYE_V1 (eşik değişirse V2 yeni kimlik).
KURAL_ID = "TASFIYE_V1"
KURAL = {"off_hi24_min": 3.0, "basis_chg24_max": 0.0, "oi24_max": 0.0}


def kural_fires(f: Dict[str, Any]) -> bool:
    """Üç koşul da ölçülmüş olmalı (None = yok sayılır, uydurulmaz)."""
    o, b, oi = f.get("off_hi24"), f.get("basis_chg24"), f.get("oi24")
    if o is None or b is None or oi is None:
        return False
    return o >= KURAL["off_hi24_min"] and b <= KURAL["basis_chg24_max"] and oi <= KURAL["oi24_max"]


def rule_stats(samples: Sequence[Dict[str, Any]], tp: float, sl: float) -> Dict[str, Any]:
    key = f"{tp:g}/{sl:g}"
    fired = [dict(s, o=s["lv"][key][0], net=s["lv"][key][1]) for s in samples if key in (s.get("lv") or {}) and kural_fires(s["f"])]
    base = [dict(s, o=s["lv"][key][0], net=s["lv"][key][1]) for s in samples if key in (s.get("lv") or {})]
    by_rg = {rg: _stats([s for s in fired if s["f"]["regime"] == rg]) for rg in ("YUKARI", "AŞAĞI")}
    return {"id": KURAL_ID, "level": key, "rule": KURAL, "fired": _stats(fired), "base": _stats(base), "by_regime": by_rg}


def usable(r: Dict[str, Any]) -> bool:
    """Radar için anlamlı model: en az bir öncül öğrenilmiş VE üst dilim testi gerçekten süzüyor (testin yarısından az).
    (Hiç isabet olmayan çeşitte model boş kalır, tüm test 'üst dilim' olur ve sabit net yanıltıcı biçimde 'en iyi' görünürdü.)"""
    tt, ta = r.get("test_top") or {}, r.get("test_all") or {}
    return bool(r.get("ok") and (r.get("model") or {}).get("feats") and tt.get("n") and ta.get("n") and tt["n"] < 0.5 * ta["n"])


def evaluate_levels(samples: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Her etiket çeşidi ayrı eğitilip ayrı test edilir; radar testte en iyi üst-dilim netini veren çeşidin modelini kullanır."""
    reps = []
    for tp, sl in LEVELS:
        key = f"{tp:g}/{sl:g}"
        view = [dict(s, o=s["lv"][key][0], net=s["lv"][key][1]) for s in samples if key in (s.get("lv") or {})]
        if not view:
            view = [s for s in samples] if (tp, sl) == (TP, SL) else []
        reps.append(evaluate(view, tp=tp, sl=sl))
    ok = [r for r in reps if usable(r)]
    if not ok:
        return reps[0]
    best = max(ok, key=lambda r: (r["test_top"].get("net_mean") or -99))
    out = dict(best)
    out["variants"] = [{"level": r.get("level"), "test_all": r.get("test_all"), "test_top": r.get("test_top"), "by_regime": r.get("by_regime"),
                        "breakeven_hit": r.get("breakeven_hit"), "verdict": r.get("verdict"),
                        "consistent": [f["label"] for f in r.get("features") or [] if f.get("consistent")]} for r in ok]
    return out


# ── IO ────────────────────────────────────────────────────────────────────────────────────────────
def _get(url: str, timeout: float = 20.0) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read())


def universe(n: int = UNIVERSE_N, get: Callable[[str], Any] = _get) -> List[str]:
    rows = get(f"{BASE}/ticker/24hr")
    out = []
    for r in rows:
        s = r.get("symbol", "")
        if not s.endswith("USDT"):
            continue
        b = s[:-4]
        if b in STABLE or b.endswith(("UP", "DOWN", "BULL", "BEAR")) or float(r.get("lastPrice") or 0) <= 0:
            continue
        out.append((float(r.get("quoteVolume") or 0), s))
    return [s for _, s in sorted(out, reverse=True)[:n]]


def klines(sym: str, start_ms: int, end_ms: Optional[int] = None, get: Callable[[str], Any] = _get) -> List[List[float]]:
    out: List[List[float]] = []
    s, end = start_ms, end_ms or int(time.time() * 1000)
    while s < end:
        part = get(f"{BASE}/klines?symbol={sym}&interval=1h&limit=1000&startTime={s}")
        if not part:
            break
        out += [[int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[7]), float(x[10])] for x in part]
        s = int(part[-1][0]) + 3600_000
        if len(part) < 1000:
            break
        time.sleep(0.05)
    now_ms = int(time.time() * 1000)
    return [b for b in out if b[0] + 3600_000 <= now_ms]          # yalnız kapanmış mumlar


def fetch_futures(sym: str, start_ms: int, get: Callable[[str], Any] = _get, end_ms: Optional[int] = None) -> Dict[str, List[Tuple[int, float]]]:
    """Fonlama (uzun geçmiş), açık pozisyon / long-short / vadeli alıcı-satıcı oranı (son ~30 g, 1 sa). Vadelide olmayan sembol: boş."""
    end_ms = end_ms or int(time.time() * 1000)
    out: Dict[str, List[Tuple[int, float]]] = {"fund": [], "oi": [], "lsr": [], "taker": [], "prem": []}
    try:                                                            # vadeli prim (premium index) 1 sa; uzun geçmiş; kapanış anına damgalı
        s = start_ms - 2 * 86400_000
        while s < end_ms:
            part = get(f"{FUT}/fapi/v1/premiumIndexKlines?symbol={sym}&interval=1h&startTime={s}&limit=1500")
            if not isinstance(part, list) or not part:
                break
            out["prem"] += [(int(x[0]) + 3600_000, float(x[4]) * 1e4) for x in part]
            s = int(part[-1][0]) + 3600_000
            if len(part) < 1500:
                break
    except Exception:
        out["prem"] = []
    try:
        s = start_ms - 4 * 86400_000
        while s < end_ms:
            part = get(f"{FUT}/fapi/v1/fundingRate?symbol={sym}&startTime={s}&limit=1000")
            if not isinstance(part, list) or not part:
                break
            out["fund"] += [(int(x["fundingTime"]), float(x["fundingRate"]) * 1e4) for x in part]
            s = int(part[-1]["fundingTime"]) + 1
            if len(part) < 1000:
                break
    except Exception:
        out["fund"] = []
    hist_start = max(start_ms, end_ms - FUT_DAYS * 86400_000)
    # Damga anlamı (18 Eki ölçüldü, BTCUSDT vadeli 1 sa mumlarıyla): oi/lsr = saat başı ANLIK görüntü (damga = bilindiği an);
    # taker = DÖNEM BAŞI damgalı (ts..ts+1 sa'nın oranı). Kapanışa (+1 sa) kaydırılmazsa laboratuvar karar anından SONRAKİ saati görür
    # (gelecek sızıntısı; freqtrade lookahead-analysis dersi); canlı radar o saati henüz göremediği için laboratuvar canlıyla da uyuşmaz.
    for key, path, fld, shift in (("oi", "openInterestHist", "sumOpenInterestValue", 0), ("lsr", "globalLongShortAccountRatio", "longShortRatio", 0),
                                  ("taker", "takerlongshortRatio", "buySellRatio", 3600_000)):
        try:
            s = hist_start
            while s < end_ms:
                part = get(f"{FUT}/futures/data/{path}?symbol={sym}&period=1h&limit=500&startTime={s}")
                if not isinstance(part, list) or not part:
                    break
                out[key] += [(int(x["timestamp"]) + shift, float(x[fld])) for x in part]
                s = int(part[-1]["timestamp"]) + 1
                if len(part) < 500:
                    break
                time.sleep(0.05)
        except Exception:
            out[key] = []
    for k in out:
        out[k] = sorted(x for x in out[k] if x[0] <= end_ms)
    return out


NEG_WORDS = ("DELIST", "MONITORING TAG", "CEASE", "REMOVAL", "WILL REMOVE")


def title_tokens(title: str) -> frozenset:
    return frozenset(re.findall(r"\b[A-Z0-9]{2,12}\b", title or ""))


def fetch_events(days: int, get: Callable[[str], Any] = _get, pages: int = 8) -> List[Tuple[int, str, frozenset]]:
    """Binance duyuruları: 48 = yeni listeleme (olumlu; başlıkta delist/izleme geçerse olumsuz), 161 = delist (olumsuz).
    Dönen: (yayın ms, 'POS'|'NEG', başlıktaki büyük harf kodlar). Ulaşılamazsa boş liste (öncül 0 kalır, uydurulmaz)."""
    since = int((time.time() - days * 86400) * 1000)
    out: List[Tuple[int, str, frozenset]] = []
    for cat in (48, 161):
        for page in range(1, pages + 1):
            try:
                d = get(f"{ANN}?type=1&catalogId={cat}&pageNo={page}&pageSize=50")
                arts = ((((d or {}).get("data") or {}).get("catalogs") or [{}])[0] or {}).get("articles") or []
            except Exception:
                arts = []
            if not arts:
                break
            for a in arts:
                ts, title = int(a.get("releaseDate") or 0), str(a.get("title") or "")
                kind = "NEG" if cat == 161 or any(w in title.upper() for w in NEG_WORDS) else "POS"
                out.append((ts, kind, title_tokens(title)))
            if min(int(a.get("releaseDate") or 0) for a in arts) < since:
                break
            time.sleep(0.1)
    return sorted(out)


def _save(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(tmp, path)


def _load(path: str, default: Any) -> Any:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def ext_fn(fs: Dict[str, List[Tuple[int, float]]], events: Sequence[Tuple[int, str, frozenset]], base: str) -> Callable[[int], Dict[str, Any]]:
    return lambda t_ms: {**fut_features(fs, t_ms), **cat_features(events, base, t_ms)}


def coverage(samples: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    n = max(1, len(samples))
    cov: Dict[str, Any] = {k: round(sum(1 for s in samples if s["f"].get(k) is not None) / n, 3) for k in FUT_FEATS}
    cov.update({k: sum(1 for s in samples if s["f"].get(k)) for k in CAT_FEATS})
    return cov


def combine(windows: Sequence[Tuple[str, Dict[str, Any]]]) -> Dict[str, Any]:
    """İki pencerenin (75 g spot / 29 g vadeli) çeşitleri tek tabloda; radar testte en iyi üst-dilim netini veren çeşidin modelini kullanır."""
    ok = [(w, r) for w, r in windows if usable(r)]
    if not ok:
        return dict(windows[0][1]) if windows else {"ok": False, "error": "veri yok"}
    best_w, best = max(ok, key=lambda wr: (wr[1].get("test_top") or {}).get("net_mean") or -99)
    out = dict(best)
    out["window"] = best_w
    out["variants"] = [dict(v, window=w) for w, r in ok for v in (r.get("variants") or [])]
    return out


def run_lab(days: int = DAYS, n: int = UNIVERSE_N, path: str = LAB_PATH) -> Dict[str, Any]:
    start = int((time.time() - days * 86400) * 1000)
    btc = klines("BTCUSDT", start - 8 * 86400_000)
    bidx = btc_index(btc)
    events = fetch_events(days + 3)
    samples: List[Dict[str, Any]] = []
    syms = universe(n)
    for s in syms:
        try:
            fs = fetch_futures(s, start)
            samples += samples_for(s, klines(s, start), btc, bidx, ext=ext_fn(fs, events, s[:-4]))
        except Exception:
            continue
        time.sleep(0.05)
    fut_from = int(time.time()) - FUT_DAYS * 86400
    fut_samples = [x for x in samples if x["ts"] >= fut_from]
    rep = combine([(f"{days} g", evaluate_levels(samples)), (f"son {FUT_DAYS} g (vadeli)", evaluate_levels(fut_samples))])
    rep.update({"ts": time.time(), "symbols": len(syms), "days": days, "coverage": coverage(samples), "events": len(events),
                "coverage_fut_window": coverage(fut_samples)})
    # Kural sonucu: kural zaten bu veriyi görerek tasarlandı -> bu yalnız ön bakış; asıl sınama radar (ileriye dönük) kayıtlarıdır
    tp0, sl0 = float(rep.get("tp") or TP), float(rep.get("sl") or SL)
    rep["tasfiye_kural"] = {"on_bakis": True, "fut29": rule_stats(fut_samples, tp0, sl0), "all": rule_stats(samples, tp0, sl0)}
    _save(path, rep)
    return rep


class RunwayRadar:
    """Saatlik ileriye dönük kâğıt: modelin en iyi 5 adayı + rastgele 5 kontrol; 24 sa sonra gerçek mumla sonuç."""

    def __init__(self, lab_path: str = LAB_PATH, path: str = RADAR_PATH, get: Callable[[str], Any] = _get):
        self.lab_path, self.path, self._get = lab_path, path, get
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self.data: Dict[str, Any] = _load(path, {"rows": [], "last_scan": 0.0, "candidates": []})
        self.lab: Dict[str, Any] = _load(lab_path, {})
        self._lab_busy = False

    def _klines(self, sym: str, start_ms: int, end_ms: Optional[int] = None) -> List[List[float]]:
        return klines(sym, start_ms, end_ms, get=self._get)

    def scan(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        model = (self.lab or {}).get("model")
        if not model or not (self.lab or {}).get("ok"):
            return []
        now = now or time.time()
        start = int((now - 17 * 86400) * 1000)
        btc = self._klines("BTCUSDT", start - 8 * 86400_000)
        bidx = btc_index(btc)
        scored = []
        try:
            events = fetch_events(10, get=self._get, pages=2)
        except Exception:
            events = []
        for s in universe(UNIVERSE_N, get=self._get):
            try:
                bars = self._klines(s, start)
            except Exception:
                continue
            f = features(bars, len(bars) - 1, btc, bidx) if bars else None
            if f:
                try:
                    t_close = int(bars[-1][0]) + 3600_000
                    f.update(ext_fn(fetch_futures(s, t_close - 2 * 86400_000, get=self._get, end_ms=t_close), events, s[:-4])(t_close))
                except Exception:
                    pass
                scored.append({"sym": s, "price": bars[-1][4], "bar_ts": int(bars[-1][0]) // 1000, "score": score(model, f), "f": f})
            time.sleep(0.03)
        if not scored:
            return []
        thr = float(self.lab.get("threshold") or 0)
        ranked = sorted(scored, key=lambda x: -x["score"])
        picks = [x for x in ranked if x["score"] >= thr][:RADAR_TOP]
        rest = [x for x in scored if x not in picks]
        ctrl = random.Random(int(now // 3600)).sample(rest, min(RADAR_CTRL, len(rest)))
        tp, sl = float(self.lab.get("tp") or TP), float(self.lab.get("sl") or SL)
        fired = sorted((x for x in scored if kural_fires(x["f"])), key=lambda x: -x["f"]["off_hi24"])[:RADAR_RULE]
        rows = ([dict(x, kind="RADAR", ts=round(now), tp=tp, sl=sl) for x in picks] + [dict(x, kind="KONTROL", ts=round(now), tp=tp, sl=sl) for x in ctrl]
                + [dict(x, kind="KURAL", ts=round(now), tp=tp, sl=sl, rule=KURAL_ID) for x in fired])
        with self._lock:
            self.data["rows"] = (self.data.get("rows") or []) + rows
            self.data["rows"] = self.data["rows"][-6000:]
            self.data["last_scan"] = now
            self.data["candidates"] = [{k: x[k] for k in ("sym", "price", "score")} | {"f": {k: x["f"][k] for k in ("ret24h", "off_hi24", "vol_ratio", "regime")}}
                                       for x in ranked[:10]]
            self.data["threshold"] = thr
            _save(self.path, self.data)
        return rows

    def resolve(self, now: Optional[float] = None) -> int:
        """24 sa dolmuş kayıtları gerçek 1 sa mumlarla sonuçlandırır (giriş = puanlama anındaki son kapanmış mum kapanışı)."""
        now = now or time.time()
        todo = [r for r in self.data.get("rows") or [] if "o" not in r and now - r["bar_ts"] > (H + 2) * 3600]
        done = 0
        for r in todo[:200]:
            try:
                bars = self._klines(r["sym"], (r["bar_ts"]) * 1000, (r["bar_ts"] + (H + 2) * 3600) * 1000)
            except Exception:
                continue
            if len(bars) < H + 1 or int(bars[0][0]) // 1000 != r["bar_ts"]:
                r["o"], r["net"] = "VERİ_YOK", None
                continue
            oc = outcome(bars, 0, float(r.get("tp") or TP), float(r.get("sl") or SL))
            if oc:
                r["o"], r["net"] = oc
                done += 1
            time.sleep(0.03)
        if todo:
            with self._lock:
                _save(self.path, self.data)
        return done

    def report(self) -> Dict[str, Any]:
        rows = [r for r in self.data.get("rows") or [] if r.get("o") in ("TP", "SL", "TO")]
        def st(kind):
            sel = [{"o": r["o"], "net": r["net"], "ts": r["ts"]} for r in rows if r["kind"] == kind]
            return _stats(sel)
        rad, ctl, kur = st("RADAR"), st("KONTROL"), st("KURAL")
        # deneme barajı: ileriye dönük iki hipotez (RADAR, KURAL) aynı kanıt kapısına aday -> t barajı 2 denemeye göre
        rad["bar"], kur["bar"] = _tb.bar(rad.get("t"), FORWARD_TRIALS), _tb.bar(kur.get("t"), FORWARD_TRIALS)
        pend = sum(1 for r in self.data.get("rows") or [] if "o" not in r)
        v = "kanıt yok"
        if rad.get("n", 0) >= EVIDENCE_N and rad.get("days", 0) >= MIN_DAYS:
            if rad["bar"]["clears"] and rad["net_mean"] > 0:
                v = "POZİTİF (kâğıda bağlamaya aday)"
            elif (rad.get("t") or 0) >= T_SIG and rad["net_mean"] > 0:
                v = f"aday (deneme barajı altında: {rad['bar']['note']})"
            elif rad["hit"] > ctl.get("hit", 1):
                v = "kontrolden iyi, kâr kanıtı yok"
            else:
                v = "AYIRMIYOR"
        lab = self.lab or {}
        kv = "kanıt yok"
        if kur.get("n", 0) >= EVIDENCE_N and kur.get("days", 0) >= MIN_DAYS:
            kv = "POZİTİF (kâğıda bağlamaya aday)" if (kur["bar"]["clears"] and kur["net_mean"] > 0) else (
                f"aday (deneme barajı altında: {kur['bar']['note']})" if ((kur.get("t") or 0) >= T_SIG and kur["net_mean"] > 0) else
                "kontrolden iyi, kâr kanıtı yok" if kur["hit"] > ctl.get("hit", 1) else "AYIRMIYOR")
        return {"radar": rad, "control": ctl, "rule": {**kur, "id": KURAL_ID, "verdict": kv}, "pending": pend, "verdict": v, "last_scan": self.data.get("last_scan"),
                "candidates": self.data.get("candidates") or [], "threshold": self.data.get("threshold"),
                "lab": {k: lab.get(k) for k in ("ok", "ts", "n", "n_test", "symbols", "days", "base_train", "test_all", "test_top", "by_regime",
                                                 "top_profile", "breakeven_hit", "verdict", "rule", "error", "level", "variants",
                                                 "window", "coverage", "coverage_fut_window", "events")}
                       | {"features": (lab.get("features") or [])[:13]}}

    def _maybe_lab(self) -> None:
        if self._lab_busy or time.time() - float((self.lab or {}).get("ts") or 0) < LAB_REFRESH_S:
            return
        self._lab_busy = True
        try:
            self.lab = run_lab(path=self.lab_path)
        except Exception:
            pass
        finally:
            self._lab_busy = False

    def tick(self) -> None:
        self._maybe_lab()
        if time.time() - float(self.data.get("last_scan") or 0) >= RADAR_EVERY_S - 60:
            self.scan()
        self.resolve()
        try:
            from services.engine.scale_arms import scale_arms as _sa      # ölçek kolları panel açık olmasa da yenilensin
            _sa.maybe_refresh()
        except Exception:
            pass

    def start(self) -> bool:
        if self._thread is not None or os.environ.get("FEED_HEALTH_NO_THREAD") == "1":
            return False

        def _loop():
            time.sleep(90)                          # açılış yükü otursun
            while True:
                try:
                    self.tick()
                except Exception:
                    pass
                time.sleep(300)
        self._thread = threading.Thread(target=_loop, daemon=True, name="RunwayRadar")
        self._thread.start()
        return True


runway_radar = RunwayRadar()


def context_text(rep: Optional[Dict[str, Any]]) -> str:
    if not rep:
        return "Yol radarı: rapor yok."
    lab, rad, ctl = rep.get("lab") or {}, rep.get("radar") or {}, rep.get("control") or {}
    lines = ["YOL (≥%4) AR-GE — erken teşhis:"]
    if lab.get("ok"):
        tt, ta = lab.get("test_top") or {}, lab.get("test_all") or {}
        lines.append(f"- Laboratuvar ({lab.get('symbols')} varlık x {lab.get('days')} g, {lab.get('rule')}): test tabanı isabet %{(ta.get('hit') or 0) * 100:.1f} "
                     f"net %{ta.get('net_mean')}; puan üst %10 isabet %{(tt.get('hit') or 0) * 100:.1f} net %{tt.get('net_mean')} (n={tt.get('n')}, t={tt.get('t')}); "
                     f"başabaş isabet ~%{(lab.get('breakeven_hit') or 0) * 100:.0f}; hüküm: {lab.get('verdict')}")
        good = [f"{f['label']} (dilim {f['best_bucket'] + 1}: eğitim x{f['best_train_lift']}, test x{f['best_test_lift']})" for f in lab.get("features") or [] if f.get("consistent")]
        lines.append("- Testte de tutan öncül özellikler: " + (", ".join(good[:6]) if good else "yok"))
        for v in lab.get("variants") or []:
            a, t = v.get("test_all") or {}, v.get("test_top") or {}
            lines.append(f"- [{v.get('window', '')}] Etiket +%{v['level'].replace('/', ' / -%')}: taban isabet %{(a.get('hit') or 0) * 100:.1f} net %{a.get('net_mean')} | "
                         f"üst %10 isabet %{(t.get('hit') or 0) * 100:.1f} net %{t.get('net_mean')} (t={t.get('t')}) | başabaş ~%{(v.get('breakeven_hit') or 0) * 100:.0f} | {v.get('verdict')}")
    else:
        lines.append(f"- Laboratuvar: {lab.get('error') or 'henüz koşmadı'}")
    tk = rep.get("rule") or {}
    if tk:
        lines.append(f"- Tasfiye kuralı {tk.get('id')} (kâğıt, sabit eşik): n={tk.get('n', 0)} isabet %{(tk.get('hit') or 0) * 100:.1f} "
                     f"net %{tk.get('net_mean')} t={tk.get('t')} gün={tk.get('days')} | hüküm: {tk.get('verdict')}")
    lines.append(f"- Radar (ileriye dönük kâğıt): n={rad.get('n', 0)} isabet %{(rad.get('hit') or 0) * 100:.1f} net %{rad.get('net_mean')} t={rad.get('t')} gün={rad.get('days')} | "
                 f"kontrol n={ctl.get('n', 0)} isabet %{(ctl.get('hit') or 0) * 100:.1f} net %{ctl.get('net_mean')} | bekleyen {rep.get('pending')} | hüküm: {rep.get('verdict')}")
    return "\n".join(lines)
