import sys
import os
import json
from pathlib import Path

# Fix python path
BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.stdout.reconfigure(encoding='utf-8')

from services.engine.market_regime_engine import (
    regime_engine,
    REGIME_CRASH,
    REGIME_POST_CRASH_REBOUND,
    REGIME_SIDEWAYS,
    REGIME_BULL,
    REGIME_MEGA_BULL,
    DECISION_MATRIX,
    TRAILING_MATRIX
)
from services.engine.autonomous_council import autonomous_council
from services.engine.darwin_evolution_engine import darwin_evolution_engine

def run_comprehensive_regime_stress_test():
    print("================================================================================")
    print("🏛️ OTONOM REJİM & SENARYO KONSEYİ - BACKEND STRES TESTİ VE HATA DENETİMİ")
    print("================================================================================")
    
    total_tests = 0
    passed_tests = 0
    findings = []
    
    # ── TEST 1: ÇÖKÜŞ / PANİK PİYASA REJİMİ (FLASH CRASH) ──
    total_tests += 1
    print("\n[TEST 1] ÇÖKÜŞ / PANİK REJİMİ SENARYOSU:")
    mock_wick_crash = {
        "is_panic_regime": True,
        "panic_score": 95.0,
        "bleeding_ratio": 92.0,
        "avg_needle_depth_pct": 6.8,
        "avg_rebound_pct": 0.8,
        "falling_knives_count": 8,
        "summary": "Piyasa Çöküşü Devam Ediyor"
    }
    mock_market_crash = {
        "BTCUSDT": {"change_pct": -4.5, "rsi": 28, "volume_ratio": 2.2, "cmf": -0.18, "market": "CRYPTO"},
        "ETHUSDT": {"change_pct": -6.2, "rsi": 25, "volume_ratio": 2.5, "cmf": -0.22, "market": "CRYPTO"}
    }
    
    council_res = autonomous_council.convene_regime_council(mock_market_crash, mock_wick_crash)
    consensus = council_res["consensus"]
    
    t1_pass = (
        consensus["final_consensus_regime"] == "PANIC_CRASH" and
        consensus["final_consensus_stance"] == "DEFENSE" and
        consensus["effective_capital_multiplier"] == 0.0
    )
    if t1_pass:
        passed_tests += 1
        print("  ✅ BAŞARILI: Çöküş koklandı, sermaye %100 nakit kalkanıyla korundu (0.0x mult).")
    else:
        print(f"  ❌ HATA: Beklenen PANIC_CRASH / DEFENSE, Alınan: {consensus}")
        findings.append("Test 1: Çöküş rejiminde nakit kilidi tam devreye girmedi.")

    # ── TEST 2: ÇÖKÜŞ ÇIKIŞI & V-TEPKİ (POST_CRASH_REBOUND) ──
    total_tests += 1
    print("\n[TEST 2] ÇÖKÜŞ ÇIKIŞI & V-TEPKİ SENARYOSU:")
    mock_wick_rebound = {
        "is_panic_regime": False,
        "panic_score": 35.0,
        "bleeding_ratio": 55.0,
        "avg_needle_depth_pct": 4.5,
        "avg_rebound_pct": 3.8,  # Güçlü dip tepkisi
        "falling_knives_count": 1,
        "summary": "Dip İğnesi Absorbe Edildi"
    }
    mock_market_rebound = {
        "BTCUSDT": {"change_pct": -1.2, "rsi": 38, "volume_ratio": 1.6, "cmf": 0.04, "market": "CRYPTO"},
        "SOLUSDT": {"change_pct": 2.5, "rsi": 44, "volume_ratio": 1.8, "cmf": 0.06, "market": "CRYPTO"}
    }
    
    council_rebound = autonomous_council.convene_regime_council(mock_market_rebound, mock_wick_rebound)
    c_reb = council_rebound["consensus"]
    
    t2_pass = (
        c_reb["final_consensus_regime"] == "POST_CRASH_REBOUND" and
        c_reb["final_consensus_stance"] in ["WAIT_OR_AMBUSH", "ATTACK"] and
        c_reb["effective_capital_multiplier"] >= 0.5
    )
    if t2_pass:
        passed_tests += 1
        print(f"  ✅ BAŞARILI: Çöküş çıkışı V-Tepkisi tespit edildi! Sermaye {c_reb['effective_capital_multiplier']}x ile pusuya yatırıldı.")
    else:
        print(f"  ❌ HATA: Beklenen POST_CRASH_REBOUND, Alınan: {c_reb}")
        findings.append("Test 2: Çöküş çıkışı V-Tepkisi doğru sınıflandırılamadı.")

    # ── TEST 3: TESTERE / WHIPSAW (CHOPPY_WHIPSAW) ──
    total_tests += 1
    print("\n[TEST 3] TESTERE / WHIPSAW (SAHTE KIRILIM TUZAKLARI) SENARYOSU:")
    mock_wick_chop = {
        "is_panic_regime": False,
        "panic_score": 15.0,
        "bleeding_ratio": 50.0, # Tam %50/%50 denge
        "avg_needle_depth_pct": 1.2,
        "avg_rebound_pct": 0.5,
        "falling_knives_count": 0,
        "summary": "Yatay Testere Piyasası"
    }
    mock_market_chop = {
        "BTCUSDT": {"change_pct": 0.1, "rsi": 49, "volume_ratio": 0.8, "cmf": -0.01, "market": "CRYPTO"}
    }
    
    council_chop = autonomous_council.convene_regime_council(mock_market_chop, mock_wick_chop)
    c_chop = council_chop["consensus"]
    
    t3_pass = (
        c_chop["final_consensus_regime"] == "CHOPPY_WHIPSAW" and
        council_chop["execution_scenario"]["scenario"]["tp_pct"] <= 2.5 and
        council_chop["execution_scenario"]["scenario"]["sl_pct"] <= 1.5
    )
    if t3_pass:
        passed_tests += 1
        print(f"  ✅ BAŞARILI: Testere rejimi saptandı. Dar TP (%{council_chop['execution_scenario']['scenario']['tp_pct']}) ve dar SL (%{council_chop['execution_scenario']['scenario']['sl_pct']}) uygulandı.")
    else:
        print(f"  ❌ HATA: Beklenen CHOPPY_WHIPSAW dar scalp, Alınan: {c_chop}")
        findings.append("Test 3: Testere rejiminde dar scalp parametreleri üretilemedi.")

    # ── TEST 4: TEMİZ ORGANİK BOĞA TRENDİ (TRENDING_BULL) ──
    total_tests += 1
    print("\n[TEST 4] TEMİZ BOĞA TRENDİ SENARYOSU:")
    mock_wick_bull = {
        "is_panic_regime": False,
        "panic_score": 5.0,
        "bleeding_ratio": 20.0, # %80 yeşil tahta
        "avg_needle_depth_pct": 0.5,
        "avg_rebound_pct": 1.2,
        "falling_knives_count": 0,
        "summary": "Boğa Trendi Hakim"
    }
    mock_market_bull = {
        "BTCUSDT": {"change_pct": 3.2, "rsi": 62, "volume_ratio": 1.5, "cmf": 0.14, "market": "CRYPTO"}
    }
    
    council_bull = autonomous_council.convene_regime_council(mock_market_bull, mock_wick_bull)
    c_bull = council_bull["consensus"]
    
    t4_pass = (
        c_bull["final_consensus_regime"] in ["TRENDING_BULL", "MEGA_BULL"] and
        c_bull["final_consensus_stance"] == "ATTACK" and
        c_bull["effective_capital_multiplier"] >= 1.2
    )
    if t4_pass:
        passed_tests += 1
        print(f"  ✅ BAŞARILI: Boğa trendi onaylandı! Sermaye {c_bull['effective_capital_multiplier']}x çarpanıyla atağa geçirildi.")
    else:
        print(f"  ❌ HATA: Beklenen TRENDING_BULL / ATTACK, Alınan: {c_bull}")
        findings.append("Test 4: Boğa trendinde atak duruşu onaylanamadı.")

    # ── TEST 5: ÇATIŞMA VE TIKANIKLIK ÇÖZÜMÜ (CONFLICT RESOLUTION) ──
    total_tests += 1
    print("\n[TEST 5] ÇATIŞMA & TIKANIKLIK ÇÖZÜM TESTİ (ARBITER DEADLOCK CHECK):")
    # Ajan 1 Boğa kokluyor ama Risk Ajanı çöküş kalkanında kalmışsa Hakem ne yapıyor?
    sniffer_fake = {"detected_regime": "TRENDING_BULL", "conviction": 85.0}
    risk_stuck = {"recommended_stance": "DEFENSE", "capital_multiplier": 0.0}
    exec_plan = {"scenario": {"action_plan": "Test plan"}}
    audit_clean = {"erratic_sales_detected": False}
    
    arbitration = autonomous_council.arbiter.arbitrate(sniffer_fake, risk_stuck, exec_plan, audit_clean)
    
    t5_pass = (
        len(arbitration["conflicts_detected"]) > 0 and
        arbitration["effective_capital_multiplier"] > 0.0 and # Hakem tıkanıklığı açtı
        arbitration["final_consensus_stance"] == "WAIT_OR_AMBUSH"
    )
    if t5_pass:
        passed_tests += 1
        print("  ✅ BAŞARILI: Çakışma tespit edildi ve Hakem tarafından esnetilerek 0 kilitlenmeyle çözüldü!")
    else:
        print(f"  ❌ HATA: Hakem çatışmayı çözemedi: {arbitration}")
        findings.append("Test 5: Arbiter çakışma çözme mantığında kilitlenme oluştu.")

    # ── TEST 6: GÖLGE ARENA ALAKASIZ SATIŞ DENETİMİ (ZERO-TOLERANCE) ──
    total_tests += 1
    print("\n[TEST 6] GÖLGE ARENA SIFIR ALAKASIZ SATIŞ DENETİMİ:")
    audit_report = autonomous_council.audit_agent.audit()
    t6_pass = not audit_report["erratic_sales_detected"]
    
    if t6_pass:
        passed_tests += 1
        print(f"  ✅ BAŞARILI: {audit_report['active_positions_count']} aktif işlem incelendi. 0 alakasız satış, 0 giyotin!")
    else:
        print(f"  ⚠️ BULGU: Erken satış izleri: {audit_report['erratic_reasons']}")
        findings.append(f"Test 6: Erken satış tespit edildi: {audit_report['erratic_reasons']}")

    # ── TEST RAPORU ──
    print("\n================================================================================")
    print(f"SONUÇ: {passed_tests} / {total_tests} TEST BAŞARIYLA GEÇTİ (%{passed_tests/total_tests*100:.1f})")
    print("================================================================================")
    
    if findings:
        print("⚠️ BULGULAR VE İYİLEŞTİRME NOKTALARI:")
        for f in findings:
            print(f"  * {f}")
    else:
        print("🎉 TÜM SENARYOLAR, REJİM EYLEM PLANLARI VE AJAN KARARLARI %100 KUSURSUZ ÇALIŞIYOR!")
        
    return passed_tests == total_tests

if __name__ == "__main__":
    success = run_comprehensive_regime_stress_test()
    sys.exit(0 if success else 1)
