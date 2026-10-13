#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
╔══════════════════════════════════════════════════════════════════════════════╗
║  DARWIN ARENA — OTONOMİK FIRSAT İZLEME VE 2 SAATLİK KONSEY RAPOR SİSTEMİ  ║
║  Her 2 saatte bir Top-4 varlık snapshot'ı + karşılaştırmalı analiz          ║
║  Sabah 10:00'da nihai kapanış konsey raporu sunulur                          ║
╚══════════════════════════════════════════════════════════════════════════════╝
"""

import requests
import json
import os
import time
import math
from datetime import datetime, timezone, timedelta
from pathlib import Path

# ── YAPILANDIRMA ────────────────────────────────────────────────────────────
VPS_BASE       = "http://127.0.0.1:8000"     # VPS'teki localhost (bu script VPS'te çalışır)
SAVE_DIR       = Path("/home/ASUS/tradingview-webhook-bot/scratch/darwin_arena")
SNAPSHOT_FILE  = SAVE_DIR / "snapshots.json"
REPORT_FILE    = SAVE_DIR / "konsey_rapor.md"
INTERVAL_SEC   = 7200   # 2 saat
TOP_N          = 4      # İzlenecek varlık sayısı
TZ_TR          = timezone(timedelta(hours=3))  # Türkiye saati

SAVE_DIR.mkdir(parents=True, exist_ok=True)

# ── YARDIMCI ────────────────────────────────────────────────────────────────
def now_tr():
    return datetime.now(TZ_TR)

def ts_str():
    return now_tr().strftime("%Y-%m-%d %H:%M")

def pct_arrow(val):
    if val is None: return "—"
    return f"{'▲' if val >= 0 else '▼'} {val:+.2f}%"

def load_snapshots():
    if SNAPSHOT_FILE.exists():
        with open(SNAPSHOT_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return []

def save_snapshots(snaps):
    with open(SNAPSHOT_FILE, "w", encoding="utf-8") as f:
        json.dump(snaps, f, ensure_ascii=False, indent=2)

# ── CANLI VERİ ÇEKME ────────────────────────────────────────────────────────
def fetch_live_matrix():
    """Bot'tan canlı matrix skor listesini çek — 2x retry, 30s timeout."""
    for attempt in range(2):
        try:
            r = requests.get(f"{VPS_BASE}/api/market/live-matrix", timeout=30)
            r.raise_for_status()
            data = r.json()
            crypto = data.get("grouped", {}).get("CRYPTO", [])
            return sorted(crypto, key=lambda x: x.get("ranking_score", 0), reverse=True)
        except Exception as e:
            print(f"[HATA] live-matrix (deneme {attempt+1}/2): {e}")
            if attempt == 0:
                import time as _t; _t.sleep(10)
    return []


def fetch_darwin_arena():
    """Darwin arena podium verisini çek."""
    try:
        r = requests.get(f"{VPS_BASE}/api/analytics/darwin-arena", timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f"[HATA] darwin-arena: {e}")
        return {}

def fetch_regime():
    """Piyasa rejim datasını çek."""
    try:
        r = requests.get(f"{VPS_BASE}/api/analytics/regime-council", timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        return {}

def fetch_shadow_summary():
    """Gölge arena PnL özetini çek."""
    try:
        r = requests.get(f"{VPS_BASE}/api/analytics/shadow-summary", timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        return {}

def fetch_asset_price(symbol):
    """Tek varlık için anlık fiyat çek."""
    try:
        r = requests.get(f"{VPS_BASE}/api/market-matrix", timeout=10)
        data = r.json().get("grouped", {})
        for group in data.values():
            for item in group:
                if item.get("symbol","").upper() == symbol.upper():
                    return item.get("current_price"), item.get("change_pct")
        return None, None
    except:
        return None, None

# ── SNAPSHOT KAYDET ──────────────────────────────────────────────────────────
def take_snapshot(label="ZAMANLANMIŞ"):
    """Anlık Top-4 snapshot al ve kaydet."""
    print(f"\n[{ts_str()}] Snapshot alınıyor... ({label})")

    matrix = fetch_live_matrix()
    if not matrix:
        print("[UYARI] Matris boş — snapshot atlandı.")
        return None

    top4 = matrix[:TOP_N]
    regime = fetch_regime()
    shadow = fetch_shadow_summary()
    darwin = fetch_darwin_arena()

    snap = {
        "timestamp": ts_str(),
        "label": label,
        "regime": regime.get("regime", "BILINMIYOR") if isinstance(regime, dict) else "?",
        "fear_greed": regime.get("fear_greed_index") if isinstance(regime, dict) else None,
        "shadow_pnl": shadow.get("total_pnl_pct") if isinstance(shadow, dict) else None,
        "top4": []
    }

    for i, asset in enumerate(top4):
        sym = asset.get("symbol", "?")
        snap["top4"].append({
            "rank":          i + 1,
            "symbol":        sym,
            "score":         round(asset.get("ranking_score", 0), 1),
            "phase":         asset.get("momentum_phase", "?"),
            "badge":         asset.get("badge", "?"),
            "chg_pct":       round(asset.get("change_pct", 0), 2),
            "price":         asset.get("current_price"),
            "cmf":           round(asset.get("cmf", 0), 3),
            "rsi":           round(asset.get("rsi", 0), 1),
            "vol_ratio":     round(asset.get("volume_ratio", 1), 2),
            "runway_pct":    round(asset.get("runway_pct", 0), 1),
            "decision":      asset.get("decision", "?"),
            "reason":        (asset.get("reason") or "")[:80],
            "tier":          asset.get("tier", 0),
        })
        print(f"  #{i+1} {sym:12s} | Skor:{snap['top4'][i]['score']:5.1f} | {snap['top4'][i]['phase']:18s} | %{snap['top4'][i]['chg_pct']:+.2f} | RSI:{snap['top4'][i]['rsi']}")

    snaps = load_snapshots()
    snaps.append(snap)
    save_snapshots(snaps)
    print(f"  -> {len(snaps)} snapshot birikti.")
    return snap

# ── KONSEY KARŞILAŞTIRMA VE RAPOR ────────────────────────────────────────────
def generate_report(final=False):
    """Biriktirilen snapshotları karşılaştır, konsey raporu üret."""
    snaps = load_snapshots()
    if len(snaps) < 2:
        print("[BİLGİ] Henüz karşılaştırma için yeterli snapshot yok.")
        return

    now = now_tr()
    report_lines = []
    add = report_lines.append

    title = "SABAH NIHAI KONSEY RAPORU (08:00-10:00)" if final else f"2 SAATLİK KONSEY ARA RAPORU"
    add(f"# 🏛️ DARWIN ARENA — {title}")
    add(f"**Rapor Zamanı:** {ts_str()} | **Toplam Snapshot:** {len(snaps)}")
    add(f"**İzleme Başlangıcı:** {snaps[0]['timestamp']} | **Bitiş:** {snaps[-1]['timestamp']}")
    add("")

    # ── REJIM ÖZETİ
    add("## 🌐 PİYASA REJİMİ GELİŞİMİ")
    add("| Zaman | Rejim | Fear/Greed | Gölge PnL |")
    add("|---|---|---|---|")
    for s in snaps:
        fg = f"{s['fear_greed']:.0f}" if s.get('fear_greed') else "—"
        spnl = f"{s['shadow_pnl']:+.2f}%" if s.get('shadow_pnl') is not None else "—"
        add(f"| {s['timestamp']} | {s['regime']} | {fg} | {spnl} |")
    add("")

    # ── HER VARLIK İÇİN PERFORMANS TAKİBİ
    add("## 🏆 TOP-4 VARLIK DARWIN YARIŞI")
    add("")

    # Tüm snapshot'larda görülen tüm sembolleri topla
    all_symbols = {}
    for s in snaps:
        for a in s["top4"]:
            sym = a["symbol"]
            if sym not in all_symbols:
                all_symbols[sym] = {"appearances": 0, "scores": [], "chg_history": [],
                                     "phases": [], "first_price": None, "last_price": None,
                                     "first_snap": s["timestamp"], "best_score": 0, "rank_history": []}
            all_symbols[sym]["appearances"] += 1
            all_symbols[sym]["scores"].append(a["score"])
            all_symbols[sym]["chg_history"].append(a["chg_pct"])
            all_symbols[sym]["phases"].append(a["phase"])
            all_symbols[sym]["rank_history"].append(a["rank"])
            if all_symbols[sym]["first_price"] is None:
                all_symbols[sym]["first_price"] = a["price"]
            all_symbols[sym]["last_price"] = a["price"]
            if a["score"] > all_symbols[sym]["best_score"]:
                all_symbols[sym]["best_score"] = a["score"]

    # Tutarlılık skoru: Kaç kez Top-4'te kaldı × ortalama skor
    darwin_score = {}
    for sym, d in all_symbols.items():
        consistency = d["appearances"] / len(snaps)
        avg_score   = sum(d["scores"]) / len(d["scores"])
        avg_rank    = sum(d["rank_history"]) / len(d["rank_history"])
        # Fiyat değişimi: ilk vs son
        price_chg = None
        if d["first_price"] and d["last_price"] and d["first_price"] > 0:
            price_chg = (d["last_price"] - d["first_price"]) / d["first_price"] * 100
        darwin_score[sym] = {
            "consistency": consistency,
            "avg_score": avg_score,
            "avg_rank": avg_rank,
            "price_chg": price_chg,
            "appearances": d["appearances"],
            "first_snap": d["first_snap"],
            "phases": d["phases"],
            "best_score": d["best_score"],
        }

    # Sırala: Tutarlılık × ort_skor
    ranked = sorted(darwin_score.items(), key=lambda x: x[1]["consistency"] * x[1]["avg_score"], reverse=True)

    add("| 🏅 | Sembol | Tutarlılık | Ort.Skor | En İyi | Ort.Sıra | Fiyat Δ | Baskın Faz |")
    add("|---|---|---|---|---|---|---|---|")
    medals = ["🥇","🥈","🥉","4️⃣","5️⃣","6️⃣","7️⃣","8️⃣"]
    for i, (sym, d) in enumerate(ranked):
        medal = medals[i] if i < len(medals) else f"{i+1}"
        consist_bar = "█" * int(d["consistency"] * 10) + "░" * (10 - int(d["consistency"] * 10))
        price_str = f"{d['price_chg']:+.2f}%" if d["price_chg"] is not None else "—"
        baskın_faz = max(set(d["phases"]), key=d["phases"].count) if d["phases"] else "?"
        add(f"| {medal} | **{sym}** | {consist_bar} {d['consistency']*100:.0f}% | {d['avg_score']:.1f} | {d['best_score']:.1f} | #{d['avg_rank']:.1f} | {price_str} | `{baskın_faz}` |")
    add("")

    # ── SNAPSHOT ZAMAN ÇİZELGESİ (İlk 4 varlık için detay)
    add("## 📊 SNAPSHOT ZAMAN ÇİZELGESİ (İlk 4 Varlık)")
    top4_symbols = [sym for sym, _ in ranked[:4]]
    for sym in top4_symbols:
        add(f"\n### `{sym}` — Zaman Serisi")
        add("| Zaman | Skor | Faz | %Chg | RSI | CMF | Karar |")
        add("|---|---|---|---|---|---|---|")
        for s in snaps:
            for a in s["top4"]:
                if a["symbol"] == sym:
                    add(f"| {s['timestamp']} | {a['score']} | `{a['phase']}` | {a['chg_pct']:+.2f}% | {a['rsi']} | {a['cmf']:+.3f} | {a['decision']} |")
    add("")

    # ── DARWIN KAZANANLAR VE KAYBEDENLER
    add("## ⚡ DARWIN SEÇİLİM KARARI")
    add("")
    winners = [(sym, d) for sym, d in ranked if d["consistency"] >= 0.75]
    survivors = [(sym, d) for sym, d in ranked if 0.50 <= d["consistency"] < 0.75]
    eliminated = [(sym, d) for sym, d in ranked if d["consistency"] < 0.50]

    if winners:
        add("### 🦁 DARWIN KAZANANLARI (Tutarlılık ≥ %75)")
        for sym, d in winners:
            pc = f"{d['price_chg']:+.2f}%" if d["price_chg"] is not None else "?"
            add(f"- **{sym}**: Ort.Skor {d['avg_score']:.1f} | Fiyat Δ: {pc} | {d['appearances']}/{len(snaps)} periyot listede ✅")
        add("")

    if survivors:
        add("### 🐯 HAYATTAKİLER (Tutarlılık %50-%75)")
        for sym, d in survivors:
            pc = f"{d['price_chg']:+.2f}%" if d["price_chg"] is not None else "?"
            add(f"- **{sym}**: Ort.Skor {d['avg_score']:.1f} | Fiyat Δ: {pc} | İzlemeye devam ⚠️")
        add("")

    if eliminated:
        add("### 💀 ELENENLER (Tutarlılık < %50 — Liste dışı kaldı)")
        for sym, d in eliminated:
            pc = f"{d['price_chg']:+.2f}%" if d["price_chg"] is not None else "?"
            add(f"- **{sym}**: Sadece {d['appearances']}/{len(snaps)} periyotta görüldü | Fiyat Δ: {pc} ❌")
        add("")

    # ── SABAH 10:00 KONSEY TAVSİYESİ (yalnızca final raporda)
    if final:
        add("## 🌅 SABAH 10:00 — ADMİN KONSEY EYLEM PLANI")
        add("")
        add("> Gece boyunca toplanan veriler ışığında aşağıdaki kararlar önerilmektedir.")
        add("")
        add("### 🔑 ANA BULGULAR")

        if winners:
            add(f"- **En tutarlı varlık:** `{winners[0][0]}` — Gece boyunca Top-4'te kaldı, skor ortalaması {winners[0][1]['avg_score']:.1f}")
            pc0 = f"{winners[0][1]['price_chg']:+.2f}%" if winners[0][1]['price_chg'] is not None else "?"
            add(f"  - Fiyat hareketi: {pc0} (izleme başından itibaren)")
        
        add("")
        add("### 📋 EYLEM ÖNCELİKLERİ")
        add("| Öncelik | Eylem | Gerekçe |")
        add("|---|---|---|")
        
        for i, (sym, d) in enumerate(winners[:2], 1):
            pc = f"{d['price_chg']:+.2f}%" if d["price_chg"] is not None else "?"
            add(f"| P{i} — YÜKSEK | `{sym}` pozisyon değerlendirmesi | Gece tutarlılığı %{d['consistency']*100:.0f}, skor {d['avg_score']:.1f}, fiyat Δ: {pc} |")
        
        for sym, d in eliminated[:2]:
            add(f"| P3 — DÜŞÜK | `{sym}` izleme listesinden çıkar | Tutarlılık %{d['consistency']*100:.0f} — gece dışarıda kaldı |")
        
        add("")
        add("### ⚠️ RİSK NOTLARI")
        add("- Sabah seansı açılışında (09:00-10:00) hacim patlamasını bekle — sahte kırılım riski yüksek")
        add("- CMF pozitif + hacim artışı olmadan giriş yapma")
        add("- Gece boyunca fazlı döngüde kalan varlıklar sabah FOMO tuzağı olabilir")
        add("- Rejim değişikliği varsa tüm pozisyon boyutlarını %50 küçült")
        add("")
        add("### 📌 KONSEY KARARI")
        add(f"- Toplam izleme süresi: {len(snaps)} periyot × 2 saat = ~{len(snaps)*2} saat")
        add(f"- Darwin galiplerini sabah açılışında fiyat teyidiyle pozisyona al")
        add(f"- Elenenler için en az 1 haftalık bekleme süresi uygula")
        add("")

    add("---")
    add(f"*Konsey Darwin Arena Raporu — Otonom Üretildi | {ts_str()}*")

    report_text = "\n".join(report_lines)
    with open(REPORT_FILE, "w", encoding="utf-8") as f:
        f.write(report_text)

    print(f"\n[{ts_str()}] Konsey raporu kaydedildi: {REPORT_FILE}")
    print("=" * 70)
    print(report_text[:2000])  # İlk 2000 karakteri konsola bas
    return report_text

# ── ANA DÖNGÜ ────────────────────────────────────────────────────────────────
def main():
    MAX_PERIODS   = 8   # 8 x 2h = 16 saat izleme
    START_TIME    = now_tr()

    print("=" * 70)
    print("  DARWIN ARENA — OTONOMİK İZLEME BAŞLADI")
    print(f"  Başlangıç: {ts_str()}")
    print(f"  Her {INTERVAL_SEC//60} dakikada bir snapshot | Max {MAX_PERIODS} periyot ({MAX_PERIODS*2}h)")
    print("=" * 70)

    # İlk snapshot'ı hemen al
    take_snapshot("BAŞLANGIÇ (T0)")

    for period in range(1, MAX_PERIODS + 1):
        # 2 saatlik bekleme
        print(f"[{ts_str()}] Periyot {period}/{MAX_PERIODS} — Sonraki snapshot: {INTERVAL_SEC//60} dakika sonra...")
        time.sleep(INTERVAL_SEC)

        label = f"T+{period*2}h"
        take_snapshot(label)

        # Son periyot mu?
        is_final = (period == MAX_PERIODS)
        generate_report(final=is_final)

        if is_final:
            print(f"\n[{ts_str()}] {MAX_PERIODS} periyot tamamlandı — Nihai Konsey Raporu hazır.")
            break

    print("\n[BİTİŞ] Darwin Arena izleme tamamlandı. Raporu okuyun.")

if __name__ == "__main__":
    main()

