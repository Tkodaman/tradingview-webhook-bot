import json
import time
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
sys.stdout.reconfigure(encoding='utf-8')

KNOWLEDGE_FILE = BASE_DIR / "data" / "darwin_cumulative_knowledge.json"
GENETICS_FILE = BASE_DIR / "data" / "darwin_genetics.json"

# Load knowledge
knowledge = []
if KNOWLEDGE_FILE.exists():
    try:
        with open(KNOWLEDGE_FILE, "r", encoding="utf-8") as f:
            knowledge = json.load(f) or []
    except Exception:
        knowledge = []

# Clean any TESTUSDT
knowledge = [k for k in knowledge if k.get("symbol") != "TESTUSDT"]

# Add STX 10-day VCP Coiling & Breakout Master Archetype
stx_case = {
    "case_id": "ARCHETYPE-STX-10D-VCP-EXPLOSION",
    "symbol": "STXUSDT",
    "market_group": "CRYPTO",
    "pattern_name": "💎 10 GÜNLÜK VCP SIKIŞMASI & İMPULSİF PATLAMA ŞABLONU (VCP COILING PREDATOR)",
    "entry_price": 0.4005,
    "peak_price": 0.4456,
    "pnl_pct": 11.26,
    "is_win": True,
    "market_regime": "POST_CRASH_REBOUND",
    "compression_phase": {
        "duration_days": 10,
        "date_range": "2026-10-02 - 2026-10-11",
        "compression_box": "0.3509 $ - 0.4144 $",
        "avg_daily_range_pct": 9.00,
        "tightest_squeeze_day": "2026-10-06 (Aralık: %4.06)",
        "volume_contraction": "24.9M'den 3.7M'ye (%85 hacim kuruması)",
        "ema_knots": "EMA9, EMA21, EMA50'nin $0.385 civarında düğümlenmesi"
    },
    "breakout_phase": {
        "date": "2026-10-12",
        "spring_liquidity_sweep_low": 0.3779,
        "breakout_high": 0.4456,
        "daily_expansion_range_pct": 17.91,
        "volume_explosion_ratio": 1.56,
        "btcturk_try_peak": 21.78
    },
    "mathematical_targets": {
        "tp1_target": 0.4410,
        "tp1_realized_price": 0.4456,
        "tp1_status": "MİLİMETRİK VURULDU (HIT 100%)",
        "tp2_target": 0.4570,
        "tp2_status": "YOLDA / İZLİYOR",
        "fib_ratios": "TP1=Fib 1.272 (0.4393), TP2=Fib 1.618 (0.4560)"
    },
    "darwinian_takeaways": [
        "10 GÜNLÜK SIKIŞMA FORMÜLÜ: Günlük dalgalanma aralığı %8'in altına indiğinde ve hacim %70+ kuruduğunda patlama potansiyeli %85'tir.",
        "SON SİLKELEME İĞNESİ (SPRING WICK): Patlama sabahı $0.3779'a atılan iğne zayıf ellerin stoplarını patlattı; iğne absorbe edildiği anda tetiğe basılmalıdır.",
        "FİBONACCİ 1.272 HASSASİYETİ: Daralma kutusundan taşan ilk dalga milimetrik olarak Fib 1.272 seviyesine ($0.441 / 21.78 TL) vurur ve ilk kâr burada alınmalıdır.",
        "RUNNER KORUMASI: TP1 alındıktan sonra stop seviyesi kırılım tavanına ($0.4140) çekilerek TP2 sıfır riskle beklenir."
    ],
    "timestamp": "2026-10-12 23:12:00 UTC",
    "recorded_at_epoch": time.time()
}

knowledge.append(stx_case)
with open(KNOWLEDGE_FILE, "w", encoding="utf-8") as f:
    json.dump(knowledge, f, indent=2, ensure_ascii=False)

# Update genetics
genetics = {}
if GENETICS_FILE.exists():
    try:
        with open(GENETICS_FILE, "r", encoding="utf-8") as f:
            genetics = json.load(f) or {}
    except Exception:
        genetics = {}

genetics["vcp_coiling_detector_active"] = True
genetics["vcp_compression_days_threshold"] = 7
genetics["vcp_volatility_squeeze_threshold_pct"] = 8.5
genetics["vcp_volume_dryup_threshold"] = 0.65
genetics["vcp_fib_tp1_mult"] = 1.272
genetics["vcp_fib_tp2_mult"] = 1.618
genetics["last_archetype_added"] = "STX_10D_VCP_EXPLOSION"
genetics["last_archetype_timestamp"] = time.time()

with open(GENETICS_FILE, "w", encoding="utf-8") as f:
    json.dump(genetics, f, indent=2, ensure_ascii=False)

print("✅ STX 10 GÜNLÜK VCP SIKIŞMASI & PATLAMA ŞABLONU DARWİNİZM HAFIZASINA VE GENLERİNE MÜHÜRLENDİ!")
