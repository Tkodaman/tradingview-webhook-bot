"""Geç-kalma kapısı: aday tanımı, mod hükmü (kanıtla), elle ayar, podyuma alma (python tests/test_late_gate.py)"""
import json, os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

from services.engine import late_gate as LG

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


def row(**kw):
    d = dict(symbol="AMPUSDT", market="CRYPTO", rank_key=60.0, is_late_fomo=True, momentum_phase="LATE_MOMENTUM", podium_eligible=False,
             decision_gate="ALLOW_ENTRY", runway_real=3.5, rsi=61.0, reason="eski")
    d.update(kw)
    return d


ok("geç + yol %3.5 + RSI 61: aday", LG.candidate(row()))
ok("puanı düşük (29, ERA vakası): aday değil", not LG.candidate(row(rank_key=29.1)))
ok("puan yok: aday değil (uydurma yok)", not LG.candidate(row(rank_key=None, confidence_score=None)))
ok("puan eşikte (45): aday", LG.candidate(row(rank_key=45.0)))
ok("yol %1.8 (AMP canlı): aday değil", not LG.candidate(row(runway_real=1.8)))
ok("yol ölçülmemiş: aday değil (uydurma yok)", not LG.candidate(row(runway_real=None)))
ok("RSI 75: aday değil", not LG.candidate(row(rsi=75.0)))
ok("tuzak fazı: aday değil", not LG.candidate(row(momentum_phase="TRAP_DISTRIBUTION")))
ok("veri bloklu: aday değil", not LG.candidate(row(decision_gate="DATA_BLOCKED")))
ok("hisse: aday değil (ölçüm kripto)", not LG.candidate(row(market="NASDAQ")))
ok("zaten podyumda: dokunulmaz", not LG.candidate(row(podium_eligible=True)))
ok("geç değil: aday değil", not LG.candidate(row(is_late_fomo=False, momentum_phase="ACCUMULATION")))
ok("GEVŞEK eşiği %2: yol %2.5 aday", LG.candidate(row(runway_real=2.5), LG.LATE_RUNWAY_RELAXED))


def picks(late_net, elite_net, n_late=40, days=4, spread=0.6):
    out = []
    for i in range(n_late):
        d = i % days
        out.append({"group": "CRYPTO", "symbol": f"L{i}", "closed_ts": 86400 * (100 + d), "net_pct": late_net + spread * ((i % 5) - 2) / 2,
                    "late_override": True, "win": late_net > 0})
    for i in range(60):
        d = i % days
        out.append({"group": "CRYPTO", "symbol": f"E{i}", "closed_ts": 86400 * (100 + d), "net_pct": elite_net + spread * ((i % 5) - 2) / 2,
                    "win": elite_net > 0})
    return out


ok("az örnek: DENEME", LG.evaluate(picks(1.0, -1.0, n_late=10))["mode"] == "DENEME")
ok("2 gün: DENEME (3 gün şartı)", LG.evaluate(picks(1.0, -1.0, days=2))["mode"] == "DENEME")
ok("geç adaylar elitten iyi: GEVŞEK", LG.evaluate(picks(1.0, -1.0))["mode"] == "GEVŞEK")
ok("geç adaylar elitten kötü: SIKI", LG.evaluate(picks(-2.0, 0.0))["mode"] == "SIKI")
ok("fark anlamsız: DENEME", LG.evaluate(picks(-0.5, -0.52, spread=3.0))["mode"] == "DENEME")
ok("doldurmanın geç örneği de geç grubunda", LG.is_late_group({"fill": True, "late": True}) and not LG.is_elite({"fill": True}))
ok("flash yuvası geç grubuna girmez", not LG.is_late_group({"fill": True, "late": True, "flash_slot": True}))

tmp = tempfile.mkdtemp()
pp = os.path.join(tmp, "p.json")
with open(pp, "w", encoding="utf-8") as fh:
    json.dump({"closed": picks(-2.0, 0.0)}, fh)
LG._cache.update({"ts": 0.0, "status": None})
st = LG.status(now=1e9, picks_path=pp)
ok("dosyadan SIKI: kapı kapalı", st["mode"] == "SIKI" and not st["active"])
m = row()
ok("SIKI modda podyuma alınmaz ama aday işaretlenir", not LG.apply(m, st) and m["late_runway"] and not m["podium_eligible"])
os.environ["LATE_RELAX"] = "on"
st2 = LG.status(now=1e9 + 1, picks_path=pp)
ok("elle LATE_RELAX=on: GEVŞEK", st2["mode"] == "GEVŞEK" and st2["active"] and st2["runway_min"] == LG.LATE_RUNWAY_RELAXED)
os.environ["LATE_RELAX"] = "auto"
m = row()
st3 = LG.evaluate([])
st3.update({"active": True, "runway_min": LG.LATE_RUNWAY_MIN})
ok("DENEME: podyuma alınır, ölçüm bayrakları yazılır", LG.apply(m, st3) and m["podium_eligible"] and m["late_override"] and m["was_late"]
   and not m["is_late_fomo"] and m["reason"].startswith("🔁 GEÇ AMA YOLU VAR"))
ok("kapıdan geçen rütbe 1 aday rütbe 2'de yarışır (dipte kalmaz)", m["tier"] == 2 and m["tier_was"] is None or m["tier"] >= 2)
m2 = row(tier=1)
LG.apply(m2, st3)
ok("rütbe 1 -> 2, önceki rütbe saklanır", m2["tier"] == 2 and m2["tier_was"] == 1)
m3 = row(tier=3)
LG.apply(m3, st3)
ok("yüksek rütbe düşürülmez", m3["tier"] == 3)
LG._cache.update({"ts": 0.0, "status": None})
print(f"\n{n} kontrol geçti.")
