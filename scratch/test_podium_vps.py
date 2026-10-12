import json
import urllib.request

try:
    # 1. Trigger live-matrix to populate podium candidates
    print("Fetching live-matrix to update podium snapshots...")
    req = urllib.request.urlopen("http://127.0.0.1:8000/api/market/live-matrix", timeout=15)
    matrix_data = json.loads(req.read().decode('utf-8'))
    print("Matrix successfully loaded.")
    
    # 2. Check darwin-podium-audit
    print("\nFetching /api/analytics/darwin-podium-audit...")
    req2 = urllib.request.urlopen("http://127.0.0.1:8000/api/analytics/darwin-podium-audit", timeout=10)
    audit = json.loads(req2.read().decode('utf-8'))
    
    summary = audit.get("summary", {})
    print("=== PODYUM DENETİM VE DOĞRULAMA ÖZETİ ===")
    print(f"Toplam Takip Edilen Aday Sayısı: {summary.get('total_tracked')}")
    print(f"Canlı Yarışta Takip Edilenler: {summary.get('active_tracking_count')}")
    print(f"Hedefe Ulaşma Başarı Oranı: %{summary.get('overall_accuracy_rate')}")
    print(f"Ortalama Zirve Kârı: %{summary.get('avg_max_gain_pct')}")
    print(f"Ortalama Anlık Geri Çekilme: %{summary.get('avg_pullback_pct')}")
    
    active = audit.get("active_candidates", [])
    print(f"\n=== AKTİF TAKİPTEKİ İLK 4 PODYUM ADAYLARI ({len(active)}) ===")
    for a in active[:8]:
        print(f"#{a.get('initial_rank')} {a.get('symbol')} ({a.get('market')}): Giriş=${a.get('entry_price')} -> Güncel=${a.get('current_price')} | Zirve=+%{a.get('max_gain_pct')}% | Çekilme=%{a.get('pullback_from_peak_pct')}% | Hedef=+%{a.get('target_pct')}% | Durum: {a.get('outcome_label')}")
        
    mutations = audit.get("darwin_mutations", [])
    if mutations:
        print(f"\n=== PODYUMDAN ÖĞRENİLEN DARWIN MUTASYONLARI ({len(mutations)}) ===")
        for m in mutations:
            print(f"- {m.get('rule')}: {m.get('trigger')} -> {m.get('action')}")
except Exception as e:
    import traceback
    traceback.print_exc()
