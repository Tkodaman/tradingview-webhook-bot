"""Kâr geri verme kuralı (GIVEBACK50): gölge yarışta ölçülür, canlı politika listesine girmez (python tests/test_giveback_policy.py)"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

from services.risk_engine import exit_policies as XP

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


# canlı öğrenme yöneticisinin okuduğu liste GİRMEZ (canlı politika seçimi bu kuralı kendiliğinden almasın)
ok("GIVEBACK50 RACE_POLICIES dışında", XP.GIVEBACK_POLICY not in XP.RACE_POLICIES)
ok("GIVEBACK50 gölge yarışta ölçülür", XP.GIVEBACK_POLICY in XP.PolicyRace(100.0, 4.0, 2.0, 0.5, 1, "NEUTRAL", 180, 0.2).st)

# giriş 100, hedef %4, SL %2. Fiyat 102.5 (+%2.5 = hedefin %62'si) -> arm eşiği (%2) geçildi -> kilit = zirve %2.5 * 0.5 = +%1.25
r = XP.PolicyRace(100.0, 4.0, 2.0, 0.5, 1, "NEUTRAL", 180, 0.2)
r.step(102.5, 10)
ok("zirve kârın yarısı kilitlenir (stop %+1,25)", abs(r.st[XP.GIVEBACK_POLICY]["sl"] - 101.25) < 1e-6, r.st[XP.GIVEBACK_POLICY]["sl"])
r.step(101.5, 20)                         # kilit (101,25) üstünde -> hâlâ açık
ok("kilit üstünde kalan geri çekilme kapatmaz", not r.st[XP.GIVEBACK_POLICY]["done"])
r.step(101.2, 25)                         # 101.2 < 101.25 -> kapanır
ok("kilit delinince kapanır", r.st[XP.GIVEBACK_POLICY]["done"] and r.st[XP.GIVEBACK_POLICY]["outcome"] == "LOCK",
   r.st[XP.GIVEBACK_POLICY])

# zirve arm eşiğine ulaşmadıysa kural devreye girmez (zarar kesme SL'de kalır)
r2 = XP.PolicyRace(100.0, 4.0, 2.0, 0.5, 1, "NEUTRAL", 180, 0.2)
r2.step(101.0, 5)                          # +%1 < %2 arm
ok("arm altında kilit yok (stop orijinal SL)", abs(r2.st[XP.GIVEBACK_POLICY]["sl"] - 98.0) < 1e-6)

# eski (GIVEBACK'siz) kayıtlar yüklenince bozulmaz
old = XP.PolicyRace(100.0, 4.0, 2.0, 0.5, 1, "NEUTRAL", 180, 0.2).to_dict()
old["st"].pop(XP.GIVEBACK_POLICY)
r3 = XP.PolicyRace.from_dict(old)
r3.step(101.0, 5)
ok("eski kayıt (GIVEBACK yok) yüklenir ve adım atar", XP.GIVEBACK_POLICY not in r3.st and "results" in dir(r3))
print(f"\n{n} kontrol geçti.")
