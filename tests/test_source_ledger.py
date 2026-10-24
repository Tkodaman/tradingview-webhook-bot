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
rep = S.report(log_path=log, arena_path=arena)
g = rep["gruplar"]
ok("üç grup ayrı: MANUEL, OTONOM, GÖLGE", {"MANUEL", "OTONOM", "GÖLGE"} <= set(g), list(g))
ok("MANUEL yalnız kendi pozisyonu", g["MANUEL"]["toplam"]["n"] == 1 and g["MANUEL"]["toplam"]["mean_net"] == 9.0)
ok("GÖLGE arenadan, rejim x pazar kırılımı", "MEGA_BULL|NASDAQ" in g["GÖLGE"]["rejim_x_pazar"])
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
print(f"\n{n} kontrol geçti.")
