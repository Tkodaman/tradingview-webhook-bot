"""
SIÇRAMA TRENİ ARAŞTIRMASI (METIS vakası) — hacimle sıçrayan varlığa İLK ANDA binmek kâr eder mi, yoksa 'geç kalındı' kilidi haklı mı?
=================================================================================================================================
Kullanım: python -X utf8 tools/surge_train_study.py [gun=21] [cift=60] [cikti_dizini]
Repo dosyalarına dokunmaz; mum önbelleği ve etiketleme tools/late_gate_study.py ile aynıdır (TP +%4 net / SL -%2 / 6 sa, maliyet %0.2,
giriş = sinyalden sonraki mumun açılışı, aynı mumda TP+SL = SL).

Olay (sembol başına 6 saatte en çok bir kez, İLK tetik mumu = en erken teşhis):
  SIÇRAMA      : 1 sa hacim >= 2.5x (24 sa ortalamasına göre) VE 1 sa getiri >= %1          (canlı surge_radar eşiği)
  ERKEN-15DK   : 15 dk hacim >= 3x VE 15 dk getiri >= %0.7                                    (daha erken, daha gürültülü)
Önkoşul (METIS imzası): sıçramadan önceki 14 saatte kapanış aralığı <= %4 VE ortalama göreli hacim <= 1.0x  -> 'SIKIŞMA'
Karşılaştırma: aynı olaya 2 saat sonra girmek (Kaçırılan Yükselenler şeridine düştüğü an) ve evren taban oranı.
Okuma: Wilson alt sınır başabaşın (≈%35.5) üstünde değilse kârlılık KANITLANMAMIŞTIR; n<30 gürültü; eğitim/test ayrı bakılır.
"""
import os
import sys
import time

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import late_gate_study as L  # noqa: E402  (DAYS/NPAIR/OUT argümanları aynı sırayla okunur)

PRE_BARS, PRE_RANGE, PRE_VOL = 168, 4.0, 1.0       # 14 sa sıkışma penceresi
LATE_BARS = 24                                     # 2 sa sonra
EPISODE_GAP = 72                                   # aynı sembolde 6 sa içinde tek olay


def enrich(P):
    g = P.groupby("sym", group_keys=False)
    P["ret15"] = g["c"].transform(lambda s: s.pct_change(3) * 100)
    # sıçrama saatinden ÖNCEKİ 14 saat (12 bar geriden başlayan pencere; geleceğe bakmaz)
    mx = g["c"].transform(lambda s: s.shift(12).rolling(PRE_BARS).max())
    mn = g["c"].transform(lambda s: s.shift(12).rolling(PRE_BARS).min())
    P["pre_range"] = (mx / mn - 1) * 100
    P["pre_vol"] = g["vol1h"].transform(lambda s: s.shift(12).rolling(PRE_BARS).mean())
    # 2 sa sonra girilseydi: aynı sembolde 24 bar ilerideki etiket
    P["net_late"] = g["net"].shift(-LATE_BARS)
    P["res_late"] = g["res"].shift(-LATE_BARS)
    # ham ileri getiri (maliyet düşülmüş): 1/2/4 sa
    for h, nb in (("1s", 12), ("2s", 24), ("4s", 48)):
        P[f"fwd{h}"] = g["c"].transform(lambda s, nb=nb: s.shift(-nb) / s - 1) * 100 - L.COST * 100
    return P


def row(P, mask, late=False, gap=EPISODE_GAP):
    ix = L.dedupe_idx(P, mask.fillna(False).values, gap=gap)
    if len(ix) == 0:
        return dict(n=0)
    d = P.iloc[ix]
    res, net = (d.res_late, d.net_late) if late else (d.res, d.net)
    ok = res.notna()
    res, net, d = res[ok], net[ok], d[ok]
    n = len(d)
    if n == 0:
        return dict(n=0)
    w = int((res == 1).sum())
    return dict(n=n, hit=round(w / n * 100, 1), wil=round(L.wil(w, n) * 100, 1), net=round(net.mean() * 100, 3),
                stop=round((res == -1).mean() * 100, 1), fwd1s=round(d.fwd1s.mean(), 2), fwd2s=round(d.fwd2s.mean(), 2),
                fwd4s=round(d.fwd4s.mean(), 2), late_flag=round((d.rsi1h > 56).mean() * 100, 0))


def fmt(name, r):
    if not r.get("n"):
        return f"  {name:<44} n=0"
    return (f"  {name:<44} n={r['n']:>4}  isabet %{r['hit']:>5}  Wilson-alt %{r['wil']:>5}  ort.net %{r['net']:>7}  stop %{r['stop']:>5}"
            f"  | ileri 1s/2s/4s %{r['fwd1s']}/{r['fwd2s']}/{r['fwd4s']}  | RSI>56 %{r['late_flag']:.0f}")


def main():
    t0 = time.time()
    P, days, npair = L.build()
    # Seans saatli tokenize hisseler (ör. QQQBUSDT) ve eski verisi dönen semboller dönemi ~130 güne yayıp eğitim/test ayrımını
    # bozuyordu -> yalnız son (DAYS + 1) gün; o pencerede verisi DAYS/2'den kısa sembol çıkarılır.
    P = P[P.t >= P.t.max() - (L.DAYS + 1) * 86400000]
    span = P.groupby("sym").t.agg(lambda s: (s.max() - s.min()) / 86400000)
    keep = span[span >= L.DAYS / 2].index
    dropped = sorted(set(span.index) - set(keep))
    P = P[P.sym.isin(keep)].reset_index(drop=True)
    tmin, tmax = P.t.min(), P.t.max()
    split = tmin + 0.6 * (tmax - tmin)
    P["set"] = np.where(P.t < split - L.H * 300000, "train", np.where(P.t >= split, "test", "gap"))
    P = P[P.set != "gap"].reset_index(drop=True)
    days, npair = (tmax - tmin) / 86400000, P.sym.nunique()
    print("çıkarılan (uzun aralık):", dropped)
    P = enrich(P)
    surge = (P.vol1h >= 2.5) & (P.ret1h >= 1.0)
    early = (P.vol5 >= 3.0) & (P.ret15 >= 0.7)
    coil = (P.pre_range <= PRE_RANGE) & (P.pre_vol <= PRE_VOL)
    lines = [f"SIÇRAMA TRENİ — {npair} çift, {days:.1f} gün, başabaş %{L.BREAKEVEN * 100:.1f} (TP %4 / SL %2 / 6s, maliyet %0.2)", ""]
    for part in ("train", "test", "all"):
        sel = (P.set == part) if part != "all" else pd.Series(True, index=P.index)
        lines.append(f"[{part.upper()}]")
        lines.append(fmt("TABAN (tüm mumlar, saatte 1 seyrek)", row(P, sel, gap=12)))
        lines.append(fmt("SIÇRAMA ilk an", row(P, sel & surge)))
        lines.append(fmt("SIÇRAMA 2 sa sonra (Kaçırılan şeridi)", row(P, sel & surge, late=True)))
        lines.append(fmt("SIKIŞMA+SIÇRAMA ilk an (METIS imzası)", row(P, sel & surge & coil)))
        lines.append(fmt("SIKIŞMA+SIÇRAMA 2 sa sonra", row(P, sel & surge & coil, late=True)))
        lines.append(fmt("SIKIŞMASIZ SIÇRAMA ilk an", row(P, sel & surge & ~coil)))
        lines.append(fmt("ERKEN-15DK ilk an", row(P, sel & early)))
        lines.append(fmt("SIKIŞMA+ERKEN-15DK ilk an", row(P, sel & early & coil)))
        lines.append("")
    lines.append("[REJİM — tüm dönem, SIÇRAMA ilk an / SIKIŞMA+SIÇRAMA ilk an]")
    for rg in ("BOGA", "YATAY", "AYI"):
        m = P.regime == rg
        lines.append(fmt(f"{rg} sıçrama", row(P, m & surge)))
        lines.append(fmt(f"{rg} sıkışma+sıçrama", row(P, m & surge & coil)))
    lines.append("")
    lines.append(f"süre {time.time() - t0:.0f} sn")
    txt = "\n".join(lines)
    print(txt)
    path = os.path.join(L.OUT, "surge_train_report.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(txt)
    print("rapor:", path)


if __name__ == "__main__":
    main()
