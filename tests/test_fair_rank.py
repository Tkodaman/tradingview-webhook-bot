"""Dinamik hedef liste (muazzam fırsat) adil yarış testleri (düz assert): python tests/test_fair_rank.py"""
import asyncio, logging, os, sys, tempfile, time, types
from unittest.mock import MagicMock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
lg = types.ModuleType("core.logger"); lg.logger = logging.getLogger("t"); sys.modules["core.logger"] = lg

from services.engine import fair_rank as FR, rank_bridge as RB, darwin_arena_rotation as R
# Ortamdan bağımsız: sunucudaki öğrenilmiş parametreler (data/learned_params: accel_scale, cont_slack) eşikleri değiştirip
# testi kırıyordu (4 Ara deploy geri dönüşü). Test varsayılanlarla koşar; dosya sonunda geri alınır.
from services.engine import learned_params as _LP  # noqa: E402
_LP_LOAD = _LP._load
_LP._load = lambda: {}

PASS = 0
def ok(name, cond, extra=""):
    global PASS
    assert cond, f"FAIL: {name} {extra}"
    PASS += 1
    print(f"  ✓ {name}")

def it(sym, tier, ck, rk=None, **kw):
    d = {"symbol": sym, "tier": tier, "confidence_score": ck, "decision_gate": "ALLOW_ENTRY", "momentum_phase": "ACCUMULATION"}
    if rk is not None: d["rank_key"] = rk
    d.update(kw); return d

print("— S1 veri-bloklu varlık podyum 1.si olamaz")
ok("gate_tier blok", FR.gate_tier(4, "DATA_BLOCKED") == -1)
ok("gate_tier normal", FR.gate_tier(4, "ALLOW_ENTRY") == 4)
items = [it("BLK", FR.gate_tier(4, "DATA_BLOCKED"), 0.0, 0.0, decision_gate="DATA_BLOCKED"), it("OK", 1, 40.0, 40.0, momentum_phase="NEUTRAL")]
items.sort(key=FR.sort_key, reverse=True)
ok("bloklu en sonda", items[-1]["symbol"] == "BLK")

print("— S2 95 tavanında eşitlik: gerçek lider kazanır")
a = it("A", 4, 95.0, 101.0, momentum_phase="COILED_SPRING"); b = it("B", 4, 95.0, 118.0, momentum_phase="COILED_SPRING")
ok("rank_key lideri öne", sorted([a, b], key=FR.sort_key, reverse=True)[0]["symbol"] == "B")
ok("rank_key yoksa eski davranış", sorted([it("X", 2, 50), it("Y", 2, 60)], key=FR.sort_key, reverse=True)[0]["symbol"] == "Y")
ok("histerezis yalnız tier2", FR.sort_key(it("H", 3, 50, 50), prev_rank=1)[1] == 50 and FR.sort_key(it("H", 2, 50, 50), prev_rank=1)[1] == 52.5)
ok("histerezis iğne varken yok", FR.sort_key(it("H", 2, 50, 50, peak_drawdown_pct=2.5), prev_rank=1)[1] == 50)
ok("histerezis eşik: +2.5 < 3 fark liderliği devretmez ama 3+ fark devreder",
   sorted([it("P", 2, 50, 50), it("Q", 2, 52, 52)], key=lambda i: FR.sort_key(i, 1 if i["symbol"] == "P" else 999), reverse=True)[0]["symbol"] == "P"
   and sorted([it("P", 2, 50, 50), it("Q", 2, 53, 53)], key=lambda i: FR.sort_key(i, 1 if i["symbol"] == "P" else 999), reverse=True)[0]["symbol"] == "Q")

print("— S3 podyum yalnız uygun adaylar (geç kalınmış doldurma yok)")
lst = [it("LATE", 1, 90, 90, momentum_phase="LATE_MOMENTUM"), it("V", 4, 80, 105, momentum_phase="COILED_SPRING"),
       it("BLK", 4, 0, 0, decision_gate="DATA_BLOCKED"), it("AC", 2, 60, 60), it("WAIT", 1, 70, 70, momentum_phase="NEUTRAL")]
pod = FR.podium(lst, 4)
ok("yalnız 2 uygun", [p["symbol"] for p in pod] == ["V", "AC"])
ok("n sınırı", len(FR.podium([it(f"S{i}", 3, 60, 60) for i in range(9)], 4)) == 4)

print("— S4/S5 RSI dilimi adaleti")
ok("eksik RSI nötr, ideal değil", FR.rsi_raw_value(50.0, has_rsi=False) == 0.40 and FR.rsi_raw_value(50.0) == 1.0)
ok("spring dip tabanı 0.80", FR.spring_floor(FR.rsi_raw_value(42), 42, True) == 0.80)
ok("spring değilse taban yok", FR.spring_floor(FR.rsi_raw_value(42), 42, False) == 0.40)
ok("spring tabanı RSI<40/≥46'da etkisiz", FR.spring_floor(0.05, 30, True) == 0.05 and FR.spring_floor(1.0, 50, True) == 1.0)
ok("RSI eksikse spring tabanı yok", FR.spring_floor(0.40, 42, True, has_rsi=False) == 0.40)
ok("şişkin RSI hâlâ 0", FR.rsi_raw_value(80) == 0.0)

print("— S6 Darwin bonusu sınırlı ve FOMO tavanını delmez")
ok("bonus sınır +5", FR.clamp_darwin_boost(20) == 5.0 and FR.clamp_darwin_boost(-30) == -8.0)
ok("tavan: chg>15 -> 35", FR.apply_fomo_caps(60 + FR.clamp_darwin_boost(9), 16.0) == 35.0)
ok("tavan: chg>8 -> 50", FR.apply_fomo_caps(90, 9.0) == 50.0 and FR.apply_fomo_caps(90, 2.0) == 90)

print("— S7 rank köprüsü")
RB.clear()
ok("boş köprü taze değil", not RB.is_fresh() and RB.get_row("A") is None)
RB.publish([{"symbol": "aaa", "tier": 4, "podium_eligible": True, "rank_key": 101.0}], now=1000.0)
ok("taze satır (büyük/küçük harf)", RB.get_row("AAA", now=1050.0)["tier"] == 4)
ok("bayat köprü None", RB.get_row("AAA", now=1000.0 + 500) is None)
RB.clear()

print("— S8 arena: köprü varken tek kaynak, yükselmişi ödüllendirmez")
def mk(sym, market, price=100.0, **kw):
    d = {"symbol": sym, "market": market, "price": price, "change_pct": 0.5, "is_open": True, "confidence": 60.0,
         "volume_ratio": 1.0, "xray_ratio": 1.0, "cmf": 0.0, "rsi_mtf": 55.0, "high": price * 1.02, "low": price * 0.98}
    d.update(kw); return d
a = R.DarwinArenaRotation(data_dir=tempfile.mkdtemp())
a.market_open_fn = lambda s, g: True
a.macro_level_fn = lambda: 0
ticks = {"RISEN": mk("RISEN", "CRYPTO", change_pct=7.0), "SPRING": mk("SPRING", "CRYPTO", change_pct=0.2),
         "MISSILE": mk("MISSILE", "CRYPTO", change_pct=0.9), "LATE": mk("LATE", "CRYPTO", change_pct=4.0),
         "NOTINROUTER": mk("NOTINROUTER", "CRYPTO", change_pct=0.1)}
now = time.time()
for t in ticks.values(): t["last_updated_ts"] = now
base = {"decision_gate": "ALLOW_ENTRY", "runway_pct": 6.0}
RB.publish([
    {"symbol": "RISEN", "tier": 1, "podium_eligible": False, "rank_key": 80, "confidence_score": 80, **base},
    {"symbol": "LATE", "tier": 1, "podium_eligible": False, "rank_key": 70, "confidence_score": 70, **base},
    {"symbol": "SPRING", "tier": 4, "podium_eligible": True, "rank_key": 85, "confidence_score": 85, **base},
    {"symbol": "MISSILE", "tier": 3, "podium_eligible": True, "rank_key": 99, "confidence_score": 95, **base},
])
rk = a.rank_assets(ticks)["CRYPTO"]
syms = [r["symbol"] for r in rk]
ok("yükselmiş/geç kalınmış elenir", "RISEN" not in syms and "LATE" not in syms, str(syms))
ok("tier kapısı: VCP(4) > FÜZE(3) skor düşük olsa da", syms[:2] == ["SPRING", "MISSILE"], str(syms))
ok("köprüde olmayan varlık eski yolla (tier 2) listelenir", "NOTINROUTER" in syms)
ok("kaynak etiketi", {r["symbol"]: r["source"] for r in rk}["SPRING"] == "ROUTER")
ok("TP hedefi runway'den", a.compute_levels(rk[0]["tick"], "CRYPTO")["tp_pct"] >= 5.0)
# momentum ödülü yok: aynı anahtar, farklı change -> aynı skor
RB.publish([{"symbol": "S1", "tier": 2, "podium_eligible": True, "rank_key": 60, **base}, {"symbol": "S2", "tier": 2, "podium_eligible": True, "rank_key": 60, **base}])
t2 = {"S1": mk("S1", "CRYPTO", change_pct=0.0), "S2": mk("S2", "CRYPTO", change_pct=1.7)}
for t in t2.values(): t["last_updated_ts"] = now
r2 = {r["symbol"]: r["score"] for r in a.rank_assets(t2)["CRYPTO"]}
ok("aynı router skoru -> aynı arena skoru", abs(r2["S1"] - r2["S2"]) < 1e-9, str(r2))
RB.clear()
r3 = a.rank_assets({"SPRING": ticks["SPRING"]})["CRYPTO"]
ok("köprü bayatken yedek yol çalışır (yükselmemiş aday, kaynak ARENA)", len(r3) == 1 and r3[0]["source"] == "ARENA")
r3b = a.rank_assets({"RISEN": ticks["RISEN"]})["CRYPTO"]
ok("köprü bayatken YÜKSELMİŞ (%7) varlık yedek yolda da seçilmez (gece ZK/DUSK/PYTH hatası)", r3b == [])

print(f"\nTAMAM: {PASS} kontrol geçti")

print("— S9 toksik filtre alt-string hatası")
T = FR.is_toxic_crypto_symbol
ok("BBBUSDT meşru", not T("BBBUSDT") and not T("BBBUSDT", "CRYPTO"))
ok("REACTUSDT meşru (ACT alt-string)", not T("REACTUSDT", "CRYPTO"))
ok("ADAUSDT/FETUSDT meşru", not T("ADAUSDT") and not T("FETUSDT"))
ok("NASDAQ 'CAT' filtreye girmez", not T("CAT", "NASDAQ") and not T("CAT"))
ok("BIST sembolü girmez", not T("TTKOM.IS", "BIST"))
ok("meme/stable hâlâ elenir", all(T(x, "CRYPTO") for x in ("DOGEUSDT", "PEPEUSDT", "1000PEPEUSDT", "BABYDOGEUSDT", "USDCUSDT", "CATUSDT", "SPXUSDT", "DAIUSDT", "WIFUSDT", "TRUMPUSDT", "FDUSDUSDT")))
ok("öneksiz kripto kodu sonekten tanınır", T("PEPEUSDT") and T("BINANCE:DOGEUSDT"))

print("— S10 Eklenti-1: Darwin -> öğrenme dosyası (router okuyucusu ile uyumlu)")
import json
a2 = R.DarwinArenaRotation(data_dir=tempfile.mkdtemp())
T0 = 1_800_000_000.0
def cp(sym, win, alpha, net=1.0, ts=T0 - 600):
    return {"symbol": sym, "group": "CRYPTO", "win": win, "alpha_pct": alpha, "net_pct": net, "learn": True, "closed_ts": ts}
a2.evidence_gate = False        # yazım mekanizması testi (kanıt kapısı test_arena_rotation'da sınanır)
a2.closed_picks = [cp("WINUSDT", True, 1.2) for _ in range(5)] + [cp("LOSEUSDT", False, -1.5, -1.0) for _ in range(4)] \
    + [cp("FEWUSDT", True, 2.0) for _ in range(2)] + [cp("OLDUSDT", True, 2.0, ts=T0 - 9 * 3600) for _ in range(5)] \
    + [cp("MIXUSDT", True, 1.0), cp("MIXUSDT", False, -1.0), cp("MIXUSDT", False, -1.0)]
ok("yazıldı", a2._export_learned_weights(T0))
doc = json.load(open(a2.weights_file))
ok("kazanan +2..+4", 2.0 <= doc["proven_winners"]["WINUSDT"]["score_bonus"] <= 4.0)
ok("kaybeden -3..-6", -6.0 <= doc["penalized_symbols"]["LOSEUSDT"]["score_penalty"] <= -3.0)
ok("az örnek/eski/karışık yazılmaz", all(k not in doc["proven_winners"] and k not in doc["penalized_symbols"] for k in ("FEWUSDT", "OLDUSDT", "MIXUSDT")))
ok("süreli (expires_at)", doc["proven_winners"]["WINUSDT"]["expires_at"] > T0)
ok("kısma: 10 dk içinde tekrar yazılmaz", not a2._export_learned_weights(T0 + 60))
ok("kısma sonrası yazılır", a2._export_learned_weights(T0 + 700))

print("— S11 Eklenti-2/3: canlı adalet denetimi + sıra oynaklığı")
RB.clear()
def row(sym, rk, elig=True, mkt="CRYPTO", conf=60.0, gate="ALLOW_ENTRY", late=False):
    return {"symbol": sym, "market": mkt, "rank_index": rk, "podium_eligible": elig, "confidence_score": conf,
            "decision_gate": gate, "is_late_fomo": late, "tier": 4 if elig else 1}
RB.publish([row("A", 1), row("B", 2), row("C", 3), row("D", 4), row("E", 5, False, late=True), row("F", 6, False, conf=95.0, gate="DATA_BLOCKED")])
RB.publish([row("A", 1), row("B", 2), row("C", 3), row("X", 4), row("D", 5)])     # D->X: 1 değişim / birleşim 5
sn = RB.snapshot()
ok("ilk-4 podyum-uygun", sn["top4"]["CRYPTO"] == ["A", "B", "C", "X"])
ok("oynaklık ölçülür (1-3/5=0.4)", abs(sn["churn_avg"]["CRYPTO"] - 0.4) < 1e-6, str(sn["churn_avg"]))
RB.publish([row("A", 1), row("B", 2), row("C", 3), row("X", 4)])
ok("kararlı podyum oynaklığı düşürür", RB.snapshot()["churn_avg"]["CRYPTO"] < 0.4)
sn = RB.snapshot()
c = sn["markets"]["CRYPTO"]
ok("sayaçlar", c["total"] == 4 and c["eligible"] == 4)
RB.publish([row("A", 1, conf=95.0), row("B", 2, conf=95.0), row("E", 3, False, late=True), row("F", 4, False, gate="DATA_BLOCKED")])
c = RB.snapshot()["markets"]["CRYPTO"]
ok("95 eşitliği/geç/bloklu sayılır", c["clamp_ties"] == 2 and c["late"] == 1 and c["blocked"] == 1)
RB.clear()
print(f"\nTAMAM (güncel): {PASS} kontrol geçti")


# ── DEVAM MOMENTUMU (yükselmiş ama bitmemiş) ──
_base = dict(chg_pct=3.4, rsi=59.3, peak_drawdown_pct=0.4, pos_in_candle=0.8, runway_pct=6.0, vol_ratio=1.8, cmf=0.06, xray_ratio=1.66,
             is_green_candle=True, is_trap=False, tape_block=False, accel_wide=False)
assert FR.is_continuation(**_base), "METIS benzeri: yükselmiş, akış baskın, yol açık -> DEVAM"
for k, v in dict(peak_drawdown_pct=1.5, rsi=72.2, chg_pct=13.7, runway_pct=1.8, is_trap=True, tape_block=True, accel_wide=True, pos_in_candle=0.99).items():
    assert not FR.is_continuation(**{**_base, k: v}), f"{k}={v} DEVAM sayılmamalı"
assert not FR.is_continuation(**{**_base, "xray_ratio": 1.0, "cmf": 0.0}), "akış kanıtı yok -> DEVAM değil"
assert FR.accel_reasons(None, 6.0, None, "CRYPTO", scale=FR.cont_limits(0.5)["accel_scale"]) == [] and FR.accel_reasons(None, 9.0, None, "CRYPTO", scale=FR.cont_limits(0.5)["accel_scale"])
print("TAMAM: DEVAM kontrolleri geçti")
_LP._load = _LP_LOAD
