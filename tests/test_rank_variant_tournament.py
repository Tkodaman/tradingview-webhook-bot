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
board4 = [row("H1", 1, T0, vol=2.0, runway_real=1.0), row("H2", 2, T0, vol=1.5, runway_real=4.0), row("H3", 3, T0, vol=1.0, runway_real=9.0),
          row("H4", 4, T0, vol=3.0, runway_real=3.0), row("H5", 5, T0, vol=2.5, runway_real=None), row("H6", 6, T0, vol=2.2, runway_real=2.0, atr_pct=0.3)]
ok("HACİM_YOL: vol>=1.3 ve ulaşılabilir; hacim+yol yüzdeliği toplamı", [r["symbol"] for r in R.pick_hacim_yol(board4)] == ["H4", "H2", "H5", "H1"],
   [r["symbol"] for r in R.pick_hacim_yol(board4)])
ok("HACİM_YOL: hacmi 1.3 altı ve yavaş varlık seçilmez", not {"H3", "H6"} & {r["symbol"] for r in R.pick_hacim_yol(board4)})
ok("HACİM_YOL: ölçülmemiş yol uydurma pay almaz (açık yollu H2, yolsuz H5'in önünde)", [r["symbol"] for r in R.pick_hacim_yol(board4)].index("H2") < [r["symbol"] for r in R.pick_hacim_yol(board4)].index("H5"))
ok("HACİM_YOL turnuvada", "HACİM_YOL" in R.VARIANTS)
board5 = [row("G1", 1, T0, phase="LATE_MOMENTUM"), row("G2", 2, T0, phase="PULLBACK", rsi=48.0, vol=2.0, runway_real=3.0),
          row("G3", 3, T0, phase="NEUTRAL", rsi=60.0, vol=2.5, runway_real=5.0), row("G4", 4, T0, phase="ACCUMULATION", rsi=50.0, vol=1.6, runway_real=4.0)]
ok("GEÇ_DEĞİL: yalnız LATE_MOMENTUM dışarıda, sıra korunur", [r["symbol"] for r in R.pick_gec_degil(board5)] == ["G2", "G3", "G4"])
ok("ERKEN_BİLEŞİK: geç faz, RSI>=55 ve düşük hacim elenir", [r["symbol"] for r in R.pick_erken_bilesik(board5)] == ["G2", "G4"])
ok("yeni erken varyantlar turnuvada", "GEÇ_DEĞİL" in R.VARIANTS and "ERKEN_BİLEŞİK" in R.VARIANTS)
board6 = [row("O1", 1, T0, phase="LATE_MOMENTUM", podium=True, tier=2), row("O2", 2, T0, phase="NEUTRAL", podium=True, tier=2),
          row("O3", 3, T0, phase="NEUTRAL", podium=True, entry_ready=True, tier=2), row("O4", 4, T0, phase="NEUTRAL", tier=2)]
ok("DYL_OLGUN: yürütücü hunisi — hazır > podyum, geç faz elenir", [r["symbol"] for r in R.pick_dyl_olgun(board6)] == ["O3", "O2"], [r["symbol"] for r in R.pick_dyl_olgun(board6)])
board7 = [row("K1", 1, T0, chg_4h=-1.0), row("K2", 2, T0, chg_4h=-2.5), row("K3", 3, T0, chg_4h=-4.0, phase="LATE_MOMENTUM"),
          row("K4", 4, T0, chg_4h=-3.0), row("K5", 5, T0, chg_4h=-5.0, atr_pct=0.3), row("K6", 6, T0)]
ok("DERİN_4S: 4 sa <=-%2, geç faz/yavaş/ölçülmemiş elenir, en derin önce", [r["symbol"] for r in R.pick_derin_4s(board7)] == ["K4", "K2"],
   [r["symbol"] for r in R.pick_derin_4s(board7)])
ok("DERİN_4S turnuvada", "DERİN_4S" in R.VARIANTS)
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
ok("TAHTA referansı her kovada yazılır (terfi dışı, tüm sıradan örnek)", any(p["v"] == "TAHTA" for p in t.state["picks"]))
ok("pick_tahta kovayı sıra boyunca örnekler", len(R.pick_tahta([row(f"X{i}", i, T0) for i in range(100)])) == R.TAHTA_N)
ok("pick_tahta küçük kovada hepsini alır", len(R.pick_tahta(board)) == len(board))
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
ok("iki rejimde tabanı yenen ama tahta referansı YOK: terfi adayı verilmez", s["ULAŞILIR"]["terfi"].startswith("tabanı yendi ama tahta karşılaştırması yetersiz"), s["ULAŞILIR"]["terfi"])
for bk in range(1, 13):    # tahta referansı: aynı kovalarda ortalama net -1.0 (düşüş dönemi); ULAŞILIR/TABAN picks aynı kovada (b=1 ve diğerleri)
    pass
picks_t = []
for i, pk in enumerate(picks):
    q = dict(pk); q["b"] = 1 + (i % 12); picks_t.append(q)
picks_t += [{"b": bk, "v": "TAHTA", "out": "SL", "net": -1.0, "reg": "DIP", "fwd": True} for bk in range(1, 13)]
s = R.summarize(picks_t)
ok("tahta referansı var, varyant +4.0 > tahta -1.0: TERFİ ADAYI", s["ULAŞILIR"]["terfi"].startswith("TERFİ ADAYI"), s["ULAŞILIR"]["terfi"])
ok("tahtadan fark alanı yazılır", s["ULAŞILIR"]["tahtadan_fark_%"] is not None and s["ULAŞILIR"]["tahtadan_fark_%"] > 4.0, s["ULAŞILIR"])
ok("TAHTA satırı referans, terfi değil", s["TAHTA"]["terfi"].startswith("referans"))
picks_w = [dict(pk) for pk in picks_t if pk["v"] != "ULAŞILIR"] + [{"b": 1 + (i % 12), "v": "ULAŞILIR", "out": "TP", "net": 4.0, "reg": reg, "fwd": True}
                                                                  for reg in ("DIP", "MOM") for i in range(30)]
picks_w = [dict(pk, net=(5.0 if pk["v"] == "TAHTA" else pk["net"])) for pk in picks_w]
s = R.summarize(picks_w)
ok("tabanı yendi ama TAHTA ortalamasını geçmedi: terfi adayı DEĞİL", "TAHTA ortalamasını geçmedi" in s["ULAŞILIR"]["terfi"], s["ULAŞILIR"]["terfi"])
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

# ÖĞRENEN: özellik vektörü, ridge, ileriye bakmadan eğitim
vecs = R.feature_vectors(board3)
ok("özellik vektörü boyu = özellik adları", all(len(v) == len(R.feature_names()) for v in vecs))
ok("RSI kova içi yüzdelik (en düşük 0, en yüksek 1)", vecs[4][0] == 0.0 and vecs[2][0] == 1.0, [v[0] for v in vecs])
ok("eksik alan 0.5 + eksiklik göstergesi", vecs[0][R.feature_names().index("chg_1h")] == 0.5
   and vecs[0][R.feature_names().index("chg_1h_yok")] == 1.0)
X = [[i / 99.0] + [0.0] * (len(R.feature_names()) - 1) for i in range(100)]
w = R.fit_ridge(X, [4.0 - 6.0 * x[0] for x in X], alpha=0.1)
ok("ridge eğimi öğrenir (düşük RSI -> yüksek net)", w is not None and w[1] < -4.0, w[:2])
ok("ÖĞRENEN beklenen neti en yüksek olanı önce seçer", R.pick_ogrenen(board3, vecs, w)[0]["symbol"] == "W")
ok("eğitim yoksa seçim yok (nakit)", R.pick_ogrenen(board3, vecs, None) == [])

t5 = R.RankVariantTournament(state_path=os.path.join(tmp, "s5.json"))
nf = len(R.feature_names())
for i in range(200):                       # kesinleşmiş geçmiş: düşük RSI iyi
    x = i / 199.0
    k = f"Z{i}|{T0 - R.SETTLE_S - 100 - i}"
    t5.state["cache"][k] = ["TP" if x < 0.5 else "SL", round(4.0 - 6.0 * x, 3)]
    t5.state["feats"] = t5.state.get("feats") or {}
    t5.state["feats"][k] = [x] + [0.0] * (nf - 1)
for i in range(1000):                      # henüz sonucu belli olmayan gelecek: ters ilişki (sızarsa seçim döner)
    x = i / 999.0
    k = f"Y{i}|{T0 + 100 + i}"
    t5.state["cache"][k] = ["TP", round(-4.0 + 6.0 * x, 3)]
    t5.state["feats"][k] = [x] + [0.0] * (nf - 1)
t5.run_once(now=now, fetch=fetch, snaps=[dict(r) for r in board3], labels=labels)
og = [p for p in t5.state["picks"] if p["v"] == "ÖĞRENEN"]
ok("ÖĞRENEN yalnız kesinleşmiş etiketle eğitildi (gelecek sızmadı)", t5.state["learn"]["n"] == 200, t5.state.get("learn", {}).get("n"))
ok("ÖĞRENEN kovada en düşük RSI'lıyı seçti", og and og[0]["sym"] == "W", og)
ok("seçilen satırların özellik vektörü saklandı (sonraki eğitim için)", all(f"{r['symbol']}|{r['ts']}" in t5.state["feats"] for r in board3 if any(p.get("sym") == r["symbol"] for p in t5.state["picks"])))
lsum = t5.learned_summary()
ok("öğrenilen özet: RSI eksi ağırlıkta", lsum["eksi"] and lsum["eksi"][0][0] == "rsi", lsum)
ok("ÖĞRENEN raporda", "ÖĞRENEN" in t5.report()["ileri"])
# varyant başına ileri başlangıç: DERİN_4S tasarım penceresindeki kovalar ileri sayılmaz (eski kayıtlar dahil)
_d0 = R.VARIANT_SINCE["DERİN_4S"]
_pk = [{"b": _d0 - 1800, "v": "DERİN_4S", "out": "TP", "net": 4.0, "reg": "DIP", "fwd": True},
       {"b": _d0 + 1800, "v": "DERİN_4S", "out": "SL", "net": -2.2, "reg": "DIP", "fwd": True},
       {"b": _d0 - 1800, "v": "TABAN", "out": "SL", "net": -2.2, "reg": "DIP", "fwd": True}]
_sm = R.summarize(_pk)
ok("DERİN_4S: başlangıç öncesi kova ileri değil, TABAN etkilenmez", _sm["DERİN_4S"]["n"] == 1 and _sm["DERİN_4S"]["ort_net_%"] == -2.2
   and _sm["TABAN"]["n"] == 1, (_sm["DERİN_4S"], _sm["TABAN"]["n"]))

# DÜŞÜK_BETA: beta yalnız önceki verilerle; düşük betalı seçilir; gelecek veri betayı değiştirmez
import math as _m
_bt0 = 1792000000.0
_snaps = []
for _i in range(400):
    _x = _m.sin(_i / 7.0) + 0.3 * _m.cos(_i / 3.0)
    _snaps.append({"ts": _bt0 + _i * 300, "symbol": "BTCUSDT", "price": 100 * _m.exp(0.01 * _x)})
    _snaps.append({"ts": _bt0 + _i * 300, "symbol": "HIGHUSDT", "price": 50 * _m.exp(0.02 * _x)})
    _snaps.append({"ts": _bt0 + _i * 300, "symbol": "LOWUSDT", "price": 20 * _m.exp(0.002 * _x)})
_cut = _bt0 + 300 * 300
_b = R.rolling_betas(_snaps, _cut)
ok("beta: yüksek-betalı ~2, düşük-betalı ~0,2 (önceki veriden)", abs(_b["HIGHUSDT"] - 2.0) < 0.05 and abs(_b["LOWUSDT"] - 0.2) < 0.05, _b)
_future = [dict(x, price=(x["price"] * 50 if x["symbol"] == "LOWUSDT" and x["ts"] >= _cut else x["price"])) for x in _snaps]
ok("gelecek veri betayı değiştirmez (sızıntı yok)", R.rolling_betas(_future, _cut)["LOWUSDT"] == _b["LOWUSDT"])
_rows = [row("HIGHUSDT", 1, T0, atr_pct=0.8, vol=1.2), row("LOWUSDT", 2, T0, atr_pct=0.8, vol=1.2)]
ok("DÜŞÜK_BETA düşük betalıyı önce seçer", [r["symbol"] for r in R.pick_dusuk_beta(_rows, _b)][0] == "LOWUSDT")
ok("DÜŞÜK_BETA turnuvada ve yalnız ileri", "DÜŞÜK_BETA" in R.VARIANT_SINCE)
print(f"\n{n} kontrol geçti.")
