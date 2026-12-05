"""
KAYIP NEDEN ANALİZİ — gölge arena arşivinden GERÇEK veriyle (sahte/rastgele grafik yok)
=======================================================================================
Eskiden "Hata Sınıflandırması" grafiği az işlem varken rastgele sayı (random.randint) üretiyordu. Bu modül kapanmış gölge
işlem arşivinden (data/shadow_history_archive.json) her ZARARLI (maliyet düşülmüş) işlem için neden etiketleri çıkarır.

Etiketler (bir zarar birden fazla etikete sahip olabilir; grafikte BİRİNCİL neden sayılır, toplam = zarar sayısı):
  KRIZ_REJIMI      : PANIC_CRASH/CRASH/CAPITULATION rejiminde açıldı
  STOP_OUT         : stop-loss tetiklendi, öncesinde hiç anlamlı kâr görmedi (ters giriş — asıl sorun giriş)
  STOP_KARDAN      : stop-loss tetiklendi ama önce MFE >= 1.5 x maliyet görmüştü (kârdan stopa döndü)
  KILIT_KAYMASI    : kâr kilidi (stop >= giriş) tetiklendi ama zararda kapandı — gölge kontrolü ~40 sn+ gecikmeli fiyatla çalışır,
                     dolum kilit seviyesinin altına yazılır (25 Eki ölçümü: kilit çıkışlarının %85'i seviyenin altında). Simülasyon kaybı.
  ZAMAN_STOPU_ZARAR: süre dolunca zararda kapandı (getiri yönsüzdü)
  ISLEM_MALIYETI   : brüt getiri >= 0 ya da |kayıp| <= gidiş-dönüş maliyeti (maliyet yedi)
  TEKRAR_GIRIS     : aynı sembolde son 6 saatte zaten >=2 zararlı kapanış vardı
  ACILIS_OYNAKLIGI : ABD seansı açılış penceresi (13:00-15:00 UTC) — haber/açılış oynaklığı
  TEPE_VERILDI     : tepe (MFE) maliyetin 1.5 katını aştı ama zararda bitti (kâr korunamadı) — MFE verisi gerekir
Grafik (25 Eki): çubuk = NET KAYIP TUTARI (adet değil; 'Stop-loss' adetçe 1,5 kat ama tutarca 8 kat büyüktü), kategoriler örtüşmez.
"""
from __future__ import annotations

import time
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional

from services.engine import loss_guard as lg

LABELS_TR = {
    "KRIZ_REJIMI": "Kriz rejimi girişi",
    "STOP_OUT": "Ters giriş → stop",
    "STOP_KARDAN": "Kârdan stopa döndü",
    "KILIT_KAYMASI": "Kâr kilidi geç doldu",
    "ZAMAN_STOPU_ZARAR": "Zaman stopu (yönsüz)",
    "ISLEM_MALIYETI": "İşlem maliyeti",
    "TEKRAR_GIRIS": "Tekrarlı giriş",
    "ACILIS_OYNAKLIGI": "Seans açılış oynaklığı",
    "TEPE_VERILDI": "Kâr geri verildi (süre/rotasyon)",
    "DIGER": "Diğer",
}
CONTEXT_LABELS = ("KRIZ_REJIMI", "ACILIS_OYNAKLIGI", "TEKRAR_GIRIS")   # nedenden çok BAĞLAM: zarar sayısı tek başına neden kanıtlamaz
PRIORITY = ["STOP_KARDAN", "STOP_OUT", "KILIT_KAYMASI", "TEPE_VERILDI", "TEKRAR_GIRIS", "KRIZ_REJIMI", "ACILIS_OYNAKLIGI", "ZAMAN_STOPU_ZARAR", "ISLEM_MALIYETI"]


def _reason(r: Dict[str, Any]) -> str:
    return str((r.get("execution_scenario") or {}).get("exit_reason", ""))


def _is_stop(r: Dict[str, Any]) -> bool:
    x = _reason(r)
    return "Zarar Kes" in x or "STOP_LOSS" in x or "Stop Loss" in x


def _open_hour_utc(r: Dict[str, Any]) -> Optional[int]:
    ts = lg._parse_ts(r.get("opened_at"))
    return None if ts is None else int(time.gmtime(ts).tm_hour)


def _sym_positions(rows: List[Dict[str, Any]]) -> Dict[Any, List[int]]:
    """Sembol -> satır konumları (artan). Önceki-işlem taramasını O(n²)'den sembol başına küçültür."""
    pos: Dict[Any, List[int]] = defaultdict(list)
    for j, r in enumerate(rows):
        pos[r.get("symbol")].append(j)
    return pos


def _prior_same(rows: List[Dict[str, Any]], pos: Dict[Any, List[int]], i: int) -> List[Dict[str, Any]]:
    """i'den önce gelen ve aynı sembole ait işlemler (label_loss yalnız bunları kullanır)."""
    return [rows[j] for j in pos[rows[i].get("symbol")] if j < i]


def label_loss(r: Dict[str, Any], prior: List[Dict[str, Any]]) -> List[str]:
    """Bir zararlı işlem için neden etiketleri (öncelik sırasıyla)."""
    labels: List[str] = []
    cost = lg.round_trip_cost_pct(r.get("market_group", "CRYPTO"))
    gross = float(r.get("pnl_pct") or 0.0)
    regime = (r.get("market_conditions") or {}).get("regime")
    mfe = (r.get("asset_behavior") or {}).get("mfe_pct")
    peaked = mfe is not None and float(mfe) >= 1.5 * cost
    if _is_stop(r):
        labels.append("STOP_KARDAN" if peaked else "STOP_OUT")
    if _reason(r).startswith("Kâr Kilidi"):
        labels.append("KILIT_KAYMASI")
    if peaked:
        labels.append("TEPE_VERILDI")
    opened = lg._parse_ts(r.get("opened_at"))
    if opened is not None:
        recent_losses = [p for p in prior if p.get("symbol") == r.get("symbol") and lg._parse_ts(p.get("closed_at")) is not None
                         and 0 <= opened - lg._parse_ts(p.get("closed_at")) <= lg.STREAK_WINDOW_S and lg.net_pct(p) < 0]
        if len(recent_losses) >= 2:
            labels.append("TEKRAR_GIRIS")
    if regime in lg.CRASH_REGIMES:
        labels.append("KRIZ_REJIMI")
    h = _open_hour_utc(r)
    if h is not None and 13 <= h < 15 and r.get("market_group") in ("NASDAQ", "CRYPTO"):
        labels.append("ACILIS_OYNAKLIGI")
    if not _is_stop(r) and ("Zaman" in _reason(r) or "ROTATION" in _reason(r)) and gross < 0:
        labels.append("ZAMAN_STOPU_ZARAR")
    if gross >= 0 or abs(gross) <= cost:
        labels.append("ISLEM_MALIYETI")
    return labels or ["DIGER"]


def analyze(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    rows = sorted(rows, key=lambda r: lg._parse_ts(r.get("closed_at")) or 0.0)
    n = len(rows)
    if not n:
        return {"n": 0, "message": "Arşivde kapanmış gölge işlem yok (uydurma veri üretilmez)."}
    nets = [lg.net_pct(r) for r in rows]
    gross = [float(r.get("pnl_pct") or 0.0) for r in rows]
    costs = [lg.round_trip_cost_pct(r.get("market_group", "CRYPTO")) for r in rows]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    payoff = (avg_win / abs(avg_loss)) if avg_loss else None
    breakeven_hit = (1.0 / (1.0 + payoff)) * 100.0 if payoff else None

    primary, multi = Counter(), Counter()
    loss_amount = defaultdict(float)
    pos = _sym_positions(rows)
    for i, r in enumerate(rows):
        if nets[i] > 0:
            continue
        lab = label_loss(r, _prior_same(rows, pos, i))
        multi.update(lab)
        first = next((x for x in PRIORITY if x in lab), lab[0])
        primary[first] += 1
        loss_amount[first] += nets[i]

    def grp(keyfn):
        d = defaultdict(list)
        for i, r in enumerate(rows):
            d[keyfn(r)].append(nets[i])
        return {k: {"n": len(v), "hit": round(100.0 * sum(1 for x in v if x > 0) / len(v), 1), "avg_net": round(sum(v) / len(v), 3),
                    "total_net": round(sum(v), 2)} for k, v in sorted(d.items(), key=lambda kv: sum(kv[1]))}

    by_regime = grp(lambda r: (r.get("market_conditions") or {}).get("regime"))
    by_market = grp(lambda r: r.get("market_group"))
    by_hour = grp(lambda r: f"{_open_hour_utc(r):02d}" if _open_hour_utc(r) is not None else "?")
    by_sym = defaultdict(list)
    for i, r in enumerate(rows):
        by_sym[r.get("symbol")].append(nets[i])
    worst = sorted(((k, len(v), round(sum(v), 2)) for k, v in by_sym.items()), key=lambda x: x[2])[:8]
    mfe_known = sum(1 for r in rows if (r.get("asset_behavior") or {}).get("mfe_pct") is not None)

    out = {
        "n": n,
        "context_lift": context_lift(rows, nets),
        "gross_total_pct": round(sum(gross), 2),
        "cost_total_pct": round(sum(costs), 2),
        "net_total_pct": round(sum(nets), 2),
        "hit_gross_pct": round(100.0 * sum(1 for x in gross if x > 0) / n, 1),
        "hit_net_pct": round(100.0 * len(wins) / n, 1),
        "avg_win_net_pct": round(avg_win, 3), "avg_loss_net_pct": round(avg_loss, 3),
        "payoff": None if payoff is None else round(payoff, 2),
        "breakeven_hit_pct": None if breakeven_hit is None else round(breakeven_hit, 1),
        "loss_causes_primary": [{"key": k, "label": LABELS_TR[k], "n": primary[k], "net_pct": round(loss_amount[k], 2)}
                                for k in sorted(primary, key=lambda x: loss_amount[x])],   # en çok PARA kaybettiren önce
        "loss_causes_multi": {LABELS_TR[k]: v for k, v in multi.most_common()},
        "by_regime": by_regime, "by_market": by_market, "by_open_hour_utc": by_hour, "worst_symbols": worst,
        "mfe_coverage": f"{mfe_known}/{n}",
        "window": [rows[0].get("closed_at"), rows[-1].get("closed_at")],
    }
    out["insights"] = insights(out)
    return out


def context_lift(rows: List[Dict[str, Any]], nets: List[float]) -> Dict[str, Dict[str, Any]]:
    """Bağlam etiketleri için TABAN ORANI karşılaştırması. 'Kriz rejiminde zararların %32'si' tek başına bir şey söylemez: işlemlerin
    %53'ü zaten kriz rejiminde açıldıysa beklenen pay budur. Karşılaştırma: etiketli işlemlerde zarar oranı vs etiketsiz (lift = oran/oran).
    lift ~1 -> bağlam zararı artırmıyor (yalnız sık görülüyor); >1.2 anlamlı olabilir (örnek küçükse kanıt değildir)."""
    out: Dict[str, Dict[str, Any]] = {}
    flags: Dict[str, List[bool]] = {k: [] for k in CONTEXT_LABELS}
    pos = _sym_positions(rows)
    for i, r in enumerate(rows):
        lab = set(label_loss(r, _prior_same(rows, pos, i)))
        for k in CONTEXT_LABELS:
            flags[k].append(k in lab)
    for k, fl in flags.items():
        w = [nets[i] <= 0 for i in range(len(rows)) if fl[i]]
        wo = [nets[i] <= 0 for i in range(len(rows)) if not fl[i]]
        if not w or not wo:
            continue
        lr_w, lr_wo = sum(w) / len(w), sum(wo) / len(wo)
        out[k] = {"label": LABELS_TR[k], "share_of_trades_pct": round(100.0 * len(w) / len(rows), 1), "n": len(w),
                  "loss_rate_with_pct": round(100.0 * lr_w, 1), "loss_rate_without_pct": round(100.0 * lr_wo, 1),
                  "avg_net_with": round(sum(nets[i] for i in range(len(rows)) if fl[i]) / len(w), 3),
                  "avg_net_without": round(sum(nets[i] for i in range(len(rows)) if not fl[i]) / len(wo), 3),
                  "lift": round(lr_w / lr_wo, 2) if lr_wo > 0 else None,
                  "evidence": "yetersiz (n<30)" if len(w) < 30 or len(wo) < 30 else "ölçülebilir"}
    return out


def insights(a: Dict[str, Any]) -> List[str]:
    tips: List[str] = []
    if a["cost_total_pct"] > 0 and a["net_total_pct"] < a["gross_total_pct"]:
        tips.append(f"İşlem maliyeti toplam %{a['cost_total_pct']:.1f} yedi: brüt %{a['gross_total_pct']:+.1f} -> net %{a['net_total_pct']:+.1f}. "
                    f"Maliyet düşülünce isabet %{a['hit_gross_pct']:.0f} -> %{a['hit_net_pct']:.0f}. Aşırı alım-satımı azalt (kazananı koştur, "
                    f"beklenen hareket < 3x maliyet olan girişi alma).")
    if a["payoff"] is not None and a["breakeven_hit_pct"] is not None and a["hit_net_pct"] < a["breakeven_hit_pct"]:
        tips.append(f"Getiri/risk {a['payoff']}: başa baş için isabet %{a['breakeven_hit_pct']:.0f} gerekir, gerçek %{a['hit_net_pct']:.0f}.")
    worst_reg = next(iter(a["by_regime"].items()), None)
    if worst_reg and worst_reg[1]["total_net"] < 0:
        tips.append(f"En kötü rejim {worst_reg[0]}: {worst_reg[1]['n']} işlem, net %{worst_reg[1]['total_net']:+.1f}. Giriş kapısı bu rejimde sıkılaşmalı.")
    return tips


def chart_series(a: Dict[str, Any], top: int = 5):
    """Grafik için (etiketler, değerler, ipuçları). Değer = net kayıp tutarı (|toplam net %|), adet ipucunda. Veri yoksa dürüstçe boş."""
    if not a.get("n") or not a.get("loss_causes_primary"):
        return ["DOĞRULANMIŞ VERİ YOK"], [0], ["Henüz yeterli gerçek zararlı işlem kaydı yok"]
    rows = a["loss_causes_primary"][:top]
    cl = a.get("context_lift") or {}

    def tip(r):
        t = f"{r['label']} | {r['n']} zararlı işlem | net %{r['net_pct']:+.2f}"
        c = cl.get(r["key"])
        if c:       # bağlam etiketi: taban oranıyla birlikte göster (yalnız sık görülen bir bağlam neden sayılmasın)
            t += (f" | tüm işlemlerin %{c['share_of_trades_pct']:.0f}'inde var; zarar oranı %{c['loss_rate_with_pct']:.0f} "
                  f"(yokken %{c['loss_rate_without_pct']:.0f}, lift {c['lift']}) - {c['evidence']}")
        return t
    return ([r["label"] for r in rows], [round(abs(r["net_pct"]), 1) for r in rows], [tip(r) for r in rows])


def analyze_archive() -> Dict[str, Any]:
    try:
        from services.engine.shadow_archive_engine import shadow_archive_engine
        return analyze(list(shadow_archive_engine.archive_history))
    except Exception as e:
        return {"n": 0, "message": f"Arşiv okunamadı: {type(e).__name__}"}
