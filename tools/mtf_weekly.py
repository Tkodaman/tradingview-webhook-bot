"""
HAFTALIK MTF DOĞRULAMA HATTI — indir -> kısa örnek -> uzun örnek -> tetik çalışması -> özet
===========================================================================================
Çalıştır: python tools/mtf_weekly.py <çıktı_klasörü> [--symbols N]
Botun haftalık zamanlayıcısı (services/engine/weekly_research.py) bunu ayrı bir süreç olarak, düşük öncelikle çalıştırır;
elle de çalıştırılabilir. Çıktı: <klasör>/summary.json (kompakt; Telegram raporu ve sapma uyarısı buradan üretilir).
Ağır ara dosyalar (mum pickle'ları) hat sonunda SİLİNİR; yalnız özet kalır.

Amaç: "hâlâ geçerli mi?" — rejim değiştiğinde katmanlı skorun ve muazzam tetiğin ölçülen üstünlüğü kaybolursa erken uyarı.
Uydurma yok: her sayı gerçek Binance mumlarından hesaplanır; indirme başarısızsa özet 'error' ile biter.
"""
import json
import os
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))


def _load(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def walkforward_panel_a(panel_path):
    """Canlı tasarımın GERÇEK karşılığı: eski skor (cur) vs katmanlı ön bilgi (prior) vs uyarlanan (adapt) vs harman (blend_avg).
    Aynı panelde, aynı ölçütle (yürüyen-ileri, +4sa, 4 saatte bir örnek). Uyarı kuralı bu karşılaştırmayı kullanır."""
    import pandas as pd
    import mtf_walkforward as W
    A = pd.read_pickle(panel_path).reset_index(drop=True)
    if "ret24" not in A:
        A["ret24"] = 0.0
    res = W.run_panel(A, W.PRIOR_A, ["fwd4"], [4], {"fwd4": 2.5}, True)["fwd4"]
    keep = ("ic", "ic_t", "excess_pct", "excess_t", "net_pct", "event_lift_top10", "n")
    return {k: ({f: v.get(f) for f in keep} if v else None) for k, v in res.items() if k in ("cur", "prior", "adapt", "blend_avg")}


def summarize(short, long_, trig, wf=None):
    """Üç çalışmanın sonuçlarından kompakt özet."""
    comp = short.get("S5_test_composites", {})

    def pick(name):
        c = comp.get(name) or {}
        ic = (c.get("ic_fwd4") or {})
        t4 = (c.get("top4_fwd4") or {})
        ev = (c.get("events") or {})
        return {"ic_4h": ic.get("ic"), "ic_t": ic.get("t"), "top4_excess_pct": t4.get("excess_pct"), "top4_net_pct": t4.get("net_mean_pct"),
                "event_lift": ev.get("lift_top10pct")}

    return {
        "universe": {"short": short.get("meta"), "long": long_.get("meta"), "trigger": trig.get("universe")},
        "scores_short_panel_test": {k: pick(k) for k in ("score_current", "score_layered_eq", "score_gate_soft", "score_ridge")},
        "long_ic_24h": {f: (v.get("fwd24") or {}) for f, v in long_.get("ic", {}).items() if f in ("rsi_4h", "rsi_1d", "cmf_4h", "xr_4h", "volr_4h", "dist_ema200_4h")},
        "long_monthly_ic_24h": {f: long_.get("monthly", {}).get(f) for f in ("rsi_4h", "cmf_4h", "xr_4h")},
        "trigger": {
            "with_floor_1h": (trig.get("with_absolute_floor") or {}).get("1h"), "with_floor_4h": (trig.get("with_absolute_floor") or {}).get("4h"),
            "first_half_4h": (trig.get("first_half") or {}).get("4h"), "second_half_4h": (trig.get("second_half") or {}).get("4h"),
        },
        "xr_extreme_bucket_24h": [b for b in (long_.get("buckets", {}).get("xr_4h") or []) if b["range"].startswith("[1.6")],
        "walkforward_4h": wf,
    }


def main(outdir, symbols=80):
    os.makedirs(outdir, exist_ok=True)
    t0 = time.time()
    paths = {k: os.path.join(outdir, v) for k, v in {"kl": "klines.pkl", "short": "short.json", "long": "long.json", "trig": "trigger.json"}.items()}
    summary = {"started": t0, "status": "RUNNING", "symbols_requested": symbols}
    try:
        import mtf_fetch
        mtf_fetch.main(paths["kl"], workers=6, n=symbols)
        summary["fetch_s"] = round(time.time() - t0)
        import mtf_research
        mtf_research.main(paths["kl"], paths["short"])
        import mtf_research_long
        mtf_research_long.main(paths["kl"], paths["long"])
        import mtf_trigger_study
        mtf_trigger_study.main(paths["kl"], paths["short"].replace(".json", "_all.pkl"), paths["trig"])
        summary["after_trigger_s"] = round(time.time() - t0)
        wf = walkforward_panel_a(paths["short"].replace(".json", "_all.pkl"))
        summary.update(summarize(_load(paths["short"]), _load(paths["long"]), _load(paths["trig"]), wf))
        summary["status"] = "OK"
    except Exception as e:
        summary["status"] = "ERROR"
        summary["error"] = f"{type(e).__name__}: {e}"
        summary["trace"] = traceback.format_exc()[-1500:]
    summary["finished"] = time.time()
    summary["duration_s"] = round(summary["finished"] - t0)
    with open(os.path.join(outdir, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1, default=float)
    for f in os.listdir(outdir):                         # ağır ara dosyalar silinir
        if f.endswith(".pkl"):
            try:
                os.unlink(os.path.join(outdir, f))
            except OSError:
                pass
    print(f"[weekly] {summary['status']} {summary['duration_s']} sn")
    return summary


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "data", "research")
    n = 80
    if "--symbols" in sys.argv:
        n = int(sys.argv[sys.argv.index("--symbols") + 1])
    s = main(out, n)
    sys.exit(0 if s["status"] == "OK" else 1)
