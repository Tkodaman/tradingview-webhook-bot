"""Toksik karantina: '24 saat kilit' gerçekten 24 saat sürer (python tests/test_toxic_quarantine.py)"""
import os, sys
from datetime import datetime, timedelta
from types import SimpleNamespace as NS
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
# CANLI VERİTABANI YALITIMI: yerel .env uzak Postgres'e bağlı; bu test botun modüllerini içe aktarır (yükleme/kayıt).
# Testler canlı DB'ye ASLA yazmamalı (2026-10-15: test_honest_orders canlı trade_history'ye sahte satır yazmıştı).
os.environ["USE_POSTGRES"] = "false"

from services.engine import experience_memory_engine as EM

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


def ts(hours_ago):
    return (datetime.now() - timedelta(hours=hours_ago)).strftime("%Y-%m-%d %H:%M:%S")   # record_completed_trade ile aynı biçim (yerel, naive)


def engine(history, block_syms=()):
    e = EM.ExperienceMemoryEngine.__new__(EM.ExperienceMemoryEngine)
    e.trade_history = [NS(symbol=s, is_win=w, timestamp=t) for s, w, t in history]
    e.learned_rules = [{"cluster_key": f"TOXIC_ASSET_{s}", "type": "BLOCK", "insight": f"[{s}] karantina"} for s in block_syms]
    e.dynamic_clusters = {}
    return e


def verdict(e, sym):
    return e.evaluate_signal_against_memory(sym, "BUY", {"rsi": 50, "volume_ratio": 1.0, "atr_pct": 1.0}, "NÖTR")


# varlık-özgü TOXIC_ASSET kuralı (eskiden süresiz)
e = engine([("SOLUSDT", False, ts(30)), ("SOLUSDT", False, ts(31)), ("SOLUSDT", False, ts(32))], block_syms=["SOLUSDT"])
ok("son zarar 30 sa önce: varlık kilidi DÜŞER (eskiden kalıcıydı)", verdict(e, "SOLUSDT")["is_safe"] is True, str(verdict(e, "SOLUSDT")))
e = engine([("SOLUSDT", False, ts(5)), ("SOLUSDT", False, ts(6))], block_syms=["SOLUSDT"])
ok("son zarar 5 sa önce: kilit sürer", verdict(e, "SOLUSDT")["is_safe"] is False)
ok("hiç zarar kaydı yok: kilit uygulanmaz", EM.ExperienceMemoryEngine._last_loss_age_s(engine([]), "X") == float("inf"))

# ardışık stop kuralı (24 sa) ve intikam yasağı (6 sa) yerel saatle
e = engine([("ETHUSDT", False, ts(23)), ("ETHUSDT", False, ts(24))])
ok("2 ardışık stop, 23 sa önce: 24 sa karantina sürer", verdict(e, "ETHUSDT")["is_safe"] is False)
e = engine([("ETHUSDT", False, ts(22.5)), ("ETHUSDT", False, ts(23))])
r = verdict(e, "ETHUSDT")
ok("kalan süre yerel saatle doğru (~1.5 sa; eskiden UTC sunucuda 3 sa eksik)", "1.5" in r.get("reason", "") or "1.4" in r.get("reason", ""), r.get("reason"))
e = engine([("ETHUSDT", False, ts(25)), ("ETHUSDT", False, ts(26))])
ok("2 ardışık stop, 25 sa önce: karantina biter", verdict(e, "ETHUSDT")["is_safe"] is True)
e = engine([("BTCUSDT", True, ts(1)), ("BTCUSDT", False, ts(2))])
ok("son işlem kazanç: kilit yok", verdict(e, "BTCUSDT")["is_safe"] is True)

print(f"\nTAMAM: {n} kontrol geçti")
