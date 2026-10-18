"""Sıralama varyantı turnuvası: seçim, ileriye bakmama, bütçe, terfi kuralı (python tests/test_rank_variant_tournament.py)"""
import os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

from services.engine import rank_variant_tournament as R

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


def row(sym, rank, ts, **kw):
    d = dict(symbol=sym, rank=rank, ts=ts, price=1.0, podium=False, late=False, atr_pct=0.8, vol=1.2, chg=1.0, rsi=55.0, cmf=0.0)
    d.update(kw)
    return d


T0 = R.CREATED_TS + 3600.0
board = [row("A", 1, T0, podium=True, atr_pct=0.3), row("B", 2, T0, podium=True, late=True), row("C", 3, T0, vol=0.5),
         row("D", 4, T0), row("E", 5, T0, chg=-2.0, rsi=40.0, cmf=-0.1), row("F", 6, T0, chg=-1.0), row("G", 7, T0)]
ok("TABAN: yalnız podyum-uygun, sırayla", [r["symbol"] for r in R.pick_taban(board)] == ["A", "B"])
ok("SIRA_İLK4: bayraktan bağımsız ilk 4", [r["symbol"] for r in R.pick_sira(board)] == ["A", "B", "C", "D"])
ok("ULAŞILIR: yavaş/sessiz/geç elenir", [r["symbol"] for r in R.pick_ulasilir(board)] == ["D", "E", "F", "G"])
ok("DİP_EĞİMİ: düşen gün + düşük RSI + negatif CMF önde", [r["symbol"] for r in R.pick_dip(board)][:2] == ["E", "F"])
board2 = [row("P", 3, T0, peak_dd=0.9), row("Q", 1, T0, peak_dd=0.1), row("R", 2, T0, peak_dd=0.5, atr_pct=0.3),
          row("S", 4, T0, runway_real=3.0), row("U", 5, T0, runway_real=1.6), row("V", 6, T0, runway_real=2.5, vol=0.5)]
ok("GERİ_ÇEKİLMİŞ: dd>=0.4 ve ulaşılabilir, en derin önce", [r["symbol"] for r in R.pick_geri_cekilmis(board2)] == ["P"])
ok("TEMİZ_YOL: yol>=1.5 ve ulaşılabilir, en açık önce", [r["symbol"] for r in R.pick_temiz_yol(board2)] == ["S", "U"])
ok("yeni varyantlar turnuvada", "GERİ_ÇEKİLMİŞ" in R.VARIANTS and "TEMİZ_YOL" in R.VARIANTS)
board3 = [row("L", 1, T0, rsi=40.0), row("M", 2, T0, rsi=52.0, chg_1h=1.5), row("N", 3, T0, rsi=72.0, chg_1h=3.0),
          row("O", 4, T0, rsi=50.0, chg_1h=0.4, is_flash=True), row("W", 5, T0, rsi=30.0, vol=0.5)]
ok("DÜŞÜK_RSI: RSI<55 ve ulaşılabilir, en düşük önce", [r["symbol"] for r in R.pick_dusuk_rsi(board3)] == ["L", "O", "M"])
ok("İVME_1S: pozitif 1 sa ivme, RSI<68, en güçlü önce", [r["symbol"] for r in R.pick_ivme_1s(board3)] == ["M", "O"])
ok("FLASH_ÖNCE: flash satırı rütbesinden bağımsız öne", [r["symbol"] for r in R.pick_flash_once(board3)][0] == "O")
ok("yükseliş varyantları turnuvada", all(v in R.VARIANTS for v in ("DÜŞÜK_RSI", "İVME_1S", "FLASH_ÖNCE")))
ok("AİLE: NAKİT duruşunda seçim yok", R.pick_aile(board, "NAKİT") == [] and R.pick_aile(board, "KANIT_YOK") == [])
ok("AİLE: DIP -> dip eğimi", R.pick_aile(board, "DIP") == R.pick_dip(board))

# ileriye bakma yok: t'den sonra kesinleşen etiket duruşa giremez
labels = [{"ts": T0 - 3600 * 4, "fam": "DIP", "net": 4.0, "out": "TP"} for _ in range(12)]
future = [{"ts": T0 - 600, "fam": "MOM", "net": 4.0, "out": "TP"} for _ in range(40)]
ok("kesinleşmiş DİP etiketleriyle duruş DIP", R.stance_at(labels, T0 + R.SETTLE_S) == "DIP")
ok("sonucu henüz belli olmayan (gelecek) MOM etiketleri duruşu çevirmez", R.stance_at(labels + future, T0) == "DIP")

# run_once: sahte mum, bütçe, yarım kova yazılmaz
tmp = tempfile.mkdtemp()
calls = []


def fetch(sym, ts, nb):
    calls.append(sym)
    up = sym in ("E", "F")             # dip adayları hedefe gider, diğerleri stopa
    p = 1.05 if up else 0.97
    return [(int(ts * 1000) + 300000 * (i + 1), 1.0, max(1.0, p), min(1.0, p), p) for i in range(nb)]


t = R.RankVariantTournament(state_path=os.path.join(tmp, "s.json"))
snaps = [dict(r) for r in board]
now = T0 + R.BUCKET_S + R.SETTLE_S + 10
R.MAX_FETCH_PER_RUN = 3
res = t.run_once(now=now, fetch=fetch, snaps=snaps, labels=labels)
ok("bütçe yetmezse kova YAZILMAZ (yarım sonuç yok)", res["new_buckets"] == 0 and not t.state["picks"], res)
R.MAX_FETCH_PER_RUN = 220
res = t.run_once(now=now, fetch=fetch, snaps=snaps, labels=labels)
ok("kova işlendi", res["new_buckets"] == 1)
ok("aynı satır iki kez mum çekmez (önbellek)", len(calls) == len(set(calls)), calls)
before = len(calls)
t.run_once(now=now, fetch=fetch, snaps=snaps, labels=labels)
ok("işlenmiş kova tekrar işlenmez", len(calls) == before)
rep = t.report()["ileri"]
ok("DİP_EĞİMİ bu kovada tabandan iyi", rep["DİP_EĞİMİ"]["ort_net_%"] > rep["TABAN"]["ort_net_%"], rep)
ok("AİLE_ANAHTARI DIP duruşunda dip seçti", rep["AİLE_ANAHTARI"]["n"] == 4 and "DIP" in rep["AİLE_ANAHTARI"]["rejim"], rep["AİLE_ANAHTARI"])
ok("tek rejim, az örnek: terfi yok", "kanıt birikiyor" in rep["DİP_EĞİMİ"]["terfi"])
t2 = R.RankVariantTournament(state_path=os.path.join(tmp, "s.json"))
ok("durum diskten geri yüklenir (restart)", len(t2.state["picks"]) == len(t.state["picks"]) and t2.state["done"])

# terfi kuralı: iki rejimde n>=30 ile tabanı yenmek
picks = []
for reg in ("DIP", "MOM"):
    picks += [{"b": 1, "v": "TABAN", "out": "SL", "net": -2.2, "reg": reg, "fwd": True} for _ in range(30)]
    picks += [{"b": 1, "v": "ULAŞILIR", "out": "TP", "net": 4.0, "reg": reg, "fwd": True} for _ in range(30)]
picks += [{"b": 1, "v": "DİP_EĞİMİ", "out": "TP", "net": 4.0, "reg": "DIP", "fwd": True} for _ in range(30)]
s = R.summarize(picks)
ok("iki rejimde tabanı yenen: TERFİ ADAYI", s["ULAŞILIR"]["terfi"].startswith("TERFİ ADAYI"), s["ULAŞILIR"]["terfi"])
ok("tek rejimde yenen: aday değil", "1/2" in s["DİP_EĞİMİ"]["terfi"], s["DİP_EĞİMİ"]["terfi"])
geri = [{"b": 1, "v": "ULAŞILIR", "out": "TP", "net": 4.0, "reg": "DIP", "fwd": False}]
ok("geriye dönük kovalar ileri karara girmez", R.summarize(geri)["ULAŞILIR"]["n"] == 0)
# aile alanı olmayan eski etiketler anlık görüntüden tamamlanır
t3 = R.RankVariantTournament(state_path=os.path.join(tmp, "s3.json"))
dip_snap = [row(f"D{i}", 10 + i, T0 - 3600 * 4, chg=-3.0, rsi=30.0) for i in range(12)]
old_labels = [{"ts": r["ts"], "sym": r["symbol"], "net": 4.0, "out": "TP"} for r in dip_snap]
t3.run_once(now=now, fetch=fetch, snaps=snaps + dip_snap, labels=old_labels)
ok("ailesiz eski etiketlerle de duruş DIP bulunur", any(p.get("reg") == "DIP" for p in t3.state["picks"]), {p.get("reg") for p in t3.state["picks"]})
import json as _j
with open(os.path.join(tmp, "s.json"), encoding="utf-8") as fh:
    _d = _j.load(fh)
_d["v"] = 1
with open(os.path.join(tmp, "old.json"), "w", encoding="utf-8") as fh:
    _j.dump(_d, fh)
t4 = R.RankVariantTournament(state_path=os.path.join(tmp, "old.json"))
ok("eski sürüm durum: seçimler sıfırlanır, mum önbelleği korunur", not t4.state["picks"] and not t4.state["done"] and t4.state["cache"])
print(f"\n{n} kontrol geçti.")
