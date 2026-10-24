"""Kaynak defteri: kaynak ayrımı, kısmi birleştirme, gruplar karışmaz, hüküm kuralı (python tests/test_source_ledger.py)"""
import json, os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"
from types import SimpleNamespace as NS

from services.engine import source_ledger as S

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


man = NS(id="POS-LAUSDT-1", source="MANUEL", tr_live=False, is_paper=True, market="CRYPTO",
         entry_ctx={"regime": "PANIC_CRASH", "rank": 2, "tier": 2})
oto = NS(id="POS-REZUSDT-2", source="OTONOM", tr_live=False, is_paper=True, market="CRYPTO", entry_ctx={"regime": "PANIC_CRASH", "rank": 15})
ok("kaynak: MANUEL", S.source_of(man) == "MANUEL")
ok("kaynak: OTONOM", S.source_of(oto) == "OTONOM")
ok("kaynak: gerçek TR ayrı", S.source_of(NS(id="X", source="OTONOM", tr_live=True)) == "OTONOM_TR")
ok("kaynak: SHADOW pozisyonu ayrı", S.source_of(NS(id="SHADOW-1", source="OTONOM", tr_live=False)) == "GÖLGE_POZ")

tmp = tempfile.mkdtemp()
log = os.path.join(tmp, "closes.jsonl")
tl1 = {"pos_id": "POS-LAUSDT-1", "symbol": "LAUSDT", "market": "CRYPTO", "entry_price": 1.0, "exit_price": 1.08, "quantity": 50,
       "net_pnl": 4.0, "reason": "PARTIAL_TP_LOCK"}
tl2 = dict(tl1, exit_price=1.10, net_pnl=5.0, reason="CLOSED_TRAILING")
tl3 = {"pos_id": "POS-REZUSDT-2", "symbol": "REZUSDT", "market": "CRYPTO", "entry_price": 1.0, "exit_price": 0.98, "quantity": 100,
       "net_pnl": -2.0, "reason": "CLOSED_SL"}
for p, t in ((man, tl1), (man, tl2), (oto, tl3)):
    S.record_close(p, t, path=log)
ok("trade_log'a kaynak yazılır", tl1["source"] == "MANUEL" and tl3["source"] == "OTONOM")
rows = S._read_jsonl(log)
ok("salt-ekleme: 3 satır", len(rows) == 3)
ok("giriş bağlamı kayıtta (girişte yazılan, sonradan uydurulmaz)", rows[0]["entry"]["rank"] == 2 and rows[0]["partial"] is True)
merged = {r["pos_id"]: r for r in S.merge_positions(rows)}
ok("kısmi kapanışlar pozisyonda birleşir: (4+5)/(50+50) = %9", merged["POS-LAUSDT-1"]["net_pct"] == 9.0 and merged["POS-LAUSDT-1"]["legs"] == 2,
   merged["POS-LAUSDT-1"])
bad = NS(id="P", source="OTONOM", tr_live=False)
ok("bozuk trade_log ticaret hattını kırmaz", S.record_close(bad, {"entry_price": None}, path=log) is not None)

arena = os.path.join(tmp, "arena.jsonl")
with open(arena, "w", encoding="utf-8") as fh:
    for i in range(3):
        fh.write(json.dumps({"symbol": f"S{i}", "group": "NASDAQ", "net_pct": -0.5, "closed_ts": 1792800000 + i,
                             "council": {"regime": "MEGA_BULL"}, "rank": 1, "tier": 1}) + "\n")
rep = S.report(path=log, arena_path=arena)
g = rep["gruplar"]
ok("üç grup ayrı: MANUEL, OTONOM, GÖLGE_PODYUM", {"MANUEL", "OTONOM", "GÖLGE_PODYUM"} <= set(g), list(g))
ok("MANUEL yalnız kendi pozisyonu", g["MANUEL"]["toplam"]["n"] == 1 and g["MANUEL"]["toplam"]["mean_net"] == 9.0)
ok("GÖLGE arenadan, rejim x pazar kırılımı", "MEGA_BULL|NASDAQ" in g["GÖLGE_PODYUM"]["rejim_x_pazar"])
ok("giriş sırası kovası: manuel 1-3, otonom 11-30", "1-3" in g["MANUEL"]["giriş_sırası"] and "11-30" in g["OTONOM"]["giriş_sırası"])
ok("az örnek: YETERSİZ (uydurma kesinlik yok)", g["MANUEL"]["toplam"]["verdict"] == "YETERSİZ")

big = [{"symbol": f"A{i}", "ts": 1792800000 + (i % 4) * 86400, "net_pct": 1.0 + (i % 3) * 0.1, "source": "OTONOM"} for i in range(40)]
st = S.stats(big, trials=1)
ok("40 küme, 4 gün, tutarlı pozitif: KANIT+", st["verdict"] == "KANIT+" and st["clusters"] == 40, st)
st2 = S.stats(big[:20], trials=1)
ok("n<30 küme: YETERSİZ", st2["verdict"] == "YETERSİZ")

# ── Kelly yalnız botun kendi işlemleri ──
ok("is_autonomous: MANUEL ve gölge dışarıda, OTONOM/TR/bilinmeyen içeride",
   not S.is_autonomous({"source": "MANUEL"}) and not S.is_autonomous({"is_shadow": True}) and not S.is_autonomous({"source": "GÖLGE_POZ"})
   and S.is_autonomous({"source": "OTONOM"}) and S.is_autonomous({"source": "OTONOM_TR"}) and S.is_autonomous({}))
hist = [{"pos_id": "POS-LAUSDT-1", "net_pnl": 1.0}, {"pos_id": "POS-REZUSDT-2", "net_pnl": -1.0}, {"pos_id": "ESKI-9", "net_pnl": 2.0}]
S.enrich_history(hist, path=log)
ok("restart: DB satırına kaynak ve pazar defterden geri dolar", hist[0]["source"] == "MANUEL" and hist[1]["source"] == "OTONOM"
   and hist[0]["market"] == "CRYPTO", hist)
ok("defterde olmayan eski satıra kaynak uydurulmaz", "source" not in hist[2])

from services.engine.kelly_criterion import KellyCriterionEngine
K = KellyCriterionEngine()
manual_losses = [{"symbol": f"M{i}", "net_pnl": -3.0, "source": "MANUEL"} for i in range(3)]
auto = [{"symbol": f"A{i}", "net_pnl": (2.0 if i % 2 == 0 else -1.0), "source": "OTONOM"} for i in range(8)]
ok("admin'in 3 manuel kaybı botun ADL kesicisini tetiklemez", K.calculate_multiplier(manual_losses + auto) == K.calculate_multiplier(auto) != 0.25)
ok("yalnız manuel işlem varsa Kelly nötr (veri yok)", K.calculate_multiplier(manual_losses * 3) == 1.0)

import services.order_router as OR
_orig = getattr(OR.live_trade_manager, "trade_history", None)
OR.live_trade_manager.trade_history = [{"market": "NASDAQ", "net_pnl": -5, "source": "MANUEL"}, {"market": "NASDAQ", "net_pnl": 1, "source": "OTONOM"},
                                       {"market": "NASDAQ", "net_pnl": 1, "is_shadow": True}]
try:
    kt = OR._kelly_trades("NASDAQ")
finally:
    OR.live_trade_manager.trade_history = _orig
ok("order_router Kelly girdisi: manuel ve gölge dışarıda", len(kt) == 1 and kt[0]["source"] == "OTONOM", kt)

# ── Konsey S4 düzeltmeleri ──
ok("borsa senkronu (sync_/binance_tr_/BINANCE_TR_SYNC) BORSA_SENK", S.source_of(NS(id="sync_1_AAPL", source="OTONOM", tr_live=False)) == "BORSA_SENK"
   and S.source_of(NS(id="binance_tr_1_BTC", source="BINANCE_TR_SYNC", tr_live=True)) == "BORSA_SENK"
   and S.source_of(NS(id="alpaca_AAPL", source="OTONOM", tr_live=False)) == "BORSA_SENK")
ok("Kelly: senkron satırı (kaynak alanı olmasa da pos_id'den) dışarıda", not S.is_autonomous({"pos_id": "binance_tr_1_BTC", "net_pnl": -120})
   and not S.is_autonomous({"source": "BORSA_SENK"}))
ok("Kelly: dolmamış emir / ağ geri alımı / senkron kapanış işlem sayılmaz",
   all(not S.is_autonomous({"source": "OTONOM", "reason": r}) for r in ("CANCELED_TIMEOUT", "NETWORK_ERROR_ROLLBACK", "CLOSED_OFFLINE_SYNC")))
K2 = KellyCriterionEngine()
rollbacks = [{"symbol": f"R{i}", "net_pnl": -0.05, "reason": "NETWORK_ERROR_ROLLBACK", "source": "OTONOM"} for i in range(3)]
ok("3 dolmamış emir ADL kesicisini tetiklemez", K2.calculate_multiplier(rollbacks + auto) == K2.calculate_multiplier(auto))
log2 = os.path.join(tmp, "c2.jsonl")
S.record_close(oto, dict(tl3, pos_id="P-RB", reason="NETWORK_ERROR_ROLLBACK"), path=log2)
S.record_close(oto, dict(tl3, pos_id="P-OK"), path=log2)
g2 = S.report(path=log2, arena_path=os.path.join(tmp, "yok.jsonl"))["gruplar"]
ok("karne: geri alım kapanışı işlem sayılmaz", g2["OTONOM"]["toplam"]["n"] == 1, g2["OTONOM"]["toplam"])
with open(arena, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"symbol": "F1", "group": "CRYPTO", "net_pct": -1.0, "closed_ts": 1792800100, "fill": True, "explore": True,
                         "council": {"regime": "MEGA_BULL"}, "rank": 7}) + "\n")
g3 = S.report(path=log, arena_path=arena)["gruplar"]
ok("gölge dolgu/keşif satırları podyumdan ayrı", g3["GÖLGE_DOLGU"]["toplam"]["n"] == 1 and g3["GÖLGE_PODYUM"]["toplam"]["n"] == 3)
os.environ["SOURCE_LEDGER_PATH"] = os.path.join(tmp, "env.jsonl")
try:
    S.record_close(oto, dict(tl3, pos_id="P-ENV"))
    ok("SOURCE_LEDGER_PATH ile testler gerçek defteri kirletmez", os.path.exists(os.path.join(tmp, "env.jsonl")))
finally:
    del os.environ["SOURCE_LEDGER_PATH"]
h2 = [{"pos_id": "POS-LAUSDT-1"}]
S.enrich_history(h2, path=log)
ok("geri doldurma önbellekli (dosya değişmedikçe yeniden okunmaz)", S._cache.get("sig") and h2[0]["source"] == "MANUEL")
print(f"\n{n} kontrol geçti.")
