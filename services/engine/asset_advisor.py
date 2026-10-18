"""
VARLIK DANIŞMANI — "Hızlı Pozisyon Aç" penceresi için hesaplanmış SL/TP ve 'alınmalı mı' notu (17 Eki 2026)
==========================================================================================================
Admin sembolü yazar; SL/TP'yi KENDİSİ girmez. Danışman yalnız ölçülmüş veriden hesaplar:

  1) Varlığın kendi menzili (davranış atlası formülü, 90 gün 1 sa mum): ADR14 ve 6 sa MAE p80 -> stop tabanı.
  2) Balina iğneleri: günlük (90 gün) ve haftalık (26 hafta) mumların ALT fitilleri (gövdenin altına sarkma %). Stop, günlük alt fitilin
     p80'inin ötesine konur (aksi halde tipik bir iğne stopu süpürür). İğneler stop tavanından derinse uyarı verilir (pozisyonu küçült).
  3) Hedef = max(1.2 x ADR, 1.5 x SL), tavanlı. Önündeki 48 sa pivot tepesi (duvar) hedeften yakınsa uyarı.
  4) Taban oran: bu TP/SL bu varlığın son 90 gününde (6 saatte bir örnek, 24 sa ufuk, aynı barda ikisi = stop) ne verdi? Tüm dönem ve
     şimdiki BTC rejimi (7 g getiri) ayrı. Bu 'rastgele zamanda girseydim' ölçüsüdür, öngörü DEĞİL.
  5) Botun şimdiki görüşü (canlı sıralama satırı: kapı, podyum, kovalama, olasılık alanı), botun bu varlıktaki kendi geçmişi (arena +
     gerçek/kâğıt işlemler), ölçek kolları raporu (arena seçimlerinin yeniden oynatılması) ve bugünün mumu (düşen bıçak).

Hüküm: AL / BEKLE / ALMA + gerekçe listesi + seçilen sermayeyle olası kâr/zarar. Ölçülemeyen parça 'veri yok' der; sayı uydurulmaz.
Bu modül emir vermez; pencere yalnız alanları doldurur, emir yine admin'in onayıyla gider.
"""
from __future__ import annotations

import json
import math
import threading
import time
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from services.engine.behavior_atlas import adr_at, excursions, first_touch

BINANCE = "https://data-api.binance.vision/api/v3"
CACHE_S = 600.0
H_OUT, EVERY = 24, 6
BOUNDS = {"CRYPTO": {"sl": (1.6, 6.0), "tp_max": 12.0, "cost": 0.40},
          "NASDAQ": {"sl": (0.8, 4.5), "tp_max": 6.0, "cost": 0.10}}
WICK_PAD = 1.1                        # stop, günlük alt fitil p80'inin %10 ötesine
EVIDENCE_N, T_SIG = 30, 2.0

Bar = Sequence[float]                 # (t_ms, o, h, l, c)


# ── saf hesaplar ──────────────────────────────────────────────────────────────────────────────────
def _q(vals: Sequence[float], p: float) -> Optional[float]:
    if not vals:
        return None
    s = sorted(vals)
    return s[min(len(s) - 1, max(0, int(round(p * (len(s) - 1)))))]


def t_stat(xs: Sequence[float]) -> Optional[float]:
    n = len(xs)
    if n < 3:
        return None
    m = sum(xs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
    return round(m / (sd / math.sqrt(n)), 2) if sd > 0 else None


def market_of(symbol: str) -> str:
    s = str(symbol).upper()
    return "CRYPTO" if s.endswith(("USDT", "TRY", "USDC", "FDUSD")) else "NASDAQ"


def is_try(symbol: str) -> bool:
    return str(symbol).upper().endswith("TRY")


def tr_mid(symbol: str) -> Optional[float]:
    """Binance TR herkese açık tahtasından orta fiyat (TRY). Okunamazsa None."""
    try:
        s = str(symbol).upper()
        s = s if "_" in s else s[:-3] + "_TRY"
        d = (_http_json(f"https://www.binance.tr/open/v1/market/depth?symbol={s}&limit=5", 6.0) or {}).get("data") or {}
        b, a = float(d["bids"][0][0]), float(d["asks"][0][0])
        return (a + b) / 2.0 if a > 0 and b > 0 else None
    except Exception:
        return None


def usdt_of(symbol: str) -> str:
    s = str(symbol).upper().replace("BINANCE:", "").replace("/", "")
    if s.endswith("_TRY"):
        return s[:-4] + "USDT"
    if s.endswith("TRY"):
        return s[:-3] + "USDT"
    return s


def wick_stats(bars: Sequence[Bar]) -> Optional[Dict[str, Any]]:
    """Alt fitil = gövdenin altına sarkma % (min(o,c)-l)/min(o,c); üst fitil benzer. 'Balina iğnesi' = alt fitil >= serinin p90'ı."""
    lows, ups = [], []
    for b in bars:
        o, h, l, c = float(b[1]), float(b[2]), float(b[3]), float(b[4])
        lo_body, hi_body = min(o, c), max(o, c)
        if lo_body <= 0 or hi_body <= 0:
            continue
        lows.append(((lo_body - l) / lo_body * 100.0, int(b[0])))
        ups.append((h - hi_body) / hi_body * 100.0)
    if len(lows) < 8:
        return None
    lv = [x for x, _ in lows]
    p90 = _q(lv, 0.9)
    whales = [(x, t) for x, t in lows if x >= p90 and x > 0]
    last = max(whales, key=lambda z: z[1]) if whales else None
    return {"n": len(lv), "low_p50": round(_q(lv, 0.5), 3), "low_p80": round(_q(lv, 0.8), 3), "low_p90": round(p90, 3),
            "low_max": round(max(lv), 3), "up_p80": round(_q(ups, 0.8), 3), "whale_n": len(whales),
            "last_whale_pct": round(last[0], 3) if last else None, "last_whale_ts": last[1] // 1000 if last else None,
            "recent_whales": sum(1 for _, t in whales if t >= int(bars[-1][0]) - 7 * 86400_000)}


def range_stats(h1: Sequence[Bar]) -> Optional[Dict[str, Any]]:
    """ADR14 ve son 30 günün 6 sa MAE p80'i (behavior_atlas ile aynı tanım)."""
    if len(h1) < 24 * 8:
        return None
    adr = adr_at(h1, len(h1) - 1)
    mae6 = []
    for i in range(max(0, len(h1) - 24 * 30), len(h1) - 6):
        x = excursions(h1, i, 6)
        if x:
            mae6.append(x[1])
    return {"adr": round(adr, 3) if adr else None, "mae6_p80": round(_q(mae6, 0.2), 3) if mae6 else None}


def propose(rs: Dict[str, Any], dwick: Optional[Dict[str, Any]], market: str) -> Optional[Dict[str, Any]]:
    """Önerilen SL/TP (%) ve nasıl bulunduğunun adımları."""
    adr = (rs or {}).get("adr")
    if not adr:
        return None
    b = BOUNDS.get(market, BOUNDS["CRYPTO"])
    lo, hi = b["sl"]
    steps = []
    sl = max(0.6 * adr, abs(rs.get("mae6_p80") or 0.0))
    steps.append(f"menzil stopu max(0,6×ADR %{0.6 * adr:.2f}, 6 sa MAE p80 %{abs(rs.get('mae6_p80') or 0):.2f}) = %{sl:.2f}")
    wick_deep = False
    if dwick and dwick.get("low_p80"):
        need = dwick["low_p80"] * WICK_PAD
        if need > sl:
            if need <= hi:
                steps.append(f"günlük alt fitil p80 %{dwick['low_p80']:.2f} stoptan derin: stop %{need:.2f}'e (fitilin ötesine) alındı")
                sl = need
            else:
                wick_deep = True
                sl = hi
                steps.append(f"günlük alt fitil p80 %{dwick['low_p80']:.2f} stop tavanından (%{hi:g}) derin: stop tavana alındı, iğne yine süpürebilir")
    sl_c = min(hi, max(lo, sl))
    if abs(sl_c - sl) > 1e-9:
        steps.append(f"stop piyasa sınırına çekildi (%{lo:g}-%{hi:g}) -> %{sl_c:.2f}")
    sl = sl_c
    tp = min(b["tp_max"], max(1.2 * adr, 1.5 * sl))
    steps.append(f"hedef max(1,2×ADR %{1.2 * adr:.2f}, 1,5×SL %{1.5 * sl:.2f}) = %{tp:.2f}" + (f" (tavan %{b['tp_max']:g})" if tp >= b["tp_max"] else ""))
    return {"sl_pct": round(sl, 2), "tp_pct": round(tp, 2), "rr": round(tp / sl, 2), "wick_deep": wick_deep, "steps": steps,
            "breakeven_p": round((sl + b["cost"]) / (tp + sl), 3), "cost": b["cost"]}


def base_rate(h1: Sequence[Bar], tp: float, sl: float, cost: float, regimes: Optional[Dict[int, str]] = None,
              regime_now: Optional[str] = None, h: int = H_OUT, every: int = EVERY) -> Dict[str, Any]:
    """Bu TP/SL bu varlığın geçmişinde (6 saatte bir örnek) ne verdi? Tüm dönem + şimdiki rejim."""
    def acc(sel):
        n = len(sel)
        if not n:
            return {"n": 0}
        nets = [x[1] for x in sel]
        return {"n": n, "tp_pct": round(100.0 * sum(1 for o, _ in sel if o == "TP") / n, 1),
                "sl_pct": round(100.0 * sum(1 for o, _ in sel if o == "SL") / n, 1),
                "to_pct": round(100.0 * sum(1 for o, _ in sel if o == "TO") / n, 1),
                "net_mean": round(sum(nets) / n, 3), "t": t_stat(nets)}
    allr, rg = [], []
    for i in range(24 * 14, len(h1) - h - 1, every):
        o = first_touch(h1, i, tp, sl, h)
        if o is None:
            continue
        e = h1[i][4]
        g = tp if o == "TP" else (-sl if o == "SL" else (h1[i + h][4] / e - 1) * 100.0)
        allr.append((o, g - cost))
        if regimes and regime_now and regimes.get(int(h1[i][0])) == regime_now:
            rg.append((o, g - cost))
    return {"all": acc(allr), "regime": acc(rg) if regimes and regime_now else {"n": 0}, "regime_now": regime_now, "h": h}


def today_state(d1: Sequence[Bar], price: Optional[float], dwick: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Bugünün mumu: açılıştan değişim, gün içi aralıkta konum, 'düşen bıçak' (bugünkü düşüş günlük fitil p90'ından derin ve fiyat dibe yakın)."""
    if not d1:
        return None
    t, o, hh, l, c = d1[-1][:5]
    px = float(price or c)
    hh, l = max(hh, px), min(l, px)
    chg = (px / o - 1) * 100.0 if o else None
    pos = (px - l) / (hh - l) if hh > l else 0.5
    knife = bool(chg is not None and dwick and chg < -max(dwick.get("low_p90") or 0, 1.0) and pos < 0.25)
    return {"chg_pct": None if chg is None else round(chg, 2), "range_pos": round(pos, 2), "falling_knife": knife,
            "low_from_open_pct": round((l / o - 1) * 100.0, 2) if o else None}


def own_history(symbol: str, arena_closed: Sequence[Dict[str, Any]], trades: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    u = usdt_of(symbol)
    base = u[:-4] if u.endswith("USDT") else u
    ar = [p for p in arena_closed if usdt_of(p.get("symbol", "")) == u and p.get("learn", True) and p.get("net_pct") is not None]
    nets = [float(p["net_pct"]) for p in ar]
    tr = []
    for t in trades:
        s = str(t.get("symbol") or t.get("pos_id") or "").upper()
        if base and (usdt_of(s) == u or f"_{base}_" in s or s.startswith(base + "_") or s == base):
            try:
                e, x = float(t.get("entry_price") or 0), float(t.get("exit_price") or 0)
            except (TypeError, ValueError):
                continue
            if e > 0 and x > 0:
                sgn = -1.0 if str(t.get("side", "BUY")).upper() == "SELL" else 1.0
                tr.append({"gross_pct": round(sgn * (x / e - 1) * 100.0, 2), "reason": t.get("reason"), "closed_at": t.get("closed_at"),
                           "real": "binance_tr" in str(t.get("pos_id", "")).lower() or "TRY" in s})
    return {"arena": {"n": len(nets), "net_mean": round(sum(nets) / len(nets), 3) if nets else None,
                      "win_pct": round(100.0 * sum(1 for x in nets if x > 0) / len(nets), 1) if nets else None,
                      "last": [{"outcome": p.get("outcome"), "net": p.get("net_pct")} for p in ar[-5:]]},
            "trades": {"n": len(tr), "gross_mean": round(sum(x["gross_pct"] for x in tr) / len(tr), 2) if tr else None,
                       "last": tr[:5]}}


def decide(market: str, lv: Optional[Dict[str, Any]], br: Optional[Dict[str, Any]], today: Optional[Dict[str, Any]],
           row: Optional[Dict[str, Any]], hist: Optional[Dict[str, Any]], wall_pct: Optional[float],
           arms: Optional[Dict[str, Any]], weekly: Optional[Dict[str, Any]], regime_now: Optional[str],
           stance: Optional[str] = None) -> Dict[str, Any]:
    """AL / BEKLE / ALMA + gerekçeler. 'con' sert (ALMA) ya da yumuşak (BEKLE); 'pro' destek; 'info' bağlam."""
    R: List[Dict[str, str]] = []
    hard = 0
    soft = 0.0          # ağırlıklı yumuşak itiraz: yalnız piyasa geneli ortak bağlam (rejim) 0.5; varlığa özgü engeller 1.0
    pro = 0
    if not lv:
        return {"verdict": "VERİ YOK", "reasons": [{"k": "info", "t": "Varlığın mum geçmişi alınamadı; SL/TP hesaplanamadı. Elle girerseniz botun ölçüsü yok."}]}
    sel, basis_label = None, None
    if br:
        rg, al = br.get("regime") or {}, br.get("all") or {}
        sel = rg if rg.get("n", 0) >= 10 else al
        tag = f"şimdiki rejimde ({br.get('regime_now')})" if sel is rg else "son 90 günde"
        basis_label = f"rejim {br.get('regime_now')}" if sel is rg else "90 g"
        if sel.get("n"):
            msg = (f"Bu TP/SL {tag} {sel['n']} örnekte: hedef önce %{sel['tp_pct']}, stop önce %{sel['sl_pct']}, zaman aşımı %{sel['to_pct']}; "
                   f"maliyet sonrası ortalama %{sel['net_mean']:+.2f} (t={sel['t']}).")
            if sel["n"] >= EVIDENCE_N and sel.get("t") is not None and sel["t"] <= -T_SIG:
                hard += 1
                R.append({"k": "con", "t": msg + " Kanıtlı NEGATİF: bu varlık bu ölçekte maliyeti karşılamıyor."})
            elif sel["net_mean"] < 0:
                soft += 1
                R.append({"k": "con", "t": msg + " Ortalama negatif (kanıt sınırında)."})
            elif sel["n"] >= EVIDENCE_N and (sel.get("t") or 0) >= T_SIG:
                pro += 2
                R.append({"k": "pro", "t": msg + " Kanıtlı POZİTİF taban oran."})
            else:
                pro += 1
                R.append({"k": "pro", "t": msg + " Pozitif ama kanıt eşiğinde değil (n>=30, t>=2)."})
    if lv.get("wick_deep"):
        soft += 1
        R.append({"k": "con", "t": "Günlük balina iğneleri stop tavanından derin: tipik bir iğne stopu süpürebilir. Alınacaksa sermaye küçültülmeli."})
    if weekly and weekly.get("low_p80") and weekly["low_p80"] > lv["sl_pct"] * 1.5:
        R.append({"k": "info", "t": f"Haftalık alt fitil p80 %{weekly['low_p80']:.1f}: hafta içinde stopun ~{weekly['low_p80'] / lv['sl_pct']:.1f} katı sarkma olağan; "
                                     "bu işlem kısa vadeli (≤24 sa) kurgulandı."})
    if today and today.get("falling_knife"):
        hard += 1
        R.append({"k": "con", "t": f"DÜŞEN BIÇAK: bugün açılıştan %{today['chg_pct']:.1f}, fiyat günün dibine yakın (aralıkta %{today['range_pos'] * 100:.0f}). "
                                    "İğne tabana oturmadan dip aranmaz."})
    elif today and today.get("chg_pct") is not None:
        R.append({"k": "info", "t": f"Bugün açılıştan %{today['chg_pct']:+.1f}; fiyat gün içi aralığın %{today['range_pos'] * 100:.0f} konumunda."})
    if wall_pct is not None:
        if wall_pct < lv["tp_pct"] * 0.6:
            soft += 1
            R.append({"k": "con", "t": f"Önünde %{wall_pct:.2f} uzaklıkta 48 sa pivot tepesi (direnç) var; hedef %{lv['tp_pct']:.2f}. Yol kısa."})
        else:
            R.append({"k": "pro", "t": f"En yakın 48 sa direnci %{wall_pct:.2f} uzakta; hedefe yol açık."})
    if market == "CRYPTO":
        _st = stance
        if _st == "NAKİT":
            soft += 0.5        # Darwin strateji turnuvası 'nakitte kal' diyor: ortak bağlam (rejim gibi 0.5); ileri turnuvada NAKİT kovaları tüm varyantlarda en kötü
            R.append({"k": "con", "t": "Darwin strateji turnuvası şu an NAKİT diyor (hiçbir giriş ailesi son 24 saatte maliyeti karşılamıyor). "
                                       "İleri sıralama turnuvasında NAKİT kovalarındaki seçimler tüm varyantlarda en kötü sonucu verdi (kanıt birikiyor)."})
        elif _st in ("MOM", "DIP"):
            R.append({"k": "info", "t": f"Darwin strateji turnuvası duruşu: {_st} ({'momentum' if _st == 'MOM' else 'dip'} ailesi son 24 saatte pozitif kenarlı)."})
    if regime_now == "AŞAĞI" and market == "CRYPTO":
        soft += 0.5        # tüm kripto varlıklara ortak bağlam: tek başına her varlığı 'AL değil' yapmamalı
        R.append({"k": "con", "t": "BTC 7 günlük getirisi negatif (AŞAĞI rejim): arena yeniden oynatmasında aynı giriş kuralları bu rejimde zarar etti."})
    if row:
        gate = str(row.get("decision_gate") or "")
        if row.get("is_late_fomo") or row.get("chase_block"):
            soft += 1
            R.append({"k": "con", "t": "Bot bu varlığı şu an 'geç kalınmış/kovalama' olarak işaretliyor (son saatin en güçlü %20'si): yerel tepeden alma riski."})
        pf = row.get("pfield") or {}
        if pf.get("veto"):
            hard += 1
            R.append({"k": "con", "t": f"Olasılık alanı ÇÖKTÜ: bu varlık {pf.get('regime')} rejiminde hedefe stoptan önce gitmiyor (n={pf.get('n')})."})
        if row.get("is_flash"):
            R.append({"k": "info", "t": "⚡ Flash adayı (hacim ≥1.8x, kurumsal onay, RSI ≤72, iğne ≤%2.5, 1s yeşil): ani yükseliş koşulu sağlandı. Kâr kanıtı değil; "
                                        "ana podyumda olmayabilir (yükselmiş sayılır). Gölge arenada flash etiketiyle ayrı ölçülüyor; hükme etkisi yok."})
        if row.get("podium_eligible") and not row.get("is_late_fomo"):
            pro += 1
            R.append({"k": "pro", "t": f"Botun canlı sıralamasında podyuma uygun (kapı {gate or '-'}, sıra {row.get('rank_index')})."})
        elif gate:
            R.append({"k": "info", "t": f"Botun canlı kapısı: {gate}; podyuma uygun değil."})
    else:
        R.append({"k": "info", "t": "Bot bu varlığı canlı sıralamasında izlemiyor (ya da sıralama bayat): botun anlık görüşü yok."})
    if hist:
        a = hist.get("arena") or {}
        if a.get("n"):
            k = "con" if (a.get("net_mean") or 0) < 0 else "pro"
            if k == "con" and a["n"] >= 3:
                soft += 1
            R.append({"k": k, "t": f"Botun arenadaki bu varlık geçmişi: {a['n']} seçim, ortalama net %{a['net_mean']:+.2f}, isabet %{a['win_pct']}."})
        tr = hist.get("trades") or {}
        if tr.get("n"):
            R.append({"k": "info", "t": f"Bu varlıkta {tr['n']} kapanmış pozisyon (brüt ort. %{tr['gross_mean']:+.2f})."})
    if arms:
        R.append({"k": "info", "t": arms_note(arms)})
    # Kademeli hüküm (18 Eki 2026: eski kural 'hiç yumuşak itiraz yok' idi; AŞAĞI rejimde her kripto varlığa otomatik itiraz eklendiği için AL
    # ulaşılamazdı ve pencere hep BEKLE diyordu). Sert olumsuz kanıt -> ALMA. İtiraz azsa + destek varsa AL. Orta itiraz ama taban oran maliyet
    # sonrası POZİTİFSE -> TEMKİNLİ AL (yarım sermaye). Aksi BEKLE. Hüküm danışmadır; emir vermez, kimseyi bloklamaz.
    sel_net = (sel or {}).get("net_mean")
    size_factor = 1.0
    if hard:
        v = "ALMA"
    elif soft < 1.0 and pro >= 2:
        v = "AL"
    elif soft <= 2.0 and pro >= 1 and sel_net is not None and sel_net > 0 and ((sel or {}).get("t") or 0) >= 1.0:
        v, size_factor = "TEMKİNLİ AL", 0.5
    else:
        v = "BEKLE"
    return {"verdict": v, "hard": hard, "soft": soft, "pro": pro, "size_factor": size_factor, "reasons": R, "basis": sel, "basis_label": basis_label}


def arms_note(rep: Dict[str, Any]) -> str:
    a0 = next((a for a in rep.get("arms") or [] if a["id"] == "A0"), None)
    ok = [a for a in rep.get("arms") or [] if str(a.get("candidate", "")).startswith("KABUL")]
    s = (a0 or {}).get("all") or {}
    head = (f"Arena yeniden oynatması ({rep.get('n_picks')} seçim): mevcut kural net %{s['net_mean']:+.2f} (t={s['t']})." if s.get("n")
            else "Arena yeniden oynatması: rapor henüz yok.")
    return head + (" Kabul edilmiş ölçek kolu: " + ", ".join(a["id"] for a in ok) if ok else " Kabul edilmiş ölçek/giriş kolu yok (dış örnek bekleniyor).")


def comment_of(market: str, dec: Dict[str, Any], lv: Optional[Dict[str, Any]], today: Optional[Dict[str, Any]], row: Optional[Dict[str, Any]],
               hist: Optional[Dict[str, Any]], wall_pct: Optional[float], arms: Optional[Dict[str, Any]], regime_now: Optional[str],
               mny: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Alım penceresi yorumu (18 Eki 2026): hükmün NEDENİNİ ölçülmüş sayılardan dinamik yazar ve 'neyi değiştirir' maddelerini çıkarır.
    Her cümle bir veri alanına dayanır; alan yoksa cümle yazılmaz. Danışmadır, emir vermez."""
    v = dec.get("verdict")
    if not lv or v not in ("AL", "TEMKİNLİ AL", "BEKLE", "ALMA"):
        return None
    sel = dec.get("basis") or {}
    soft, pro = dec.get("soft", 0), dec.get("pro", 0)
    head = {"AL": "Ölçülmüş veri bu girişi destekliyor", "TEMKİNLİ AL": "Taban oran pozitif ama itirazlar var; küçük sermaye mantıklı",
            "BEKLE": "Şu an giriş için yeterli kanıt yok", "ALMA": "Sert olumsuz kanıt var"}[v]
    parts = [f"{head} (itiraz ağırlığı {soft:g}, destek {pro})."]
    unlock: List[str] = []
    if sel.get("n"):
        t = sel.get("t")
        proof = ("kanıt eşiği geçildi" if sel["n"] >= EVIDENCE_N and (t or 0) >= T_SIG else "kanıt eşiğinin (n>=30, t>=2) altında")
        parts.append(f"Zemin: bu TP/SL {dec.get('basis_label') or '90 g'} {sel['n']} örnekte maliyet sonrası ortalama %{sel['net_mean']:+.2f} (t={t}); {proof}.")
        if sel["net_mean"] <= 0 or (t or 0) < 1.0:
            unlock.append("taban oran maliyet sonrası pozitif ve t >= 1 olmalı (şu an " + f"%{sel['net_mean']:+.2f}, t={t})")
    a0 = next((x for x in (arms or {}).get("arms") or [] if x.get("id") == "A0"), None)
    s0 = (a0 or {}).get("all") or {}
    if s0.get("n"):
        parts.append(f"Botun arena yeniden oynatmasında mevcut giriş kuralı net %{s0['net_mean']:+.2f} (t={s0['t']}, {s0['n']} seçim): "
                     + ("kural kendi başına kâr üretmiyor." if s0["net_mean"] <= 0 else "kural kâr üretiyor."))
    if regime_now == "AŞAĞI" and market == "CRYPTO":
        parts.append("BTC 7 günlük yönü aşağı; bu rejimde aynı giriş kuralları zarar etti (tüm kripto varlıklar için ortak bağlam).")
        unlock.append("BTC 7 günlük getirisi pozitife dönmeli")
    if wall_pct is not None:
        ratio = wall_pct / lv["tp_pct"] if lv.get("tp_pct") else None
        if ratio is not None and ratio < 0.6:
            parts.append(f"Yol: hedef %{lv['tp_pct']:.2f} ama %{wall_pct:.2f} ötede 48 sa pivot tepesi var; hedefin yalnız %{ratio * 100:.0f}'ına kadar yol açık.")
            unlock.append(f"fiyat %{wall_pct:.2f} ötedeki tepeyi hacimle kırmalı (yol açılır) ya da hedef küçültülmeli")
        elif ratio is not None:
            parts.append(f"Yol: en yakın direnç %{wall_pct:.2f} ötede, hedefe yol açık.")
    if row and (row.get("is_late_fomo") or row.get("chase_block")):
        parts.append("Bot varlığı 'yükselmiş / kovalama' olarak işaretledi: tepeden alma riski.")
        unlock.append("geri çekilme beklenmeli (yerel tepeden alınmaz)")
    if (today or {}).get("falling_knife"):
        unlock.append("düşen bıçak: fiyat günün dibinden dönüp tutunmalı")
    a = ((hist or {}).get("arena")) or {}
    if a.get("n"):
        neg = (a.get("net_mean") or 0) < 0
        parts.append(f"Bu varlığın arenadaki geçmişi: {a['n']} seçim, ort. net %{a['net_mean']:+.2f}, isabet %{a.get('win_pct')}" + (" (olumsuz)." if neg else "."))
        if neg and a["n"] >= 3:
            unlock.append("arena geçmişi toparlanmalı (şu an negatif)")
    if lv.get("wick_deep"):
        unlock.append("günlük balina iğneleri stop tavanından derin: sermaye küçük tutulmalı")
    if mny:
        tail = f"Girersen olası kâr ${mny['win']:+.2f}, olası zarar ${mny['loss']:+.2f}"
        if mny.get("expected") is not None:
            tail += f"; taban orana göre beklenen ${mny['expected']:+.2f}"
        if mny.get("suggested"):
            tail += f"; önerilen sermaye ${mny['suggested']:.0f}"
        parts.append(tail + ". Yalnız kaybetmeyi göze aldığın tutarla gir." if v in ("BEKLE", "ALMA", "TEMKİNLİ AL") else tail + ".")
    return {"summary": " ".join(parts), "unlock": unlock[:5] if v != "AL" else []}


def money(capital: Optional[float], lv: Optional[Dict[str, Any]], basis: Optional[Dict[str, Any]], size_factor: float = 1.0) -> Optional[Dict[str, Any]]:
    if not capital or not lv or capital <= 0:
        return None
    c = lv["cost"]
    out = {"capital": capital, "win": round(capital * (lv["tp_pct"] - c) / 100.0, 2), "loss": round(-capital * (lv["sl_pct"] + c) / 100.0, 2)}
    if basis and basis.get("n"):
        out["expected"] = round(capital * basis["net_mean"] / 100.0, 2)
    if size_factor < 1.0:
        out["suggested"] = round(capital * size_factor, 2)      # TEMKİNLİ AL: önerilen sermaye (yarım)
    return out


# ── IO (canlı) ────────────────────────────────────────────────────────────────────────────────────
def _http_json(url: str, timeout: float = 15.0) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read())


def _bn_klines(sym: str, interval: str, start_ms: Optional[int] = None, limit: int = 1000) -> List[List[float]]:
    url = f"{BINANCE}/klines?symbol={sym}&interval={interval}&limit={limit}" + (f"&startTime={start_ms}" if start_ms else "")
    return [[int(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[4])] for x in _http_json(url)]


def _bn_hours(sym: str, days: int) -> List[List[float]]:
    end = int(time.time() * 1000)
    s, out = end - days * 86400_000, []
    while s < end:
        part = _bn_klines(sym, "1h", s)
        if not part:
            break
        out += part
        s = int(part[-1][0]) + 3600_000
        if len(part) < 1000:
            break
    return out[:-1] if out else out                 # son (kapanmamış) bar dışarıda


class AssetAdvisor:
    def __init__(self, klines: Optional[Callable[..., List[List[float]]]] = None, hours: Optional[Callable[[str, int], List[List[float]]]] = None):
        self._kl = klines or _bn_klines
        self._hours = hours or _bn_hours
        self._lock = threading.Lock()
        self._cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._btc: Tuple[float, Dict[int, str], Optional[str]] = (0.0, {}, None)

    def _regimes(self) -> Tuple[Dict[int, str], Optional[str]]:
        ts, rg, now_rg = self._btc
        if time.time() - ts < 3600 and rg:
            return rg, now_rg
        from services.engine.behavior_atlas import regime_series
        btc = self._hours("BTCUSDT", 98)
        rg = regime_series(btc)
        now_rg = rg.get(int(btc[-1][0])) if btc else None
        self._btc = (time.time(), rg, now_rg)
        return rg, now_rg

    def _stock_bars(self, sym: str) -> Tuple[List[List[float]], List[List[float]], List[List[float]]]:
        from core.config import settings
        from services.data_ingestion.nasdaq_fresh import AlpacaBars
        ab = AlpacaBars(settings.alpaca_api_key, settings.alpaca_secret_key)
        now = time.time()
        conv = lambda rows: [[int(b["t"]) * 1000, float(b["o"]), float(b["h"]), float(b["l"]), float(b["c"])] for b in rows]
        h1 = conv(ab.bars([sym], "1Hour", now - 120 * 86400).get(sym, []))
        d1 = conv(ab.bars([sym], "1Day", now - 130 * 86400).get(sym, []))
        w1 = conv(ab.bars([sym], "1Week", now - 400 * 86400).get(sym, []))
        return h1, d1, w1

    def advise(self, symbol: str, capital: Optional[float] = None, live_price: Optional[float] = None,
               context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        sym_in = str(symbol or "").upper().strip()
        if not sym_in:
            return {"ok": False, "error": "sembol boş"}
        market = market_of(sym_in)
        key = f"{market}:{sym_in}"
        now = time.time()
        with self._lock:
            hit = self._cache.get(key)
        if hit and now - hit[0] < CACHE_S:
            core = hit[1]
        else:
            core = self._core(sym_in, market)
            with self._lock:
                self._cache[key] = (now, core)
                if len(self._cache) > 200:
                    self._cache.pop(min(self._cache, key=lambda k: self._cache[k][0]))
        if not core.get("ok"):
            return core
        ctx = context or {}
        ccy = ctx.get("price_ccy") or ("TRY" if is_try(sym_in) else ("USDT" if market == "CRYPTO" else "USD"))
        # TRY çiftinde mumlar USDT paritesinden: son kapanış TRY fiyatı YERİNE kullanılmaz (yüzdeler aynı, fiyat değil)
        price = live_price or (None if ccy == "TRY" else core.get("last_close"))
        today = today_state(core["d1_tail"], None if ccy == "TRY" else price, core.get("daily_wick"))
        lv = core.get("levels")
        wall = ctx.get("wall_pct")
        try:
            from services.engine.strategy_tournament import current_cached as _stc
            _stance = (_stc() or {}).get("stance")
        except Exception:
            _stance = None
        dec = decide(market, lv, core.get("base_rate"), today, ctx.get("row"), ctx.get("history"), wall, ctx.get("arms"),
                     core.get("weekly_wick"), core.get("regime_now"), stance=_stance)
        out = {k: v for k, v in core.items() if k not in ("d1_tail",)}
        out.update({"price": price, "price_ccy": ccy,
                    "price_src": "canlı" if live_price else ("TRY fiyatı alınamadı (yalnız yüzdeler)" if price is None else "son 1 sa kapanışı"),
                    "today": today, "wall_pct": wall,
                    "decision": dec, "money": money(capital, lv, dec.get("basis"), dec.get("size_factor", 1.0)),
                    "comment": None,
                    "prices": ({"sl": round(price * (1 - lv["sl_pct"] / 100.0), 8), "tp": round(price * (1 + lv["tp_pct"] / 100.0), 8)}
                               if price and lv else None),
                    "own_history": ctx.get("history"), "row": ctx.get("row"), "age_s": round(now - core["computed_ts"])})
        try:
            out["comment"] = comment_of(market, dec, lv, today, ctx.get("row"), ctx.get("history"), wall, ctx.get("arms"), core.get("regime_now"), out.get("money"))
        except Exception:
            out["comment"] = None
        return out

    def _core(self, sym: str, market: str) -> Dict[str, Any]:
        try:
            if market == "CRYPTO":
                u = usdt_of(sym)
                h1 = self._hours(u, 90)
                d1 = self._kl(u, "1d", None, 90)
                w1 = self._kl(u, "1w", None, 26)
                regimes, rg_now = self._regimes()
                src = f"Binance {u} (1 sa/1 g/1 hf)" + (" — TRY çifti için aynı varlığın USDT paritesi (yüzdeler aynı)" if u != sym else "")
            else:
                h1, d1, w1 = self._stock_bars(sym)
                regimes, rg_now = None, None
                src = f"Alpaca IEX {sym} (1 sa/1 g/1 hf)"
        except Exception as e:
            return {"ok": False, "symbol": sym, "market": market, "error": f"mum verisi alınamadı: {e}"}
        if len(h1) < 24 * 8 or len(d1) < 10:
            return {"ok": False, "symbol": sym, "market": market, "error": f"yetersiz geçmiş ({len(h1)} saatlik, {len(d1)} günlük mum)"}
        rs = range_stats(h1)
        dw = wick_stats(d1[:-1])               # bugünün (kapanmamış) günü hariç
        ww = wick_stats(w1[:-1])
        lv = propose(rs, dw, market)
        br = base_rate(h1, lv["tp_pct"], lv["sl_pct"], lv["cost"], regimes, rg_now) if lv else None
        return {"ok": True, "symbol": sym, "market": market, "source": src, "computed_ts": time.time(), "bars_h1": len(h1),
                "range": rs, "daily_wick": dw, "weekly_wick": ww, "levels": lv, "base_rate": br, "regime_now": rg_now,
                "last_close": h1[-1][4] if h1 else None, "d1_tail": d1[-1:]}


asset_advisor = AssetAdvisor()


def live_context(symbol: str) -> Dict[str, Any]:
    """Canlı süreçten: sıralama satırı, botun bu varlık geçmişi, duvar, ölçek kolları raporu, canlı fiyat. Her parça bağımsız."""
    out: Dict[str, Any] = {}
    sym = str(symbol).upper()
    u = usdt_of(sym)
    try:
        from services.engine import rank_bridge as _rb
        out["row"] = _rb.get_row(sym, 300.0) or _rb.get_row(u, 300.0)
    except Exception:
        out["row"] = None
    closed, trades = [], []
    try:
        from services.engine.darwin_arena_rotation import darwin_arena_rotation as _arena
        closed = list(_arena.closed_picks)
    except Exception:
        pass
    # Fiyat, sembolün KENDİ biriminde: TRY çiftinde USDT fiyatı kullanılmaz (17 Eki: DYDX_TRY'ye 0.1197 USDT '₺' diye yazıldı).
    # Bot içindeki *_TRY fiyatları USDT ölçeğinde olabilir; TRY fiyatı yalnız Binance TR tahtasından (otoriter) alınır.
    price, usd_px, ccy = None, None, ("TRY" if is_try(sym) else ("USDT" if market_of(sym) == "CRYPTO" else "USD"))
    try:
        from services.market_feed.live_stream import live_trade_manager as _ltm
        trades = list(getattr(_ltm, "trade_history", []) or [])
        for k in ((u,) if ccy == "TRY" else (sym, u)):
            p = float((_ltm.market_prices.get(k) or {}).get("price") or 0)
            if p > 0:
                usd_px = p
                break
    except Exception:
        pass
    price = tr_mid(sym) if ccy == "TRY" else usd_px
    out["history"] = own_history(sym, closed, trades)
    out["price"] = price
    out["price_ccy"] = ccy
    if market_of(sym) == "CRYPTO":
        try:
            from services.engine.wall_cache import wall_cache as _wc
            _wc.request(u)
            if usd_px:
                out["wall_pct"] = _wc.get(u, usd_px)          # pivotlar USDT paritesinden: USDT fiyatıyla
        except Exception:
            pass
    try:
        from services.engine.scale_arms import scale_arms as _sa
        out["arms"] = _sa.report()
    except Exception:
        out["arms"] = None
    return out


def note_text(a: Dict[str, Any]) -> str:
    """Co-Pilot / Telegram için tek paragraf."""
    if not a.get("ok"):
        return f"{a.get('symbol')}: {a.get('error')}"
    lv, d = a.get("levels") or {}, a.get("decision") or {}
    return (f"{a['symbol']}: {d.get('verdict')} — önerilen SL %{lv.get('sl_pct')} / TP %{lv.get('tp_pct')} (R {lv.get('rr')}). "
            + " ".join(r["t"] for r in (d.get("reasons") or [])[:4]))
