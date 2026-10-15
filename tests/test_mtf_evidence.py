"""Çok zaman dilimli kanıt + özellik laboratuvarı + TradingView mtf eşleme + router entegrasyonu (python tests/test_mtf_evidence.py)"""
import os, sys, time, random, tempfile, math
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


from services.engine import mtf_evidence as ev
from services.engine.feature_lab import FeatureLab, _spearman, MIN_N

random.seed(7)


def mkrow(i, market="CRYPTO", **mtf):
    base = {"cmf_15": 0.0, "volr_5": 1.0, "macd_1h": 0.0, "cmf_1h": 0.0, "rsi_1h": 50.0, "dist_ema20_1h": 0.0, "rsi_4h": 50.0, "cmf_4h": 0.0, "dist_ema200_1d": 0.0}
    base.update(mtf)
    return {"market": market, "price": 100.0 + i, "decision_gate": "ALLOW_ENTRY", "mtf": base, "xray_ratio": 1.0}


# ── çıkarım ve yüzdelik
r = mkrow(1, rsi_1h=61.0)
f = ev.extract(r)
ok("özellikler kendi zaman diliminde çıkarılır (ortalama yok)", f["rsi_1h"] == 61.0 and f["rsi_4h"] == 50.0 and f["xr"] == 1.0)
legacy = ev.extract({"rsi": 55.0, "cmf": 0.1, "volume_ratio": 1.4, "xray_ratio": 1.2})
ok("mtf yoksa harman RSI/CMF sahte zaman dilimi diye ETİKETLENMEZ (yalnız XR kalır)", legacy["rsi_1h"] is None and legacy["cmf_15"] is None and legacy["volr_5"] is None and legacy["xr"] == 1.2)
p = ev._percentiles({f"s{i}": float(i) for i in range(16)})
ok("yüzdelik -1..+1 ve sıralı", p["s0"] == -1.0 and p["s15"] == 1.0 and abs(p["s5"] - (5 / 15 * 2 - 1)) < 1e-9)
pt = ev._percentiles({f"s{i}": 1.0 for i in range(16)})
ok("bağlar ortalama sıra: hepsi eşitse 0", all(abs(v) < 1e-9 for v in pt.values()))
ok("kesit < 15 varlık: yüzdelik YOK (None)", all(v is None for v in ev._percentiles({f"s{i}": float(i) for i in range(14)}).values()) and ev.MIN_GROUP == 15)
p2 = ev._percentiles({**{f"s{i}": float(i) for i in range(16)}, "x": None})
ok("eksik değer yüzdeliğe girmez", p2["x"] is None and p2["s0"] == -1.0)

# ── kesit kanıtı
rows = {f"A{i}": mkrow(i, cmf_15=i / 20.0 - 0.3, volr_5=0.5 + i / 8.0, rsi_1h=30 + i * 2) for i in range(20)}
out = ev.cross_section(rows)
ok("her varlık için kanıt üretilir", all(o["available"] for o in out.values()) and len(out) == 20)
ok("bileşik 0-1 aralığında", all(0.0 <= o["composite"] <= 1.0 for o in out.values()))
ok("katman paylarının toplamı 1", abs(sum(ev.LAYER_SHARE.values()) - 1.0) < 1e-9 and ev.LAYER_SHARE["micro"] > ev.LAYER_SHARE["inter"] > ev.LAYER_SHARE["macro"])
hi, lo = out["A19"], out["A0"]
ok("yüksek CMF+hacim (mikro) > düşük: mikro katman skoru yönü doğru", hi["layers"]["micro"] > lo["layers"]["micro"])
ok("RSI(1h) yüksek = daha 'uzamış': ara katmanda ceza (ön işaret -)", hi["layers"]["inter"] < lo["layers"]["inter"] + 1.0 and lo["layers"]["inter"] > hi["layers"]["inter"])
# eksik özellik: ağırlıklar yeniden normalize, uydurma yok
rows2 = {f"B{i}": mkrow(i, cmf_15=i / 20.0 - 0.3) for i in range(15)}
for r_ in rows2.values():
    r_["mtf"]["volr_5"] = None
    r_["mtf"]["rsi_4h"] = None
o2 = ev.cross_section(rows2)["B14"]
ok("eksik özellik atlanır, katman kapsamı raporlanır", o2["available"] and o2["coverage"]["micro"] < 1.0 and "volr_5" not in o2["features_pct"])
rows3 = {f"C{i}": mkrow(i) for i in range(15)}
for r_ in rows3.values():
    for k in ("rsi_4h", "cmf_4h", "dist_ema200_1d"):
        r_["mtf"][k] = None
o3 = ev.cross_section(rows3)["C3"]
ok("makro katman tamamen eksik: katman None (nötr), diğerleri çalışır", o3["layers"]["macro"] is None and o3["layers"]["micro"] is not None and o3["available"])
ok("hiçbir özellik yoksa 'available' False", not ev.cross_section({f"D{i}": {"market": "X", "mtf": {}, "price": 1} for i in range(15)})["D3"]["available"])
# piyasa grupları ayrı kesit
mixed = {**{f"K{i}": mkrow(i, "CRYPTO", cmf_15=i / 20.0) for i in range(16)}, **{f"N{i}": mkrow(i, "NASDAQ", cmf_15=i / 20.0) for i in range(16)}, "BX": mkrow(1, "BIST")}
om = ev.cross_section(mixed)
ok("her piyasa kendi kesitinde yüzdelik (ölçek farkı yok)", om["K15"]["features_pct"]["cmf_15"] == om["N15"]["features_pct"]["cmf_15"] == 1.0)
ok("tek varlıklı grup (BIST 1) -> yüzdelik yok, kanıt yok", not om["BX"]["available"])
# ağırlık geçersiz kılma
ow = ev.cross_section(rows, weights_fn=lambda mk: {"cmf_15": -0.5, "volr_5": -0.5, "xr": 0.0, "macd_1h": 0.0, "cmf_1h": 0.0, "rsi_1h": 0.0, "dist_ema20_1h": 0.0,
                                                   "rsi_4h": 0.0, "cmf_4h": 0.0, "dist_ema200_1d": 0.0})
ok("uyarlanmış (işareti ters) ağırlık mikro katmanı çevirir; mod ADAPTIVE", ow["A19"]["layers"]["micro"] < 0 < out["A19"]["layers"]["micro"] and ow["A19"]["weights_mode"] == "ADAPTIVE" and out["A19"]["weights_mode"] == "PRIOR")

# ── muazzam tetik
trg = {f"T{i}": mkrow(i, cmf_15=i / 25.0 - 0.3, volr_5=0.3 + i / 10.0) for i in range(30)}
ot = ev.cross_section(trg)
ok("hacim>=%90 ve CMF>=%70 -> tetik", ot["T29"]["trigger"]["muazzam"] is True)
ok("düşük hacim -> tetik yok", ot["T0"]["trigger"]["muazzam"] is False)
ok("yüksek hacim ama düşük CMF -> tetik yok", ev.cross_section({**trg, "Z": mkrow(5, cmf_15=-0.9, volr_5=9.0)})["Z"]["trigger"]["muazzam"] is False)
xr_rows = {f"X{i}": dict(mkrow(i), xray_ratio=0.5 + i / 10.0) for i in range(30)}
ox = ev.cross_section(xr_rows)
ok("XR aşırı ucu (>=%95) 'tükeniş' uyarısı, olumlu tetik DEĞİL", ox["X29"]["trigger"]["xr_exhaustion"] is True and ox["X29"]["trigger"]["muazzam"] is False)
e_t, e_n = ot["T29"], dict(ot["T29"], trigger=dict(ot["T29"]["trigger"], muazzam=False))
ok("score01: 0-1 aralığında, kompozitle monoton (sıralama değişmez), tetik desteği AYRI", 0.0 <= ev.score01(e_t) <= 1.0 and ev.score01(e_t) == ev.score01(e_n))
cs_sorted = sorted((o for o in ot.values() if o["available"]), key=lambda o: o["composite"])
ok("ölçek açma sıralamayı bozmaz", [ev.score01(o) for o in cs_sorted] == sorted(ev.score01(o) for o in cs_sorted))
ok("tetik desteği yalnız tetik + ölçülmüş piyasa + actionable iken", not ev.boost_active(ot["T29"]) and ev.boost_active({"trigger": {"muazzam": True, "measured": True, "actionable": True}})
   and not ev.boost_active({"trigger": {"muazzam": True, "measured": False, "actionable": True}}) and not ev.boost_active({"trigger": {"muazzam": True, "measured": True, "actionable": False}}))
ok("kripto 'ölçülmüş', NASDAQ/BIST 'ölçülmedi'", ot["T29"]["trigger"]["measured"] is True and ev.cross_section({f"Q{i}": mkrow(i, "NASDAQ", cmf_15=i / 25.0 - 0.3, volr_5=0.3 + i / 10.0) for i in range(30)})["Q29"]["trigger"]["measured"] is False)
calm = {f"W{i}": mkrow(i, cmf_15=i / 25.0, volr_5=0.3 + i / 100.0) for i in range(30)}
ok("mutlak taban: sakin günde (hacim oranı <1.2) en tepedeki bile tetik DEĞİL", ev.cross_section(calm)["W29"]["trigger"]["muazzam"] is False)
ok("min özellik: yalnız XR ile kanıt üretilmez", not ev.cross_section({f"X{i}": {"market": "CRYPTO", "mtf": {}, "xray_ratio": 0.5 + i / 20, "price": 1} for i in range(20)})["X5"]["available"])
# katman paydası: öğrenilen ağırlıklar ~0'a küçülünce katman genliği şişmez
tiny = {f: (0.001 if f != "cmf_15" else 0.001) for f in ev.FEATURES}
big = ev.cross_section(rows)["A19"]["layers"]["micro"]
small = ev.cross_section(rows, weights_fn=lambda mk: tiny)["A19"]["layers"]["micro"]
ok("kanıt yok (ağırlıklar ~0): katman genliği şişmez (payda tabanı)", abs(small) < abs(big) * 0.2, str((big, small)))

# ── özellik laboratuvarı (sentetik panel: 'good' özellik gerçekten öngörücü, 'bad' tersine)
tmp = tempfile.mkdtemp()
lab = FeatureLab(tmp)
now0 = 1_800_000_000.0
syms = [f"S{i}" for i in range(40)]
px = {s: 100.0 for s in syms}
for h in range(0, 140):
    t = now0 + h * 3600
    rows_h = {}
    signal = {s: random.uniform(-1, 1) for s in syms}
    for s in syms:
        rows_h[s] = {"market": "CRYPTO", "price": px[s], "decision_gate": "ALLOW_ENTRY",
                     "mtf": {"cmf_15": signal[s], "volr_5": random.uniform(0, 3), "rsi_4h": 50 + 20 * signal[s]}, "xray_ratio": 1.0}
    lab.record(rows_h, t)
    for s in syms:                                                         # sonraki saatler: cmf_15 pozitif öngörücü, rsi_4h ters
        px[s] *= 1.0 + 0.004 * (rows_h[s]["mtf"]["cmf_15"]) + random.gauss(0, 0.002)
ok("saatlik kayıt: aynı saatte ikinci kayıt reddedilir", lab.record(rows_h, now0 + 139 * 3600 + 60) is False)
ok("kayıtlar birikir", len(lab.snaps) >= 130)
st = lab.stats("CRYPTO", now0 + 139 * 3600)
ok("öngörücü özellik (cmf_15) pozitif IC, ölçülür", st["cmf_15"]["n"] >= MIN_N and st["cmf_15"]["ic"] > 0.1 and st["cmf_15"]["t"] > 3, str(st["cmf_15"]))
ok("rastgele özellik (volr_5) IC ~ 0", abs(st["volr_5"]["ic"]) < 0.1, str(st["volr_5"]))
w = lab.weights("CRYPTO", now0 + 139 * 3600)
ok("uyarlanmış ağırlık: öngörücü özellik ön ağırlığına yakın/artı", w is not None and w["cmf_15"] > 0 and w["cmf_15"] >= 0.7 * 0.35)
ok("rastgele özelliğin ağırlığı ön bilgiye göre ZAYIFLAR (büzülür)", abs(w["volr_5"]) < 0.45 + 1e-9)
ok("rsi_4h (ön işaret -, veri +'yı kanıtlıyor) işareti güçlü kanıtla döner", st["rsi_4h"]["ic"] > 0.1 and w["rsi_4h"] > -0.35, str((st['rsi_4h'], w['rsi_4h'])))
early = FeatureLab(tempfile.mkdtemp())
for h in range(0, 8):
    early.record({s: {"market": "CRYPTO", "price": 100.0, "mtf": {"cmf_15": random.random()}, "xray_ratio": 1.0} for s in syms}, now0 + h * 3600)
ok("yetersiz örnek: uyarlama YOK (ön bilgi, None)", early.weights("CRYPTO", now0 + 20 * 3600) is None)
# gürültüde işaret çevirme YOK (denetçi: saf rastgele panelde cmf_1h ağırlığı +0.3 -> -0.08'e dönmüştü)
noise = FeatureLab(tempfile.mkdtemp())
random.seed(123)
npx = {s: 100.0 for s in syms}
for h in range(0, 200):
    t = now0 + h * 3600
    rows_n = {s: {"market": "CRYPTO", "price": npx[s], "mtf": {"cmf_1h": random.uniform(-1, 1), "rsi_1h": random.uniform(20, 80), "cmf_15": random.uniform(-1, 1)}, "xray_ratio": 1.0} for s in syms}
    noise.record(rows_n, t)
    for s in syms:
        npx[s] *= 1.0 + random.gauss(0, 0.004)
wn = noise.weights("CRYPTO", now0 + 199 * 3600)
sgn_ok = True
for f_, (_, _, sg, wt) in {p_[0]: p_ for p_ in ev.PRIOR}.items():
    if wn and f_ in wn and wn[f_] * sg * wt < 0:
        sgn_ok = False
ok("saf gürültü panelinde HİÇBİR özelliğin ağırlık işareti ters dönmez", wn is None or sgn_ok, str(wn))
ok("IC'ler 4 saatte bir (örtüşmesiz) örneklenir: n <= WINDOW/STRIDE", all(len(noise.ic_series("CRYPTO", f_, now0 + 199 * 3600)) <= 160 // 4 + 1 for f_ in ("cmf_1h", "rsi_1h")))
# bozuk panel dosyası
bad_dir = tempfile.mkdtemp()
import json as _j
for body in ('{"snaps":[{"foo":1}]}', '{"snaps":"x"}', '{"snaps":[null, 5]}', '[1,2]'):
    for _try in range(20):              # Windows: önceki turun os.replace'i dosyayı kısa süre kilitli tutabiliyor (aralıklı PermissionError)
        try:
            with open(os.path.join(bad_dir, "feature_panel.json"), "w", encoding="utf-8") as _fh:
                _fh.write(body)
            break
        except PermissionError:
            import time as _t
            _t.sleep(0.1)
    try:
        bl = FeatureLab(bad_dir)
        ok_ = bl.snaps == [] and bl.weights("CRYPTO", now0) is None and bl.record({s: {"market": "CRYPTO", "price": 1.0, "mtf": {"cmf_15": 0.1}} for s in syms}, now0)
    except Exception as e_:
        ok_ = False
    assert ok_, f"bozuk panel: {body}"
n += 1
print("  ✓ bozuk/yanlış şemalı panel dosyası çökertmez, boş panelle başlar")
def boom_weights(mk):
    raise RuntimeError("öğrenme katmanı bozuk")
ok("weights_fn istisnası: yarış ÇÖKMEZ, ön bilgiye döner", ev.cross_section(rows, weights_fn=boom_weights)["A19"]["weights_mode"] == "PRIOR")
from services.engine import rank_bridge as RB
RB.clear()
RB.publish([{"symbol": "DUP", "market": "CRYPTO", "tier": 2, "mtf": {"composite": 0.7}, "rank_index": 1}, {"symbol": "DUP", "market": "CRYPTO", "tier": 0, "is_reversal": True, "rank_index": 99}], now=time.time())
ok("rank_bridge: DİP AVCISI kopya satırı gerçek satırın mtf/tier'ını EZMEZ", RB._state["rows"]["DUP"]["tier"] == 2 and RB._state["rows"]["DUP"]["mtf"]["composite"] == 0.7)
ok("hedefi henüz çözülmemiş an IC'ye girmez (sızıntı yok)", len(lab.ic_series("CRYPTO", "cmf_15", now0 + 10 * 3600)) <= 7)
lab._save()
lab2 = FeatureLab(tmp)
ok("kalıcılık: yeniden yüklenince panel korunur", len(lab2.snaps) == len(lab.snaps))
ok("DATA_BLOCKED satır panele girmez", not FeatureLab(tempfile.mkdtemp()).record({s: {"market": "CRYPTO", "price": 1.0, "decision_gate": "DATA_BLOCKED", "mtf": {}} for s in syms}, now0))
ok("Spearman: tam sıralı = +1, ters = -1, <20 örnek None", abs(_spearman(list(range(30)), list(range(30))) - 1) < 1e-9 and abs(_spearman(list(range(30)), list(range(30, 0, -1))) + 1) < 1e-9 and _spearman([1, 2, 3], [1, 2, 3]) is None)

# ── TradingView mtf eşlemesi (sütun konumları)
from services.data_ingestion.tradingview_live_client import TradingViewLiveClient, MTF_EXTRA_COLUMNS
cli = TradingViewLiveClient()
# Gerçek sütun uzunluğu: istemci GERÇEK fetch ile çağrılır, gönderilen sütun listesinden ofset doğrulanır (elle sabit ofset DEĞİL)
posted = {}
class _FakeResp:
    status_code = 200
    def json(self): return {"data": []}
class _FakeHTTP:
    def post(self, url, json=None, headers=None):
        posted[url.split("/")[-2]] = len(json["columns"])
        return _FakeResp()
import services.data_ingestion.tradingview_live_client as _T
_T.asset_universe_manager.get_active_tickers = lambda: {"CRYPTO": [], "BIST": [], "NASDAQ": []}
cli.http_client = _FakeHTTP(); cli.last_fetch_time = 0
cli.fetch_live_market_data()
ok("istemci ofsetleri = gönderilen sütun sayısı - ek sütun sayısı (kayma testi)", cli._mtf_off["CRYPTO"] == posted["crypto"] - len(MTF_EXTRA_COLUMNS) and cli._mtf_off["BIST"] == posted["turkey"] - len(MTF_EXTRA_COLUMNS)
   and cli._mtf_off["NASDAQ"] == posted["america"] - len(MTF_EXTRA_COLUMNS) and cli._mtf_off["NASDAQ"] > cli._mtf_off["CRYPTO"], str((cli._mtf_off, posted)))
OFF = dict(cli._mtf_off)
vals = [None] * 120
vals[6], vals[18], vals[27], vals[39], vals[28], vals[29], vals[30] = 44.0, 0.06, 33.0, -0.3, 1.0, 1.5, 99.0
for k, v in enumerate([49.9, 0.07, 1.4, 37.9, -0.23, 80.0, 25.3, 46.7, -0.18, 90.0, 27.5, 1.35]):
    vals[OFF["CRYPTO"] + k] = v
m = cli._mtf(vals, 100.0, "CRYPTO")
ok("mtf eşleme: 15m/1h mevcut sütunlardan", m["rsi_15"] == 44.0 and m["cmf_15"] == 0.06 and m["rsi_1h"] == 33.0 and m["cmf_1h"] == -0.3)
ok("mtf eşleme: macd_1h = (macd-signal)/fiyat*100, dist_ema20", abs(m["macd_1h"] - (1.0 - 1.5) / 100 * 100) < 1e-9 and abs(m["dist_ema20_1h"] - (100 / 99 - 1) * 100) < 1e-4)
ok("mtf eşleme: ek sütunlar 5m / 4h / günlük", m["rsi_5"] == 49.9 and m["volr_5"] == 1.4 and m["rsi_4h"] == 37.9 and m["rsi_1d"] == 46.7 and m["volr_1d"] == 1.35)
ok("mtf eşleme: EMA200 mesafeleri yüzde", abs(m["dist_ema200_4h"] - (100 / 80 - 1) * 100) < 1e-3 and abs(m["dist_ema200_1d"] - (100 / 90 - 1) * 100) < 1e-3)
vals_n = [None] * 120
vals_n[OFF["NASDAQ"] + 3] = 55.0
ok("NASDAQ ofseti (gerçek: pre/post sütunları sonrası) kullanılır", cli._mtf(vals_n, 100.0, "NASDAQ")["rsi_4h"] == 55.0 and cli._mtf(vals_n, 100.0, "CRYPTO")["rsi_4h"] is None)
ok("eksik değer None (uydurma yok)", cli._mtf([None] * 120, 100.0, "CRYPTO")["rsi_1d"] is None and cli._mtf([None] * 120, 100.0, "CRYPTO")["macd_1h"] is None)
ok("ek sütun listesi 14 sütun, sonda", len(MTF_EXTRA_COLUMNS) == 14 and MTF_EXTRA_COLUMNS[0] == "RSI|5")
# ── muazzam kâğıt şeridi kapısı (gerçek borsa emri üretmez; yalnız PAPER + kripto + ölçülmüş/uygulanabilir tetik)
_trg = {"trigger": {"muazzam": True, "measured": True, "actionable": True}}
ok("kâğıt şeridi: PAPER + kripto + ölçülmüş/uygulanabilir tetik -> açık", ev.paper_lane_active("PAPER", "CRYPTO", _trg, "SIDEWAYS_TESTERE"))
ok("kâğıt şeridi: LIVE / SIMULATION modda kapalı", not ev.paper_lane_active("LIVE", "CRYPTO", _trg) and not ev.paper_lane_active("SIMULATION", "CRYPTO", _trg))
ok("kâğıt şeridi: hisse (NASDAQ/BIST) kapalı", not ev.paper_lane_active("PAPER", "NASDAQ", _trg) and not ev.paper_lane_active("PAPER", "BIST", _trg))
ok("kâğıt şeridi: PANIC/CRASH rejiminde kapalı", not ev.paper_lane_active("PAPER", "CRYPTO", _trg, "PANIC_CRASH"))
ok("kâğıt şeridi: uygulanabilir değilse (rütbe) kapalı", not ev.paper_lane_active("PAPER", "CRYPTO", {"trigger": {"muazzam": True, "measured": True, "actionable": False}}))
ok("kâğıt şeridi: ölçülmemiş tetik kapalı", not ev.paper_lane_active("PAPER", "CRYPTO", {"trigger": {"muazzam": True, "measured": False, "actionable": True}}))

print(f"\nTAMAM: {n} kontrol geçti")
