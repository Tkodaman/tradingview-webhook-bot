"""Strateji turnuvası (MOM / DIP / NAKİT) — aile ataması ve karar (python tests/test_strategy_tournament.py)"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"   # yerel .env canlı Postgres'e bağlı; test canlı DB'ye dokunmaz

from services.engine import strategy_tournament as T

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


fo = T.family_of
ok("MOM: göreli güç + hacim + ölçülü yükseliş", fo({"chg": 3.0, "rsi": 62, "vol": 2.3, "rs_4h": 1.5}) == "MOM")
ok("MOM değil: aşırı uzamış (chg>=8) veya RSI>=75", fo({"chg": 9.0, "rsi": 62, "vol": 2.3, "rs_4h": 1.5}) is None
   and fo({"chg": 3.0, "rsi": 80, "vol": 2.3, "rs_4h": 1.5}) is None)
ok("MOM değil: hacim/göreli güç zayıf", fo({"chg": 3.0, "rsi": 62, "vol": 1.2, "rs_4h": 1.5}) is None and fo({"chg": 3.0, "rsi": 62, "vol": 2.3, "rs_4h": 0.2}) is None)
ok("DIP: aşırı satım + düşüş + alıcı (XR>=1)", fo({"chg": -3.5, "rsi": 34, "xr": 1.2}) == "DIP")
ok("DIP değil: satıcı baskın (XR<1)", fo({"chg": -3.5, "rsi": 34, "xr": 0.7}) is None)
ok("DIP: XR ölçülmemişse diğer şartlar yeter (uydurma yok, ceza yok)", fo({"chg": -3.5, "rsi": 34}) == "DIP")
ok("eksik alan: aile yok", fo({"chg": None, "rsi": 34}) is None and fo({}) is None)

NOW = 2_000_000.0


def lab(fam, net, age_h=1.0, out=None):
    return {"fam": fam, "net": net, "ts": NOW - age_h * 3600, "out": out or ("TP" if net > 0 else "SL")}


v = T.verdict([lab("MOM", 1.0)] * 5, now=NOW)
ok("az örnek: KANIT_YOK (karar uydurulmaz)", v["stance"] == "KANIT_YOK" and v["families"]["MOM"]["durum"] == "KANIT_YOK", v)
v = T.verdict([lab("MOM", 0.8)] * 12 + [lab("DIP", -1.0)] * 12, now=NOW)
ok("MOM pozitif, DIP negatif -> MOM", v["stance"] == "MOM" and v["families"]["DIP"]["durum"] == "KAYBEDİYOR", v)
v = T.verdict([lab("MOM", -0.5)] * 12 + [lab("DIP", -0.2)] * 12, now=NOW)
ok("ikisi de negatif -> NAKİT", v["stance"] == "NAKİT", v)
v = T.verdict([lab("MOM", 0.3)] * 12 + [lab("DIP", 0.9)] * 12, now=NOW)
ok("ikisi de pozitif -> daha güçlü olan", v["stance"] == "DIP", v)
v = T.verdict([lab("MOM", 2.0, age_h=30)] * 20 + [lab("DIP", -1.0)] * 12, now=NOW)
ok("pencere dışı (30 sa önce) etiketler sayılmaz", v["families"]["MOM"]["n"] == 0 and v["stance"] == "NAKİT", v)
v = T.verdict([{"fam": None, "net": 5, "ts": NOW}] * 50, now=NOW)
ok("ailesiz etiketler karara girmez", v["stance"] == "KANIT_YOK")
ok("gölge mod: girişleri kapatmadığı açıkça yazılı", "GÖLGE" in v["mode"])
ok("isabet oranı hesaplanır", T.verdict([lab("MOM", 1.0, out="TP")] * 6 + [lab("MOM", -1.0, out="SL")] * 6, now=NOW)["families"]["MOM"]["isabet_%"] == 50.0)

labs = [{"ts": 100.0, "sym": "AUSDT", "net": 3.0, "out": "TP"}, {"ts": 200.0, "sym": "BUSDT", "net": 1.0, "out": "TO", "fam": "MOM"},
        {"ts": 300.0, "sym": "CUSDT", "net": 1.0, "out": "TO"}]
snaps = [{"ts": 100.0, "symbol": "AUSDT", "chg": -3.5, "rsi": 34}, {"ts": 200.0, "symbol": "BUSDT", "chg": -3.5, "rsi": 34}]
bf = T.backfill_families(labs, snaps)
ok("ailesiz eski etiket anlık görüntüden tamamlanır", bf[0]["fam"] == "DIP")
ok("mevcut aile ezilmez", bf[1]["fam"] == "MOM")
ok("eşleşmeyen etiket ailesiz kalır (uydurma yok)", "fam" not in bf[2])

print(f"\n{n} test geçti")
