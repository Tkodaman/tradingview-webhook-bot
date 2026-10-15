"""Piyasa rejimi canlılığı: istatistik teşhisi, açık pozisyon fiyatının TV göstergelerini silmemesi, Darwin sapma tetikleyicisi
(python tests/test_regime_live.py)"""
import os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"   # yerel .env canlı Postgres'e bağlı; test canlı DB'ye dokunmaz

from services.engine.market_regime_engine import MarketRegimeEngine, REGIME_BULL, REGIME_SIDEWAYS

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


# 1) İstatistikler: girdiler ve RSI kapsamı raporlanır
eng = MarketRegimeEngine()
prices = {
    "BTCUSDT": {"market": "CRYPTO", "change_pct": 1.4, "rsi": 61.0, "cmf": 0.12, "volume_ratio": 1.4},
    "ETHUSDT": {"market": "CRYPTO", "change_pct": 0.9, "rsi": 58.0, "cmf": 0.06, "volume_ratio": 1.3},
    "NEAR_TRY": {"market": "CRYPTO", "change_pct": 0.0},          # TV göstergesi yok
}
res = eng.compute_regime(prices)
st = eng.last_stats["CRYPTO"]
ok("kripto BULL'a döner (RSI/CMF/değişim ortalaması)", res["CRYPTO"] == REGIME_BULL, res)
ok("RSI kapsamı 2/3", st["rsi_coverage"] == 0.67 and st["n"] == 3, st)
ok("girdi ortalamaları saklanır", st["avg_rsi"] is not None and st["avg_cmf"] is not None, st)
ok("boş piyasa SIDEWAYS ve n=0", eng.last_stats["BIST"] == {"n": 0} and res["BIST"] == REGIME_SIDEWAYS)

# 2) Açık pozisyon fiyat güncellemesi: TV alanlarını silmez (kod incelemesi: kaydın üzerine yazılmaz, update edilir)
src = open(os.path.join(ROOT, "services", "market_feed", "live_stream.py"), encoding="utf-8").read()
ok("pozisyon fiyatı kaydı yeniden yazmıyor", 'rec = dict(self.market_prices.get(pos.symbol) or {})' in src)
ok("eski tam-yazım kaldırıldı", '"change_pct": 0.0,\n                                    "high": p_val' not in src)

# 3) Darwin sapma tetikleyicisi: kod, sapma + 10 dk koşulunu içerir
dsrc = open(os.path.join(ROOT, "services", "engine", "darwin_evolution_engine.py"), encoding="utf-8").read()
ok("sapma koşulu 10 dk tabanı içerir", "regime_drift = bool(live_crypto and snap and live_crypto != snap and time_elapsed >= 600)" in dsrc)
ok("sentez kripto rejim anlık görüntüsünü saklar", 'self.state["crypto_regime_snapshot"] = crypto_regime' in dsrc)

# 4) None taşıyan TV alanları (anahtar var, değer yok) rejimi DÜŞÜRMEZ (eskiden endpoint 'error' döndürüp panel donuyordu)
eng2 = MarketRegimeEngine()
res2 = eng2.compute_regime({
    "BTCUSDT": {"market": "CRYPTO", "change_pct": 1.2, "rsi": 60.0, "cmf": 0.1, "volume_ratio": None},
    "ETHUSDT": {"market": "CRYPTO", "change_pct": 0.8, "rsi": None, "cmf": None, "volume_ratio": 1.2},
})
ok("None alanlar hata vermez ve rejim döner", res2["CRYPTO"] in ("MEGA_BULL", "BULL", "SIDEWAYS", "POST_CRASH_REBOUND", "BEAR", "CRASH"), res2)
ok("RSI kapsamı None'ları saymaz", eng2.last_stats["CRYPTO"]["rsi_coverage"] == 0.5, eng2.last_stats["CRYPTO"])

print(f"\n{n} kontrol geçti.")
