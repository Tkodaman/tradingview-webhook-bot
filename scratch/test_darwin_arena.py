import sys
import os
sys.path.insert(0, os.path.abspath("."))
import json
from services.data_ingestion.tradingview_live_client import tradingview_live_client
from services.engine.darwin_tournament_engine import darwin_tournament_engine

sys.stdout.reconfigure(encoding='utf-8')

print("=== TEST: DARWIN GLADYATÖR ARENASI İLK SNAPSHOT & TELEMETRİ ===")

# 1. Fetch live ticks
live_data = tradingview_live_client.fetch_live_market_data()
print(f"Canlı Piyasa Ticks Adedi: {len(live_data)}")

# 2. Reset last_snapshot_hour to force a snapshot
darwin_tournament_engine.last_snapshot_hour = -1
snap = darwin_tournament_engine.take_hourly_snapshot(live_data)

if snap:
    print(f"✅ Başarılı Snapshot Alındı! Round ID: {snap['round_id']}")
    for grp_name, glads in snap["groups"].items():
        print(f"\n[{grp_name} GLADYATÖRLERİ]")
        for g in glads:
            print(f"  #{g['rank']} {g['symbol']:12} | Giriş: ${g['entry_price']:.4f} | Hedef: ${g['target_price']:.4f} (+%{g['target_pct']:.1f}) | Güven: %{g['confidence']:.1f} | XR: {g['xray_ratio']:.2f}")
else:
    print("Snapshot alınamadı veya veri boş.")

# 3. Telemetry test
telemetry = darwin_tournament_engine.get_arena_telemetry(live_data)
print("\n=== ARENA TELEMETRİ ÇIKTISI ===")
print(f"Durum: {telemetry['status']}")
print(f"Aktif Tur: {telemetry['active_round_id']}")
print("Genetik Sıralama Çarpanları:")
for k, v in telemetry["genetic_ranking_multipliers"].items():
    print(f"  - {k}: {v}")

print("\nTurnuva Motoru Sorunsuz Çalışıyor!")
