"""AI güven ekseni: ham skor % diye yazılmaz, eksen 0-100 yüzdelik sıra (python tests/test_confidence_scatter.py)"""
import os, sys
from types import SimpleNamespace as NS
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

from services.engine import experience_memory_engine as M

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


ok("yüzdelik sıra uçlar 0/100", M._pct_ranks([5.0, 30.0, 70.0]) == [0.0, 50.0, 100.0])
ok("eşitlerde ortalama sıra", M._pct_ranks([1.0, 1.0, 2.0]) == [25.0, 25.0, 100.0])
ok("tek örnek 50", M._pct_ranks([9.0]) == [50.0])
legacy = NS(action="VIRTUAL_BUY", ai_confidence=437.5, ai_score_raw=None, symbol="X", pnl_pct=1.0)
ok("eski sanal kayıt x12.5 geri çevrilir (437.5 -> 35)", M._score_of(legacy) == ("SANAL", 35.0))
ok("yeni sanal kayıt ham skoru kullanır", M._score_of(NS(action="VIRTUAL_BUY", ai_confidence=None, ai_score_raw=42.0)) == ("SANAL", 42.0))
ok("gerçek kayıt güven %", M._score_of(NS(action="BUY", ai_confidence=90.0, ai_score_raw=None)) == ("GERÇEK", 90.0))
ok("güven kaydı yoksa nokta UYDURULMAZ", M._score_of(NS(action="BUY", ai_confidence=None, ai_score_raw=None)) is None)

trades = [NS(action="VIRTUAL_BUY", ai_confidence=c, ai_score_raw=None, symbol=f"V{i}", pnl_pct=p)
          for i, (c, p) in enumerate([(64.5, -2.3), (437.7, 1.8), (880.1, 2.4)])]
trades += [NS(action="BUY", ai_confidence=c, ai_score_raw=None, symbol=f"R{i}", pnl_pct=0.5) for i, c in enumerate([90.0, 100.0])]
trades += [NS(action="BUY", ai_confidence=None, ai_score_raw=None, symbol="NONE", pnl_pct=3.0)]
pts = M.confidence_scatter(trades)
ok("tüm x değerleri 0-100 içinde (eskiden %880)", all(0.0 <= p["x"] <= 100.0 for p in pts), [p["x"] for p in pts])
ok("güvensiz işlem çizilmez", len(pts) == 5 and not any(p["symbol"] == "NONE" for p in pts))
ok("kaynaklar ayrı sıralanır", [p["x"] for p in pts if p["src"] == "SANAL"] == [0.0, 50.0, 100.0]
   and [p["x"] for p in pts if p["src"] == "GERÇEK"] == [0.0, 100.0])
ok("ipucu ham değeri ve sırayı yazar", "ham skor 70.4" in pts[2]["tooltip"] and "sıra %100" in pts[2]["tooltip"], pts[2]["tooltip"])

e = M.experience_memory_engine
before = len(e.trade_history)
e.save_memory = lambda *a, **k: None
t = e.record_completed_trade("TESTV", "VIRTUAL_BUY", 1.0, 1.02, 2.0, "VIRTUAL_PAPER", {"rsi": 50}, 5, "VIRTUAL_TARGET_HIT", ai_score_raw=31.5)
ok("kayıt ham skoru ayrı alanda tutar, güven % uydurulmaz", t.ai_score_raw == 31.5 and t.ai_confidence is None)
e.trade_history[:] = e.trade_history[:before]
print(f"\n{n} kontrol geçti.")
