"""Tahta kaydedici + yol-bağımlı etiket + gerçek yol + kalıcılık + DEVAM eşiği öğrenmesi (saf birim testleri)."""
import json
import os
import random
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.engine import fair_rank as FR  # noqa: E402
from services.engine import learning_governor as LG  # noqa: E402
from services.engine import outcome_label as OL  # noqa: E402
from services.engine.board_recorder import BoardRecorder  # noqa: E402
from services.engine.persistence import PersistenceTracker, MIN_AGE_S, STRONG_AGE_S  # noqa: E402

N = 0


def ok(name, cond):
    global N
    assert cond, f"FAIL: {name}"
    N += 1


def bars(*hl):
    return [(i * 300000, 100.0, h, l, (h + l) / 2) for i, (h, l) in enumerate(hl)]


FLAT = [(101, 99.5)] * 36

# ── etiket (yol-bağımlı) ──
ok("TP: net hedefi gören mum", OL.label_path(100, bars(*([(101, 99.5)] * 5), (104.3, 100), *FLAT[:30]))["outcome"] == "TP")
ok("TP eşiği = hedef + maliyet (104.2)",
   OL.label_path(100, bars((104.1, 100), *FLAT[:35]))["outcome"] != "TP" and OL.label_path(100, bars((104.25, 100), *FLAT[:35]))["outcome"] == "TP")
ok("SL önce", OL.label_path(100, bars((100.5, 97.9), (105, 100), *FLAT[:34]))["outcome"] == "SL")
r = OL.label_path(100, bars((105, 97.5), *FLAT[:35]))
ok("aynı mumda ikisi: muhafazakâr SL + ambiguous", r["outcome"] == "SL" and r["ambiguous"] is True)
r = OL.label_path(100, bars(*FLAT))
ok("zaman aşımı net = kapanış - maliyet", r["outcome"] == "TIMEOUT" and abs(r["net_pct"] - (((101 + 99.5) / 2 / 100 - 1) * 100 - 0.2)) < 1e-6)
ok("yetersiz mum -> None (uydurma yok)", OL.label_path(100, bars(*[(101, 99.5)] * 5)) is None and OL.label_path(0, bars(*FLAT)) is None)
ok("SL net = -(SL+maliyet)", OL.label_path(100, bars((100, 97), *FLAT[:35]))["net_pct"] == -2.2)

# ── istatistik ──
ok("başabaş isabet", abs(OL.breakeven_hit_rate(4.0, 2.0, 0.2) - 2.2 / 6.2) < 1e-9)
ok("Wilson alt sınır: küçük n daha temkinli", OL.wilson_lower(5, 10) < OL.wilson_lower(500, 1000) < 0.5)
ok("Wilson n=0", OL.wilson_lower(0, 0) is None)
rows = [{"symbol": "A", "phase": "X", "ts": 0}, {"symbol": "A", "phase": "X", "ts": 600}, {"symbol": "A", "phase": "X", "ts": 2000},
        {"symbol": "A", "phase": "Y", "ts": 10}, {"symbol": "B", "phase": "X", "ts": 5}]
ok("seyreltme: aynı sembol+faz 30 dk içinde tek",
   [(r["symbol"], r["phase"], r["ts"]) for r in OL.thin(rows)] == [("A", "X", 0), ("B", "X", 5), ("A", "Y", 10), ("A", "X", 2000)])
agg = OL.aggregate([{"outcome": "TP", "net_pct": 4.0}, {"outcome": "SL", "net_pct": -2.2}, {"outcome": "TIMEOUT", "net_pct": 0.3}], lambda r: "g")["g"]
ok("aggregate", agg["n"] == 3 and agg["tp"] == 1 and agg["hit_pct"] == 33.3 and abs(agg["avg_net_pct"] - 0.7) < 1e-9)

# ── gerçek yol (EMA200 duvarı) ──
ok("duvar yok: ATR payı", FR.real_runway(2.0) == {"room": 4.4, "vol_room": 4.4, "wall": None, "wall_ema": None, "wall_swing": None, "src": "ATR"})
rr = FR.real_runway(3.0, dist_ema200_4h=-1.5, dist_ema200_1d=5.0)
ok("fiyat 4s EMA200 altında %1.5: yol duvara kadar", rr["room"] == 1.5 and rr["wall"] == 1.5)
ok("EMA200 üstünde (kırılmış): duvar yok", FR.real_runway(3.0, 2.0, 8.0)["wall"] is None)
ok("uzak duvar (>12%) yok sayılır", FR.real_runway(3.0, -20.0, None)["wall"] is None)
ok("iki duvarın yakını", FR.real_runway(5.0, -6.0, -3.0)["wall"] == 3.0)
ok("ölçülemeyen veri ceza değil", FR.real_runway(2.0, None, None)["room"] == 4.4 and FR.real_runway(None)["room"] == 0.0)

# ── DEVAM eşik düğmesi ──
ok("varsayılan 0.5 = %8 / RSI 66 / 1.6x / yol 3", FR.cont_limits(0.5) == {"max_chg": 8.0, "max_rsi": 66.0, "accel_scale": 1.6, "min_runway": 3.0})
ok("sıkı < gevşek", FR.cont_limits(0)["max_chg"] < FR.cont_limits(1)["max_chg"] and FR.cont_limits(0)["min_runway"] > FR.cont_limits(1)["min_runway"])
ok("sınır dışı slack kırpılır", FR.cont_limits(5) == FR.cont_limits(1) and FR.cont_limits(-1) == FR.cont_limits(0) and FR.cont_limits("x") == FR.cont_limits(0.5))
base = dict(chg_pct=7.0, rsi=64.0, peak_drawdown_pct=0.5, pos_in_candle=0.8, runway_pct=4.0, vol_ratio=1.8, cmf=0.06, xray_ratio=1.5,
            is_green_candle=True, is_trap=False, tape_block=False, accel_wide=False)
ok("orta eşikte DEVAM", FR.is_continuation(**base, limits=FR.cont_limits(0.5)))
ok("sıkı eşikte aynı aday DEVAM değil (öğrenme sıkılaştırınca elenir)", not FR.is_continuation(**base, limits=FR.cont_limits(0.0)))

# ── kalıcılık ──
pt = PersistenceTracker()
t0 = 1000.0
ok("ilk tur: yaş 0, bonus yok", pt.touch("AAA", True, t0) == {"age_s": 0.0, "ready": False, "bonus": 0.0})
ok("120 sn: hazır +2", pt.touch("AAA", True, t0 + MIN_AGE_S)["bonus"] == 2.0)
ok("300 sn: güçlü +3", pt.touch("AAA", True, t0 + STRONG_AGE_S)["bonus"] == 3.0)
ok("uygun değilse seri sıfırlanır", pt.touch("AAA", False, t0 + 310)["age_s"] == 0.0 and pt.touch("AAA", True, t0 + 320)["age_s"] == 0.0)
pt.touch("BBB", True, 0.0)
pt.touch("BBB", True, 100.0)
ok("180 sn görünmezlik seriyi bitirir", pt.touch("BBB", True, 100.0 + 181.0)["age_s"] == 0.0)
pt = PersistenceTracker()
pt.touch("C", True, 0.0)
pt.note_rank("C", 6)
pt.touch("C", True, 130.0)
ok("sıra iyileşti (6->3): delta +3, hazır", pt.note_rank("C", 3) == 3 and pt.state("C", 130.0)["entry_ready"] is True)
ok("sıra kötüleşti (6->9): hazır değil", pt.note_rank("C", 9) == -3 and pt.state("C", 130.0)["entry_ready"] is False)
ok("seri yok -> None", pt.note_rank("ZZZ", 1) is None and pt.state("ZZZ")["entry_ready"] is False)

# ── kaydedici ──
d = tempfile.mkdtemp()
rec = BoardRecorder(os.path.join(d, "b.jsonl"), interval_s=300, top_n=2)


def mk(s, rank, pod=False, mkt="CRYPTO", gate="ALLOW_ENTRY", price=1.0, **kw):
    return dict(symbol=s, market=mkt, rank_index=rank, podium_eligible=pod, decision_gate=gate, price=price, momentum_phase="ACCUMULATION", **kw)


items = [mk("A", 1), mk("B", 2), mk("C", 3), mk("D", 9, pod=True), mk("E", 1, mkt="NASDAQ"), mk("F", 1, gate="DATA_BLOCKED"), mk("G", 1, price=0.0),
         mk("H", 1, is_reversal=True, mtf_raw={"chg_4h": 1.5})]
ok("seçim: üst-N + podyum-uygun, yalnız kripto/izinli/fiyatlı/gerçek", sorted(i["symbol"] for i in rec.select(items)) == ["A", "B", "D"])
ok("yazma sayısı", rec.maybe_record(items, now=1000.0) == 3)
ok("aralık dolmadan yazmaz", rec.maybe_record(items, now=1100.0) == 0 and rec.maybe_record(items, now=1301.0) == 3)
lines = [json.loads(x) for x in open(rec.path, encoding="utf-8")]
ok("satır alanları", len(lines) == 6 and lines[0]["symbol"] == "A" and lines[0]["phase"] == "ACCUMULATION" and "runway_real" in lines[0] and lines[0]["ts"] == 1000.0)
rec2 = BoardRecorder(os.path.join(d, "bad", "\0x"), interval_s=0)
ok("yazma hatası sessiz (0)", rec2.maybe_record(items, now=5.0) == 0)
rec3 = BoardRecorder(os.path.join(d, "r.jsonl"), interval_s=0, max_bytes=10)
rec3.maybe_record(items, now=1.0)
rec3.maybe_record(items, now=2.0)
ok("boyut sınırı: döner (.1)", os.path.exists(os.path.join(d, "r.jsonl.1")))


# ── öğrenme yöneticisi: DEVAM eşiği ──
def picks(phase, nets, probe=False):
    return [{"learn": True, "net_pct": x, "probe": probe, "feat": {"phase": phase}} for x in nets]


rnd = random.Random(1)
good = [rnd.gauss(0.8, 0.5) for _ in range(30)]
bad = [rnd.gauss(-0.8, 0.5) for _ in range(30)]
norm = [rnd.gauss(0.0, 0.5) for _ in range(30)]
v, ev = LG.tune_cont_slack(0.5, picks("CONTINUATION", bad) + picks("ACCUMULATION", norm))
ok("DEVAM anlamlı kötü -> sıkılaşır", v == 0.45 and "sıkılaşır" in ev["why"])
v, ev = LG.tune_cont_slack(0.5, picks("CONTINUATION", good) + picks("ACCUMULATION", norm))
ok("DEVAM anlamlı iyi -> gevşer", v == 0.55)
v, ev = LG.tune_cont_slack(0.5, picks("CONTINUATION", bad[:5]) + picks("ACCUMULATION", norm))
ok("az örnek -> değişmez", v is None and ev["why"] == "yetersiz kanıt")
v, ev = LG.tune_cont_slack(0.0, picks("CONTINUATION", bad) + picks("ACCUMULATION", norm))
ok("alt sınırda daha fazla sıkılaşmaz", v is None)
v, ev = LG.tune_cont_slack(0.5, picks("CONTINUATION", bad, probe=True) + picks("ACCUMULATION", norm))
ok("probe kayıtları sayılmaz", v is None)
v, ev = LG.tune_cont_slack(0.5, picks(None, bad) + picks(None, norm))
ok("faz bilgisi olmayan eski kayıtlar sayılmaz", v is None and ev["n_cont"] == 0)

# ══════════════ SÜREKLİ ÖĞRENME: duvar önbelleği, ızgara etiketi, hücre/çıkış öğrenmesi, toplama, yönetici ══════════════
from services.engine import board_learner as BL  # noqa: E402
from services.engine import early_signal as ES  # noqa: E402
from services.engine import learned_params as LP  # noqa: E402
from services.engine import wall_cache as WC  # noqa: E402
from services.risk_engine import dynamic_exit as DX  # noqa: E402
from services.risk_engine import exit_policies as XP  # noqa: E402

# ── salınım duvarı ──
H = [100, 101, 103, 102, 101, 100, 101, 102, 101, 100]
ok("pivot tepeleri", WC.pivot_highs(H) == [103, 102])
ok("en yakın pivot (fiyat 101.5 -> 102 yakın)", WC.nearest_wall_pct(101.0, H) == round((102 / 101.0 - 1) * 100, 3))
ok("pivot yok -> 48 sa zirvesi", WC.nearest_wall_pct(100.0, [100, 100.5, 101, 101.5, 102]) == 2.0)
ok("fiyat zirvenin üstünde -> duvar yok", WC.nearest_wall_pct(110.0, H) is None)
ok("uzak (>12%) duvar yok sayılır", WC.nearest_wall_pct(80.0, H) is None)
ok("hatalı girdi", WC.nearest_wall_pct(0, H) is None and WC.nearest_wall_pct(100, []) is None)
calls = []
wc = WC.WallCache(fetch_fn=lambda s: calls.append(s) or [100, 101, 103, 102, 101, 100, 101, 102, 101, 100], autostart=False)
ok("önbellek yokken get None (ağ beklenmez)", wc.get("AAAUSDT", 101.0, now=0.0) is None)
ok("request kuyruğa alır, tekrar almaz", wc.request("aaausdt", now=0.0) is True and wc.request("AAAUSDT", now=0.0) is False)
ok("process_one işler", wc.process_one(now=0.0) == "AAAUSDT" and calls == ["AAAUSDT"] and wc.get("AAAUSDT", 101.0, now=10.0) is not None)
ok("TTL dolmadan yeniden istenmez, dolunca istenir", wc.request("AAAUSDT", now=100.0) is False and wc.request("AAAUSDT", now=700.0) is True)
ok("bayat (2xTTL) veri kullanılmaz", wc.get("AAAUSDT", 101.0, now=5000.0) is None)
def _boom_fetch(s):
    raise RuntimeError("ağ yok")


wc_bad = WC.WallCache(fetch_fn=_boom_fetch, autostart=False)
wc_bad.request("ZZZUSDT", now=0.0)
wc_bad.process_one(now=0.0)
ok("hata: geri çekilme (5 dk) ve veri yok", wc_bad.get("ZZZUSDT", 1.0, now=1.0) is None and wc_bad.request("ZZZUSDT", now=100.0) is False and wc_bad.request("ZZZUSDT", now=400.0) is True)
rr = FR.real_runway(5.0, None, None, swing_wall_pct=2.0)
ok("salınım duvarı yolu kısaltır, EMA duvarı yok", rr["room"] == 2.0 and rr["wall_ema"] is None and rr["wall_swing"] == 2.0 and rr["src"] == "ATR+SWING")
rr = FR.real_runway(5.0, -3.0, None, swing_wall_pct=2.0)
ok("iki tür duvar: en yakın; EMA ayrı tutulur", rr["wall"] == 2.0 and rr["wall_ema"] == 3.0 and rr["src"] == "ATR+EMA200+SWING")
ok("geçersiz salınım duvarı (>12 / <0.3) yok sayılır", FR.real_runway(5.0, None, None, 20.0)["wall_swing"] is None and FR.real_runway(5.0, None, None, 0.1)["wall_swing"] is None)

# ── ızgara etiketi ──
b = bars((101, 99.9), (104.5, 100), *FLAT[:34])
g = OL.label_grid(100, b)
ok("ızgara: 12 çift", len(g) == 12 and g["4_2"][0] == "TP" and g["6_2"][0] == "TO" and g["3_1.5"][0] == "TP")
ok("ızgara: yetersiz mum -> None", OL.label_grid(100, bars(*[(101, 99.5)] * 5)) is None)
ok("ızgara net değerleri", g["4_2"][1] == 4.0 and g["3_1.5"][1] == 3.0)

# ── hücre öğrenmesi ──
def lab(phase, outs, persist="<2dk", runway="3-5", sess="abd", tape="NEUTRAL", podium=True, ts0=1_760_000_000, step=5400):
    rows = []
    for i, o in enumerate(outs):
        net = {"TP": 4.0, "SL": -2.2, "TO": 0.0}[o]
        rows.append({"ts": ts0 + i * step, "sym": f"S{i}", "phase": phase, "podium": podium, "dims": {"phase": phase, "persist": persist, "runway": runway, "sess": sess, "tape": tape},
                     "grid": {"4_2": [o, net], "5_2": ["TO", net - 0.5] if o != "TP" else ["TP", 5.0]}})
    return rows


good_l = lab("ACCUMULATION", ["TP"] * 24 + ["SL"] * 6, step=10800)            # %80 isabet
bad_l = lab("CONTINUATION", ["SL"] * 28 + ["TP"] * 2, step=10800)             # %7 isabet
mid_l = lab("PULLBACK", ["TP"] * 11 + ["SL"] * 19, step=10800)                # ~%37: başabaş (35.5) civarı = belirsiz
adj, ev = BL.learn_cells(good_l + bad_l + mid_l)
ok("kanıtlı iyi hücre +2", adj.get("phase=ACCUMULATION") == BL.ADJ_GOOD)
ok("kanıtlı kötü hücre -3", adj.get("phase=CONTINUATION") == BL.ADJ_BAD)
ok("belirsiz hücre ayar almaz", "phase=PULLBACK" not in adj)
adj2, _ = BL.learn_cells(lab("X", ["SL"] * 20))
ok("n<30: ayar yok (gürültü)", adj2 == {})
# bağımsızlık: aynı çöküşün 72 satırı (3 saat, 1 gün) kanıt sayılmaz (canlıda phase=PANIC_DUMP +2 böyle doğmuştu)
episode = lab("PANIC_DUMP", ["TP"] * 72, step=150)                     # 72 satır, 150 sn arayla = 3 saat
adj_e, ev_e = BL.learn_cells(episode)
ok("tek olay hücresi (3 saat/1 gün) ayar almaz", "phase=PANIC_DUMP" not in adj_e and "phase=PANIC_DUMP" in ev_e["thin_cells"])
spread = lab("PANIC_DUMP", ["TP"] * 72, step=3600 * 1.0)               # 72 saat, 3 gün: aynı satırlar bağımsız yayılınca geçerli
adj_s, ev_s = BL.learn_cells(spread)
ok("aynı kanıt 8+ saate/2+ güne yayılınca ayar alır", adj_s.get("phase=PANIC_DUMP") == BL.ADJ_GOOD and ev_s["cells"]["phase=PANIC_DUMP"]["days"] >= 3)
thin3 = lab("PANIC_DUMP", ["TP"] * 72, step=3600.0 * 0.5)               # 36 saat, 2 gün: kanıt kapısı (>=3 gün) geçmez
ok("2 güne yayılan kanıt ayar almaz (>=3 gün + küme t kapısı)", "phase=PANIC_DUMP" not in BL.learn_cells(thin3)[0])
rng_rows = lab("NOISE", ["TP", "SL"] * 36, step=3600.0)               # 72 satır/3 gün ama sonuçlar dönüşümlü: küme t barajı geçmez
ok("gürültü hücresi (küme t < baraj) ayar almaz", "phase=NOISE" not in BL.learn_cells(rng_rows)[0])
adj3, _ = BL.learn_cells(lab("X", ["SL"] * 40, runway="?"))
ok("ölçülemeyen ('?') hücre ayar almaz", not any(k.endswith("=?") for k in adj3) and "phase=X" in adj3)
ok("hücre puanı toplamı sınırlı [-6,+4]", BL.cell_points({"phase": "A", "persist": "B", "runway": "C", "sess": "D", "tape": "E"},
                                                      {"phase=A": -3, "persist=B": -3, "runway=C": -3, "sess=D": -3, "tape=E": -3}) == -6.0
   and BL.cell_points({"phase": "A", "persist": "B"}, {"phase=A": 2, "persist=B": 2, "x": 5, "runway=?": 9}) == 4.0)
ok("hücre puanı hata = 0", BL.cell_points({"phase": "A"}, {"phase=A": "bozuk"}) == 0.0)
d = BL.dims_of({"phase": "CONTINUATION", "persist_s": 130, "runway_real": 6.0, "tape": "RISK_ON", "ts": 1760000000})
ok("boyutlar", d["phase"] == "CONTINUATION" and d["persist"] == "2-5dk" and d["runway"] == "5-7" and d["tape"] == "RISK_ON")
ok("eksik alan '?'", BL.dims_of({"ts": 0})["runway"] == "?" and BL.dims_of({"ts": 0})["persist"] == "?")
DAY = 1760000000 - (1760000000 % 86400)      # 00:00 UTC = 03:00 TSİ
ok("seans (TSİ)", BL.session_of(DAY) == "gece" and BL.session_of(DAY + 5 * 3600) == "sabah" and BL.session_of(DAY + 10 * 3600) == "öğle" and BL.session_of(DAY + 14 * 3600) == "abd")

# ── çıkış çifti öğrenmesi ──
def grid_rows(n, better_pair=None, gain=0.5, seed=3, step=3600.0):
    rr_ = random.Random(seed)
    out = []
    for i_ in range(n):
        base = rr_.gauss(0.0, 1.0)
        g_ = {OL.pair_key(tp, sl): ["TO", base + rr_.gauss(0.0, 0.05)] for tp in OL.GRID_TP for sl in OL.GRID_SL}
        g_["4_2"] = ["TO", base]
        if better_pair:
            g_[better_pair] = ["TP", base + gain + rr_.gauss(0.0, 0.1)]
        out.append({"ts": 1_760_000_000 + i_ * step, "grid": g_})
    return out


new, ev = BL.learn_exit_scales(grid_rows(80, "5_2.5"), 1.0, 1.0, (0.7, 1.5), (0.7, 1.3))
ok("anlamlı iyi çift: ölçekler 0.1 adımla ona doğru", new == (1.1, 1.1))
new2, _ = BL.learn_exit_scales(grid_rows(80, "5_2.5"), 1.25, 1.25, (0.7, 1.5), (0.7, 1.3))
ok("hedefe ulaşınca durur", new2 is None)
new3, ev3 = BL.learn_exit_scales(grid_rows(80), 1.0, 1.0, (0.7, 1.5), (0.7, 1.3))
ok("fark yoksa ve ölçek 1.0 ise değişmez", new3 is None and "iyi çift yok" in ev3["why"])
new4, ev4 = BL.learn_exit_scales(grid_rows(30, "5_2.5"), 1.0, 1.0, (0.7, 1.5), (0.7, 1.3))
ok("az örnek -> değişmez", new4 is None and "yetersiz" in ev4["why"])
new5, _ = BL.learn_exit_scales(grid_rows(80, "6_1.5", 0.8), 1.4, 0.75, (0.7, 1.5), (0.7, 1.3))
ok("ölçek sınırları aşılmaz", new5 == (1.5, 0.7) or (new5[0] <= 1.5 and new5[1] >= 0.7))
# kanıtsız ölçek kalıcı olmaz: anlamlı çift yoksa 1.0'a dönülür (canlıda 1.5/1.25 tek olaydan doğmuş ve geri alınmıyordu)
new6, ev6 = BL.learn_exit_scales(grid_rows(80), 1.5, 1.25, (0.7, 1.5), (0.7, 1.3))
ok("kanıt yoksa ölçekler 1.0'a doğru adım atar", new6 == (1.4, 1.15) and "1.0'a dönüyor" in ev6["why"])
new7, _ = BL.learn_exit_scales(grid_rows(80), 0.8, 0.9, (0.7, 1.5), (0.7, 1.3))
ok("1.0 altı ölçek de 1.0'a döner", new7 == (0.9, 1.0))
# tek olay (80 satır, 3 saat): satır t'si yüksek ama bağımsız kanıt yok -> çift seçilmez, ölçek geri döner
new8, ev8 = BL.learn_exit_scales(grid_rows(80, "6_2.5", 0.7, step=130.0), 1.5, 1.25, (0.7, 1.5), (0.7, 1.3))
ok("tek olay (3 saat/1 gün) kanıt sayılmaz", new8 == (1.4, 1.15) and ev8["pairs"]["6_2.5"]["hours"] <= 4)
ok("DEVAM karşılaştırma satırları yalnız podyum-uygun", len(BL.as_cont_rows(lab("A", ["TP"] * 3) + lab("B", ["SL"] * 2, podium=False))) == 3)

# ── toplama (sahte Binance) ──
d2 = tempfile.mkdtemp()
snap = os.path.join(d2, "snap.jsonl")
T0 = 1_000_000.0
with open(snap, "w", encoding="utf-8") as fh:
    for i in range(6):
        fh.write(json.dumps({"ts": T0 + i * 300, "symbol": "AAAUSDT", "phase": "ACCUMULATION", "price": 100.0, "podium": True, "rank": 1, "persist_s": 0, "runway_real": 4.0, "tape": "NEUTRAL"}) + "\n")
    fh.write(json.dumps({"ts": T0 + 60, "symbol": "BBBUSDT", "phase": "PULLBACK", "price": 50.0, "podium": False}) + "\n")
    fh.write(json.dumps({"ts": T0 + 99999, "symbol": "NEWUSDT", "phase": "X", "price": 5.0}) + "\n")      # henüz süresi dolmadı
fetched = []


def fake_fetch(sym, ts, n):
    fetched.append(sym)
    px = 100.0 if sym == "AAAUSDT" else 50.0
    return [(int(ts * 1000) + i * 300000, px, px * 1.001, px * 0.999, px) for i in range(n)]


lrn = BL.BoardLearner(snap, os.path.join(d2, "labels.jsonl"), os.path.join(d2, "state.json"), fake_fetch)
NOW = T0 + 99999 + 3 * 3600
res = lrn.collect(now=NOW)
ok("toplama: seyreltilmiş etiketleme (AAA tek, BBB tek)", res["labeled"] == 2 and res["failed"] == 0 and sorted(fetched) == ["AAAUSDT", "BBBUSDT"])
ok("toplama: süresi dolmayan örnek etiketlenmez", "NEWUSDT" not in fetched)
labs = lrn.read_labels()
ok("etiket satırı: ızgara + boyutlar + taban sonuç", len(labs) == 2 and len(labs[0]["grid"]) == 12 and labs[0]["out"] == "TO" and labs[0]["dims"]["phase"] == "ACCUMULATION")
_a = [l for l in labs if l["sym"] == "AAAUSDT"][0]
ok("etiket satırı: çıkıştan bağımsız tam yol (mfe/mae %0,1, ham getiri 0) + belirsizlik bayrağı",
   _a["mfe"] == 0.1 and _a["mae"] == -0.1 and _a["ret"] == 0.0 and _a["amb"] is False)
ok("ikinci tur: aynı örnekler tekrar etiketlenmez (filigran)", lrn.collect(now=NOW)["labeled"] == 0)
lrn2 = BL.BoardLearner(snap, os.path.join(d2, "labels.jsonl"), os.path.join(d2, "state.json"), fake_fetch)
ok("durum diskten yüklenir (yeniden başlatma)", lrn2.state["watermark"] > 0 and lrn2.collect(now=NOW)["labeled"] == 0)


def boom(sym, ts, n):
    raise RuntimeError("ağ yok")


lrn3 = BL.BoardLearner(snap, os.path.join(d2, "l3.jsonl"), os.path.join(d2, "s3.json"), boom)
r3 = lrn3.collect(now=NOW)
ok("ağ çökünce filigran ilerlemez (örnek kaybı yok)", lrn3.state["watermark"] == 0.0 and r3["labeled"] == 0 and r3["failed"] == 2 and "filigran" in r3.get("note", ""))

# ── öğrenilmiş parametreler ──
d3 = tempfile.mkdtemp()
LP.set_path(os.path.join(d3, "lg.json"))
with open(LP.PATH, "w", encoding="utf-8") as fh:
    json.dump({"params": {"cell_adj": {"phase=A": -3, "phase=B": 99, "phase=C": "x", "phase=D": 2.0}, "exit_tp_scale": 9.0}}, fh)
LP.invalidate()
ok("cell_adj: sınır dışı/bozuk değerler elenir", LP.get_cell_adj() == {"phase=A": -3.0, "phase=D": 2.0})
ok("exit_tp_scale sınırlanır", LP.get("exit_tp_scale", 1.0) == 1.5)
ok("exit_plan öğrenilmiş ölçeği uygular (sl*1.0 tp*1.5, tp>=1.6sl korunur)", ES.exit_plan(2.0, "CRYPTO")["tp_pct"] > 0)
with open(LP.PATH, "w", encoding="utf-8") as fh:
    json.dump({"params": {}}, fh)
LP.invalidate()
p1 = ES.exit_plan(2.0, "CRYPTO")
with open(LP.PATH, "w", encoding="utf-8") as fh:
    json.dump({"params": {"exit_tp_scale": 1.2, "exit_sl_scale": 1.0}}, fh)
LP.invalidate()
p2 = ES.exit_plan(2.0, "CRYPTO")
ok("tp ölçeği tp'yi büyütür, sl değişmez", p2["tp_pct"] > p1["tp_pct"] and p2["sl_pct"] == p1["sl_pct"])
LP.set_path(os.path.join(os.getcwd(), "data", "learning_governor.json"))

# ── DYN_HALF (yarım kademe) ──
ok("ladder_due oran parametresi", abs(DX.ladder_due(100.0, 98.0, 102.0, False, 0.5) - 0.5) < 1e-9 and abs(DX.ladder_due(100.0, 98.0, 102.0, False) - 1 / 3) < 1e-9)
ok("DYN_HALF yarışta ve politika seçeneklerinde", "DYN_HALF" in DX.POLICIES and "DYN_HALF" in LP.CHOICES["live_policy"] and DX.POLICY_FEATURES["DYN_HALF"]["ladder_frac"] == 0.5)
race = XP.PolicyRace(100.0, 4.0, 2.0, 1.5, 3, "NEUTRAL", 180, 0.2)
for i, px in enumerate([100.5, 101.0, 102.1, 102.6, 101.5, 100.8, 100.0]):
    race.step(px, 10.0 * (i + 1), {"atr_pct_now": 1.5, "tape_now": "NEUTRAL"})
rs = race.results(100.0)
ok("DYN_HALF kademede yarısını satar, DYN_PLUS üçte birini", rs["DYN_HALF"]["rung"] and rs["DYN_PLUS"]["rung"] and rs["DYN_HALF"]["pnl_pct"] != rs["DYN_PLUS"]["pnl_pct"])

# ── yönetici: hücre + çıkış ölçeği + DEVAM(etiket) otomatik ──
from services.engine.learning_governor import LearningGovernor  # noqa: E402
d4 = tempfile.mkdtemp()
lrn4 = BL.BoardLearner(os.path.join(d4, "s.jsonl"), os.path.join(d4, "l.jsonl"), os.path.join(d4, "st.json"), fake_fetch)
with open(lrn4.label_path, "w", encoding="utf-8") as fh:
    for r_ in good_l + bad_l + mid_l + grid_rows(0):
        fh.write(json.dumps(r_) + "\n")
BL.board_learner, orig_bl = lrn4, BL.board_learner
import services.engine.learning_governor as LGmod  # noqa: E402
gov = LearningGovernor(os.path.join(d4, "gov.json"))
decisions = []
gov._learn_board(lrn4.read_labels(), gov.state["params"], decisions, 123.0)
ok("yönetici: hücre ayarları parametreye yazıldı", gov.state["params"]["cell_adj"].get("phase=CONTINUATION") == -3.0 and any("cell_adj" in x for x in decisions))
ok("yönetici: değişim kanıtıyla geçmişe yazıldı", any(h["param"] == "cell_adj" and "changed" in h["evidence"] for h in gov.state["history"]))
decisions2 = []
gov._learn_board(lrn4.read_labels(), gov.state["params"], decisions2, 124.0)
ok("yönetici: kanıt aynıysa tekrar yazmaz (kararlı)", not any("cell_adj" in x for x in decisions2))
BL.board_learner = orig_bl

# ── likidite katmanı etiketi (ince $2M-$5M ayrı dilim) ──
from services.data_ingestion.asset_universe_manager import asset_universe_manager as _aum  # noqa: E402
from services.engine.board_recorder import row_of  # noqa: E402
import importlib.util as _ilu  # noqa: E402
_spec = _ilu.spec_from_file_location("board_outcome_report", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "board_outcome_report.py"))
_rep = _ilu.module_from_spec(_spec)
_spec.loader.exec_module(_rep)
_old_members = _aum.thin_members
_aum.thin_members = {"BINANCE:KMNOUSDT"}
ok("kayıt: ince katman sembolü thin=True", row_of({"symbol": "kmnousdt", "price": 1.0}, 1.0)["thin"] is True)
ok("kayıt: ana havuz sembolü thin=False", row_of({"symbol": "BTCUSDT", "price": 1.0}, 1.0)["thin"] is False)
_aum.thin_members = _old_members
_dim = _rep.DIMS["likidite katmanı"]
ok("rapor: dilim etiketleri", _dim({"thin": True}) == "ince $2-5M" and _dim({"thin": False}) == "ana $5M+" and _dim({}) == "kayıt yok")

print(f"TAMAM: {N} kontrol geçti")
