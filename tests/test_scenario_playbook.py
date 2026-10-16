"""Senaryo oyun kitabı: çöküş/ayı/yatay/toparlanma/boğa/mega boğa — defans/bekle/atak kararları (python tests/test_scenario_playbook.py)"""
import os, sys, tempfile
from types import SimpleNamespace as NS
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"   # yerel .env canlı Postgres'e bağlı; test canlı DB'ye dokunmaz

from services.engine import scenario_playbook as P
from services.engine import tr_live_gate as G

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


def run(seq, start=None, t0=1_000_000.0, gap=60.0, stance=None):
    """Ham rejim dizisini dakikada bir okut; son durum ve geçişler."""
    st, moves = start, []
    for i, raw in enumerate(seq):
        st, prev = P.step(st, raw, stance, t0 + i * gap)
        if prev:
            moves.append((prev, st["scenario"]))
    return st, moves


# ── eşleme ve konsensüs
ok("ham rejim -> senaryo", [P.target_for(r)[0] for r in ("CRASH", "BEAR", "SIDEWAYS", "POST_CRASH_REBOUND", "BULL", "MEGA_BULL")]
   == ["COKUS_PANIK", "AYI", "YATAY_TESTERE", "TOPARLANMA", "BOGA", "MEGA_BOGA"])
ok("bilinmeyen rejim: BEKLE (nakit tarafı)", P.target_for(None)[0] == "YATAY_TESTERE" and P.target_for("???")[0] == "YATAY_TESTERE")
ok("çelişkide bekle: ham BOĞA ama konsensüs DEFANS -> YATAY", P.target_for("MEGA_BULL", "DEFANS")[0] == "YATAY_TESTERE")
ok("konsensüs DEFANS ayıyı yumuşatmaz", P.target_for("BEAR", "DEFANS")[0] == "AYI")
ok("rütbeler sıralı: çöküş en temkinli, mega boğa en saldırgan",
   [P.rank(s) for s in ("COKUS_PANIK", "AYI", "YATAY_TESTERE", "TOPARLANMA", "BOGA", "MEGA_BOGA")] == [0, 1, 2, 3, 4, 5])

# ── asimetri: defansa anında, atağa onaylı
st, mv = run(["SIDEWAYS", "CRASH"])
ok("çöküşe TEK okumada geçilir", st["scenario"] == "COKUS_PANIK" and mv == [("YATAY_TESTERE", "COKUS_PANIK")], mv)
st, mv = run(["BULL", "BULL"])
ok("boğa 2 okumada henüz onaylanmaz (BEKLE sürer)", st["scenario"] == "YATAY_TESTERE" and st["streak"] == 2, st)
st, mv = run(["BULL"] * 3)
ok("boğa 3 art arda okumada onaylanır -> ATAK", st["scenario"] == "BOGA" and P.params("BOGA")["posture"] == "ATAK")
st, mv = run(["BULL", "SIDEWAYS", "BULL", "BULL"])
ok("testere: araya giren yatay okuma onay serisini sıfırlar", st["scenario"] == "YATAY_TESTERE", st)
st, mv = run(["MEGA_BULL", "BULL", "MEGA_BULL"])
ok("karışık seride en temkinli hedef seçilir (MEGA-BOĞA-MEGA -> BOĞA)", st["scenario"] == "BOGA", st)
st, mv = run(["MEGA_BULL"] * 3)
ok("MEGA için 3 okuma yetmez", st["scenario"] == "YATAY_TESTERE")
st, mv = run(["MEGA_BULL"] * 4)
ok("MEGA 4 okumada TAM ATAK", st["scenario"] == "MEGA_BOGA" and P.params("MEGA_BOGA")["posture"] == "TAM_ATAK")
st, _ = run(["MEGA_BULL"] * 4 + ["BEAR"])
ok("tek sapkın AYI okuması tam ataktan indirmez (son 5 okumanın çoğunluğu)", st["scenario"] == "MEGA_BOGA", st["scenario"])
st, _ = run(["MEGA_BULL"] * 4 + ["BEAR"] * 3)
ok("AYI çoğunluğa ulaşınca anında iniş (onay serisi beklenmez)", st["scenario"] == "AYI", st["scenario"])
st, _ = run(["MEGA_BULL"] * 4 + ["CRASH"])
ok("ÇÖKÜŞ tek okumada anında (yumuşatma çöküşü geciktirmez)", st["scenario"] == "COKUS_PANIK")
st, _ = run(["BULL"] * 3 + ["SIDEWAYS"] + ["BULL"] * 2)
ok("boğada araya giren tek yatay okuma boğayı düşürmez (gece kararsızlığı)", st["scenario"] == "BOGA", st["scenario"])
ok("eşitlikte temkinli taraf", P.smoothed_raw([[0, "BULL"], [1, "SIDEWAYS"]], "SIDEWAYS") == "SIDEWAYS"
   and P.smoothed_raw([[0, "BULL"], [1, "BEAR"], [2, "BULL"], [3, "BEAR"]], "BEAR") == "BEAR")
st, _ = run(["BULL"] * 3, gap=5.0)
ok("çok sık okumalar pencereyi şişirmez (örnek aralığı)", len(st["recent"]) == 1, st["recent"])
st, _ = run(["BULL"] * 3, gap=10.0)
ok("okumalar çok sıksa (10 sn) onay sayılmaz", st["scenario"] == "YATAY_TESTERE" and st["streak"] == 1, st)
st, _ = run(["BULL"] * 3, stance="DEFANS")
ok("konsensüs DEFANS iken boğa onaylanmaz", st["scenario"] == "YATAY_TESTERE")

# ── ölü kedi sıçraması kalkanı
st, mv = run(["CRASH"] + ["MEGA_BULL"] * 6)
ok("çöküşten hemen sonra en fazla TOPARLANMA", st["scenario"] == "TOPARLANMA", st["scenario"])
st, mv = run(["CRASH"] + ["BULL"] * 3, gap=60.0)
st2, _ = run(["BULL"] * 4, start=st, t0=1_000_000.0 + P.POST_CRASH_LOCK_S + 300)
ok("kilit süresi dolunca boğaya onaylı geçiş", st2["scenario"] == "BOGA", st2["scenario"])
st, _ = run(["CRASH", "BEAR", "BEAR"])
ok("çöküşten ayıya (daha az temkinli) onaysız çıkılmaz", st["scenario"] == "COKUS_PANIK")

# ── kota ve nakit (kâğıt kripto 8, NASDAQ 4, BIST 2)
caps = {s: (P.slot_cap(s, 8), P.slot_cap(s, 4), P.slot_cap(s, 2)) for s in P.SCENARIOS}
ok("kota: çöküş 2/1/1, ayı 3/2/1, yatay 4/2/1, boğa 7/4/2, mega 8/4/2",
   caps["COKUS_PANIK"] == (2, 1, 1) and caps["AYI"] == (3, 2, 1) and caps["YATAY_TESTERE"] == (4, 2, 1)
   and caps["BOGA"] == (7, 4, 2) and caps["MEGA_BOGA"] == (8, 4, 2), caps)
ok("nakit tabanı rütbeyle azalır", [P.params(s)["cash_floor"] for s in ("COKUS_PANIK", "AYI", "YATAY_TESTERE", "TOPARLANMA", "BOGA", "MEGA_BOGA")]
   == sorted([P.params(s)["cash_floor"] for s in P.SCENARIOS], reverse=True))
E = dict(open_count=1, quota=8, invested=300.0, budget=2000.0, score=7.0, required_score=6.0)
ok("boğada normal giriş serbest", P.entry_check("BOGA", **E)[0])
ok("yatayda kota yarıya iner: 4 açıkken giriş yok", not P.entry_check("YATAY_TESTERE", **{**E, "open_count": 4})[0])
ok("yatayda ek skor cezası yok (matris + REGIME GUARD zaten yükseltir; üst üste binmez)", P.entry_check("YATAY_TESTERE", **{**E, "score": 6.0})[0])
ok("ek ceza yokken baraj altı akış kararı korunur (gizli ikinci kapı yok)", P.entry_check("BOGA", **{**E, "score": 4.0})[0]
   and P.entry_check("YATAY_TESTERE", **{**E, "score": 4.0})[0])
ok("çöküşte yalnız elit: baraj+1 altı reddedilir", not P.entry_check("COKUS_PANIK", **{**E, "score": 6.9, "invested": 0.0})[0]
   and P.entry_check("COKUS_PANIK", **{**E, "score": 7.0, "invested": 0.0})[0])
ok("ayıda nakit tabanı %70: %35 kullanımda giriş yok", not P.entry_check("AYI", **{**E, "invested": 700.0})[0])
r = P.entry_check("YATAY_TESTERE", **{**E, "invested": 1100.0, "score": 9.5})
ok("BEKLE'de efsane fırsat (baraj+3) nakit tabanını delebilir", r[0], r)
r = P.entry_check("AYI", **{**E, "invested": 700.0, "score": 20.0})
ok("DEFANS'ta efsane fırsat bile nakit tabanını delemez", not r[0], r)
ok("mega boğada %90 kullanımda bile giriş var", P.entry_check("MEGA_BOGA", **{**E, "invested": 1800.0, "open_count": 7})[0])
ok("bütçe bilinmiyorsa nakit kuralı atlanır (kota/skor sürer)", P.entry_check("BOGA", **{**E, "budget": 0.0})[0])

# ── gerçek Binance TR kapısı: senaryo yalnız kısıtlar
caps_tr = G.capacity([], 50.0, 50000.0)
B = dict(enabled=True, listed=True, mem_safe=True, darwin_ok=True, regime="BULL", score=7.0, required_score=6.0,
         tp_pct=6.2, cost_pct=0.4, caps=caps_tr, usdtry=50.0, min_net_tp=4.0)
ok("TR modları: çöküş/ayı KAPALI, yatay/toparlanma ELİT, boğa/mega AÇIK",
   [P.tr_posture(s)[0] for s in ("COKUS_PANIK", "AYI", "YATAY_TESTERE", "TOPARLANMA", "BOGA", "MEGA_BOGA")]
   == ["KAPALI", "KAPALI", "ELIT", "ELIT", "ACIK", "ACIK"])
ok("varsayılan (ACIK) eski davranışı korur", G.decide(**B)[0])
r = G.decide(**B, tr_mode="KAPALI")
ok("KAPALI: tüm kapılar geçse de gerçek emir yok", not r[0] and r[1].startswith("SENARYO_DEFANS"), r)
r = G.decide(**{**B, "score": 6.5}, tr_mode="ELIT")
ok("ELİT: düşük kalite reddedilir", not r[0] and r[1].startswith("SENARYO_BEKLE"), r)
ok("ELİT: yüksek kalite geçer", G.decide(**{**B, "score": 7.5}, tr_mode="ELIT")[0])
ok("çöküş rejimi senaryodan önce reddedilir", G.decide(**{**B, "regime": "CRASH"}, tr_mode="ACIK")[1] == "COKUS_REJIMI")
ok("mega boğa bonusu tek varlık tavanını aşmaz", G.plan_allocation(10000, 1, min(1.0, 0.9 + P.tr_posture("MEGA_BOGA")[1])) == 5000.0)

# ── defansta kâr kilidi
def pos(sym, entry, cur, sl, market="CRYPTO", status="OPEN"):
    return NS(symbol=sym, entry_price=entry, current_price=cur, stop_loss_price=sl, market=market, status=status,
              unrealized_pnl_pct=(cur / entry - 1) * 100)
ps = [pos("A", 100, 103, 97), pos("B", 100, 101, 97), pos("C", 100, 104, 102), pos("D", 100, 103, 97, market="NASDAQ"),
      pos("E", 100, 103, 97, status="PENDING_CLOSE")]
L = P.profit_locks(ps, "CRYPTO", 0.4)
ok("yalnız yeterince kârdaki, stop'u kilidin altında olan açık pozisyon kilitlenir", [p.symbol for p, _ in L] == ["A"], L)
ok("kilit = giriş x (1 + maliyet + pay)", abs(L[0][1] - 100.7) < 1e-9, L)
ok("stop asla düşürülmez (C'nin stop'u zaten yüksek)", all(p.symbol != "C" for p, _ in L))
ok("fiyat kilidin hemen üstünde değilse dokunulmaz", P.profit_locks([pos("F", 100, 100.6, 97)], "CRYPTO", 0.4, min_gain_pct=0.5) == [])

# ── kalıcı durum (restartta ısınma kaybolmasın)
with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "s.json")
    pb = P.ScenarioPlaybook(path)
    ok("ilk açılış BEKLE", pb.scenario("CRYPTO") == "YATAY_TESTERE")
    ch = pb.update({"CRYPTO": "CRASH", "NASDAQ": "SIDEWAYS", "BIST": "BEAR"}, {}, now=1_000_000.0)
    ok("geçişler raporlanır (doktrinle)", {c["market"]: c["to"] for c in ch} == {"CRYPTO": "COKUS_PANIK", "BIST": "AYI"} and all(c["doctrine"] for c in ch), ch)
    pb2 = P.ScenarioPlaybook(path)
    ok("durum yeniden yüklemede korunur", pb2.scenario("CRYPTO") == "COKUS_PANIK" and pb2.tr_mode("CRYPTO")[0] == "KAPALI")
    snap = pb2.snapshot()
    ok("panel özeti: senaryo, duruş, doktrin, geçmiş", snap["CRYPTO"]["posture"] == "DEFANS" and snap["CRYPTO"]["history"] and snap["NASDAQ"]["posture"] == "BEKLE")

print(f"\n{n} test geçti")
