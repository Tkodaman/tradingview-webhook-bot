"""Kayıp analizi + Darwinist koruma + defter doğruluğu (python tests/test_loss_guard.py)"""
import os, sys, time
from types import SimpleNamespace as NS
from datetime import datetime, timezone, timedelta
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


from services.engine import loss_guard as LG, loss_analyzer as LA, history_cleaner as HC

now = time.time()
fmt = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def row(sym, pnl, regime="PANIC_CRASH", market="CRYPTO", age_min=30, reason="Zaman Stopu & 1 Saatlik Podyum Rotasyonu (60 dk)", opened_ago=90, mfe=None):
    return {"symbol": sym, "market_group": market, "pnl_pct": pnl, "is_win": pnl > 0, "closed_at": fmt(now - age_min * 60),
            "opened_at": fmt(now - opened_ago * 60), "market_conditions": {"regime": regime},
            "execution_scenario": {"exit_reason": reason}, "asset_behavior": {"mfe_pct": mfe}, "duration_minutes": 60}


# ── maliyet-duyarlı kazanç
ok("brüt +0.2% kripto (maliyet 0.4%) kazanç DEĞİL", LG.is_net_win(0.2, "CRYPTO") is False)
ok("brüt +0.6% kripto kazanç", LG.is_net_win(0.6, "CRYPTO") is True)
ok("sıfır getiri kazanç DEĞİL (eskiden çıkış>=giriş 'kazanç' sayılıyordu)", LG.is_net_win(0.0, "NASDAQ") is False)

# ── rejim politikası
rows = [row(f"S{i}USDT", -0.8, "PANIC_CRASH", age_min=10 + i) for i in range(20)] + \
       [row(f"T{i}USDT", 0.9, "TRENDING_BULL", age_min=10 + i) for i in range(20)]
st_p, st_b = LG.regime_stats(rows, "PANIC_CRASH", now), LG.regime_stats(rows, "TRENDING_BULL", now)
ok("kriz rejimi beklentisi negatif -> PROBE (keşif sürer, düşük maruziyet)", LG.admission_policy("PANIC_CRASH", st_p)["mode"] == "PROBE" and st_p["avg_net"] < 0)
ok("boğa rejimi pozitif -> NORMAL", LG.admission_policy("TRENDING_BULL", st_b)["mode"] == "NORMAL")
ok("örnek azken kriz rejimi: PROBE", LG.admission_policy("PANIC_CRASH", {"n": 3, "avg_net": None})["mode"] == "PROBE")
ok("örnek azken normal rejim normal", LG.admission_policy("STABLE_TREND", {"n": 3, "avg_net": None})["mode"] == "NORMAL")
d = LG.admission_policy("PANIC_CRASH", st_p)
ok("PROBE: laboratuvar kapanmaz — tier>=2 ve skor>=75 aday keşif için girer", LG.may_enter(d, 2, 80.0, 0) and LG.may_enter(d, 4, 85.0, 0))
ok("PROBE: zayıf skor / tier<2 girmez", not LG.may_enter(d, 1, 90.0, 0) and not LG.may_enter(d, 3, 70.0, 0))
ok("PROBE: piyasa başına en fazla 1 açık (düşük maruziyet)", not LG.may_enter(d, 4, 90.0, 1))
ok("7 günden eski sonuç rejim beklentisine girmez", LG.regime_stats([row("X", -5, age_min=60 * 24 * 10)], "PANIC_CRASH", now)["n"] == 0)

# ── art arda kayıp karantinası
r1 = [row("SUIUSDT", -1.0, age_min=20)]
r2 = [row("SUIUSDT", -1.0, age_min=20), row("SUIUSDT", -1.0, age_min=100)]
c1, c2 = LG.loss_streak_cooldown("SUIUSDT", r1, now), LG.loss_streak_cooldown("SUIUSDT", r2, now)
ok("1 kayıp: 30 dk karantina (kalan > 0)", 0 < c1 <= 1800)
ok("2 art arda kayıp: karantina uzar (60 dk)", c2 > c1 and c2 <= 3600)
ok("kazanç zinciri bozar", LG.loss_streak_cooldown("SUIUSDT", [row("SUIUSDT", 2.0, age_min=10), row("SUIUSDT", -1.0, age_min=60)], now) == 0)
ok("karantina 4 saati aşmaz", LG.loss_streak_cooldown("S", [row("S", -1, age_min=m) for m in (5, 30, 60, 90, 120, 150)], now) <= 4 * 3600)
ok("başka sembol etkilenmez", LG.loss_streak_cooldown("ETHUSDT", r2, now) == 0)

# ── kayıp analizi
data = [row("A", -1.5, reason="Zarar Kes (Stop Loss)"), row("B", 0.1, regime="TRENDING_BULL"), row("C", -0.3, regime="STABLE"),
        row("D", 1.5, regime="TRENDING_BULL"), row("SUIUSDT", -0.9, regime="STABLE", age_min=10, opened_ago=70),
        row("SUIUSDT", -0.9, regime="STABLE", age_min=120, opened_ago=180), row("SUIUSDT", -0.9, regime="STABLE", age_min=200, opened_ago=260),
        row("E", -0.7, regime="STABLE", mfe=1.2)]
a = LA.analyze(data)
ok("net < brüt (maliyet düşülür)", a["net_total_pct"] < a["gross_total_pct"] and a["cost_total_pct"] > 0)
ok("net isabet <= brüt isabet", a["hit_net_pct"] <= a["hit_gross_pct"])
ok("birincil nedenler toplamı = zararlı işlem sayısı", sum(x["n"] for x in a["loss_causes_primary"]) == sum(1 for r in data if LG.net_pct(r) <= 0))
keys = {x["key"] for x in a["loss_causes_primary"]}
ok("STOP_OUT ve TEPE_VERILDI etiketleri", "STOP_OUT" in keys and "TEPE_VERILDI" in keys, str(keys))
ok("tekrarlı giriş etiketi (aynı sembolde 2 önceki kayıp)", "Tekrarlı giriş" in a["loss_causes_multi"], str(a["loss_causes_multi"]))
ok("içgörü metni üretilir", len(a["insights"]) >= 1)
# 25 Eki: örtüşmeyen nedenler + tutar sıralı grafik
d2 = [row("P", -2.0, reason="Zarar Kes (Stop Loss)", mfe=1.0), row("Q", -1.0, reason="Zarar Kes (Stop Loss)"),
      row("R", 0.1, reason="Kâr Kilidi (başa-baş+maliyet stop)", mfe=2.5), row("S", -0.2, reason="Zaman Stopu & Podyum Rotasyonu (180 dk)", mfe=1.0)]
a2 = LA.analyze(d2)
k2 = {x["key"]: x for x in a2["loss_causes_primary"]}
ok("kârdan stopa dönen ayrı (STOP_KARDAN), hiç kâr görmeyen stop STOP_OUT", "STOP_KARDAN" in k2 and k2["STOP_OUT"]["n"] == 1, str(k2.keys()))
ok("kâr kilidi altında dolum ayrı (KILIT_KAYMASI), TEPE değil", "KILIT_KAYMASI" in k2 and k2["TEPE_VERILDI"]["n"] == 1, str(k2.keys()))
ok("nedenler PARA kaybına göre sıralı", [x["key"] for x in a2["loss_causes_primary"]][0] == "STOP_KARDAN")
lb, vals, _tips = LA.chart_series(a2)
ok("grafik değeri net kayıp tutarı (adet değil)", vals[0] == round(abs(k2["STOP_KARDAN"]["net_pct"]), 1) and vals[0] > 1)
ok("veri yokken uydurma yok", LA.analyze([])["n"] == 0 and LA.chart_series({"n": 0})[0] == ["DOĞRULANMIŞ VERİ YOK"])
# bağlam etiketi taban oranıyla: işlemlerin yarısı kriz rejiminde ve iki yarıda da zarar oranı aynıysa lift ~1 (kriz 'neden' değildir)
base = ([row(f"K{i}", -1.0 if i < 8 else 3.0, regime="PANIC_CRASH", age_min=i * 400, opened_ago=i * 400 + 30) for i in range(10)]
        + [row(f"T{i}", -1.0 if i < 8 else 3.0, regime="TRENDING_BULL", age_min=i * 400 + 5, opened_ago=i * 400 + 35) for i in range(10)])
cl = LA.analyze(base)["context_lift"]["KRIZ_REJIMI"]
ok("bağlam lift: eşit zarar oranında ~1", cl["share_of_trades_pct"] == 50.0 and abs(cl["lift"] - 1.0) < 0.01 and cl["evidence"].startswith("yetersiz"), str(cl))
worse = ([row(f"K{i}", -1.0, regime="PANIC_CRASH", age_min=i * 400, opened_ago=i * 400 + 30) for i in range(10)]
         + [row(f"T{i}", -1.0 if i < 2 else 3.0, regime="TRENDING_BULL", age_min=i * 400 + 5, opened_ago=i * 400 + 35) for i in range(10)])
aw = LA.analyze(worse)
ok("bağlam lift: kriz gerçekten kötüyse >1", aw["context_lift"]["KRIZ_REJIMI"]["lift"] > 1.2)
ok("grafik ipucu taban oranını gösterir", any("lift" in t for t in LA.chart_series(aw)[2]))
src = open("services/engine/experience_memory_engine.py", encoding="utf-8").read()
ok("grafik kaynağında rastgele sayı üretimi kalmadı", "random.uniform(" not in src and "random.choice(" not in src and "random.randint(12" not in src)

# ── geçmiş temizliği
hist = [{"id": i, "pos_id": f"p{i}", "symbol": "NEAR_TRY", "entry_price": 249.4, "quantity": 4.3, "reason": "CLOSED_SL",
         "closed_at": "2026-10-14 22:13:11", "net_pnl": -1079.0} for i in range(1, 39)]
hist += [{"id": 100, "pos_id": "POS-A", "symbol": "AAPL", "entry_price": 341.3, "quantity": 1.0, "reason": "RETRY_PENDING_CLOSE", "closed_at": "2026-10-14 23:17:00", "net_pnl": 6.5},
         {"id": 101, "pos_id": "POS-A", "symbol": "AAPL", "entry_price": 341.3, "quantity": 1.0, "reason": "RETRY_PENDING_CLOSE", "closed_at": "2026-10-14 23:24:00", "net_pnl": 6.5},
         {"id": 102, "pos_id": "POS-B", "symbol": "AAPL", "entry_price": 300.0, "quantity": 1.0, "reason": "PARTIAL_TP_LOCK", "closed_at": "2026-10-14 23:24:00", "net_pnl": 1.0},
         {"id": 103, "pos_id": "POS-B", "symbol": "AAPL", "entry_price": 300.0, "quantity": 0.5, "reason": "CLOSED_TP", "closed_at": "2026-10-14 23:30:00", "net_pnl": 2.0}]
ph = HC.find_phantoms(hist)
ok("38 NEAR kopyasından 37'si hayalet (1 korunur)", sum(1 for v in ph.values() if v["rule"] == "K2") == 37 and 1 not in ph)
ok("aynı pos_id ikinci kayıt hayalet (K1)", ph.get(101, {}).get("rule") == "K1" and 100 not in ph)
ok("kısmi kâr kilidi + kapanış (aynı pos_id) kopya SAYILMAZ", 102 not in ph and 103 not in ph)
sm = HC.summarize(hist, ph)
ok("özet: TRY ve USD ayrı", sm["phantom_net_pnl_try"] < -39000 and abs(sm["phantom_net_pnl_usd"] - 6.5) < 1e-6, str(sm))

# ── defter doğruluğu (gerçek LiveTradeManager yöntemleri)
import services.market_feed.live_stream as LS
M = LS.LiveTradeManager
fake = NS(usdtry_rate=0.0, usdtry_ts=0.0, realized_pnl_try=0.0, trade_history=[])
pos_try = NS(symbol="NEAR_TRY", currency="TRY")
ok("kur yokken TRY PnL USD'ye EKLENMEZ (0), TRY defterine yazılır", M._pnl_to_usd(fake, pos_try, -1000.0) == 0.0 and fake.realized_pnl_try == -1000.0)
fake.usdtry_rate, fake.usdtry_ts = 40.0, time.time()
ok("gerçek kurla USD'ye çevrilir", M._pnl_to_usd(fake, pos_try, -1000.0) == -25.0)
fake.usdtry_ts = time.time() - 7200
ok("bayat kur (>1 saat) kullanılmaz", M._pnl_to_usd(fake, pos_try, -400.0) == 0.0)
ok("USD pozisyon aynen", M._pnl_to_usd(fake, NS(symbol="AAPL", currency="USD"), -5.0) == -5.0)
mk = lambda side, px, sl, tp: NS(side=side, current_price=px, stop_loss_price=sl, target_profit_price=tp)
ok("bekleyen kapatma nedeni SL'den çıkarılır", M._infer_close_reason(mk("BUY", 95, 96, 110)) == "CLOSED_SL")
ok("bekleyen kapatma nedeni TP'den çıkarılır", M._infer_close_reason(mk("BUY", 111, 96, 110)) == "CLOSED_TP")
ok("belirsizse CLOSED_PENDING_RETRY (CLOSED ile başlar)", M._infer_close_reason(mk("BUY", 100, 96, 110)).startswith("CLOSED"))
ok("SELL yönü de doğru", M._infer_close_reason(mk("SELL", 105, 104, 90)) == "CLOSED_SL")
tz = LS.TRT
fresh = datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S")
old = (datetime.now(tz) - timedelta(hours=5)).strftime("%Y-%m-%d %H:%M:%S")
fake2 = NS(trade_history=[{"symbol": "PATH", "closed_at": fresh, "reason": "CLOSED_SL"}, {"symbol": "TXN", "closed_at": old, "reason": "CLOSED_SL"}])
ok("yakın zamanda kapanan sembol yeniden içeri alınmaz", M._recently_closed(fake2, "PATH") is True)
ok("5 saat önce kapanan için engel yok", M._recently_closed(fake2, "TXN") is False)


def P(pid, sym, opened):
    return LS.ActivePosition(id=pid, symbol=sym, market="CRYPTO", side="BUY", entry_price=1, current_price=1, quantity=1, nominal_value=1,
                             target_profit_price=2, stop_loss_price=0.5, break_even_trigger_price=1.1, opened_at=opened, source="BINANCE_TR_SYNC")


mgr = NS(positions={"binance_tr_1_NEAR_TRY": P("binance_tr_1_NEAR_TRY", "NEAR_TRY", "2026-10-14T13:15:00"),
                    "binance_tr_2_NEAR_TRY": P("binance_tr_2_NEAR_TRY", "NEAR_TRY", "2026-10-14T13:16:00"),
                    "binance_tr_3_NEAR_TRY": P("binance_tr_3_NEAR_TRY", "NEAR_TRY", "2026-10-14T13:17:00"),
                    "binance_tr_4_SUI_TRY": P("binance_tr_4_SUI_TRY", "SUI_TRY", "2026-10-14T13:18:00")}, save_state=lambda: None)
cnt = M._dedupe_synced_positions(mgr)
sts = {k: v.status for k, v in mgr.positions.items()}
ok("3 NEAR kaydından en eskisi açık kalır, 2 kopya kapanır; SUI etkilenmez",
   cnt == 2 and sts["binance_tr_1_NEAR_TRY"] == "OPEN" and sts["binance_tr_4_SUI_TRY"] == "OPEN" and sts["binance_tr_2_NEAR_TRY"] == "CLOSED_DUPLICATE", str(sts))
live_src = open("services/market_feed/live_stream.py", encoding="utf-8").read()
ok("sabit 249.40 uydurma giriş kaldırıldı", "entry_price = 249.40" not in live_src)
ok("sabit USD/TRY 34.2 kaldırıldı", "USD_TRY_RATE = 34.2" not in open("routers/position_router.py", encoding="utf-8").read())
print(f"\nTAMAM: {n} kontrol geçti")
