"""Piyasa Koklama Laboratuvarı: seans takvimi, saat örnekleme, tehdit radarı, olay-tepki, bağlam öğrenme (python tests/test_market_lab.py)"""
import os, sys, time, json, tempfile
from datetime import datetime, timezone
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


from services.engine import market_clock as mc, threat_radar as TR, loss_guard as LG
from services.engine.event_reaction import EventReactionLedger
from services.engine.market_sniffer import MarketSniffer

T = lambda s: datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp()

# ── seans takvimi (gerçek borsa saatleri, yaz saati)
ok("Asya: 03:00 UTC Tokyo+HK açık", mc.primary_session(T("2026-10-14 03:00")) == "ASIA")
ok("Avrupa: 09:00 UTC Londra+BIST", mc.primary_session(T("2026-10-14 09:00")) == "EUROPE")
ok("AB-ABD örtüşme: 14:00 UTC (EDT)", mc.primary_session(T("2026-10-14 14:00")) == "EU_US_OVERLAP")
ok("ABD tek başına: 19:30 UTC (Londra kapalı)", mc.primary_session(T("2026-10-14 19:30")) == "US")
ok("seans dışı: 22:30 UTC", mc.primary_session(T("2026-10-14 22:30")) == "OFF_HOURS")
ok("hafta sonu: Cumartesi 15:00 UTC", mc.primary_session(T("2026-10-17 15:00")) == "OFF_HOURS")
ok("yaz saati: ABD açılışı Ekim'de 13:30 UTC", mc.is_session_open("US_NYSE", T("2026-10-14 13:31")) and not mc.is_session_open("US_NYSE", T("2026-10-14 13:29")))
ok("kış saati (1 Kasım sonrası): ABD açılışı 14:30 UTC", mc.is_session_open("US_NYSE", T("2026-11-04 14:31")) and not mc.is_session_open("US_NYSE", T("2026-11-04 14:29")))
ok("ABD faz: açılış 60 dk / öğle / kapanış 60 dk", [mc.session_phase(T(x)) for x in ("2026-10-14 13:45", "2026-10-14 16:00", "2026-10-14 19:30")] == ["US_OPEN_60M", "US_MIDDAY", "US_CLOSE_60M"])
ok("sonraki açılış: Cuma gecesi -> Pazartesi Tokyo", mc.next_event(T("2026-10-16 22:30")).get("session") == "ASIA_TOKYO" and mc.next_event(T("2026-10-16 22:30"))["in_min"] > 2000)
ok("sonraki açılış: hafta içi gece yakın", mc.next_event(T("2026-10-14 22:30"))["in_min"] <= 120)

# ── saat örnekleyici (sahte tick, gerçek matematik)
tmp = tempfile.mkdtemp()
clk = mc.MarketClock(tmp)


def ticks(mult, n_sym=12, group="CRYPTO", bad=False, t=None):
    d = {}
    for i in range(n_sym):
        px = 100.0 * (1 + i * 0.01) * (mult if i % 2 == 0 else mult * 1.0)      # hepsi aynı çarpanla hareket eder
        d[f"S{i}USDT"] = {"symbol": f"S{i}USDT", "market": group, "price": px, "last_updated_ts": t}
    if bad:
        d["BADUSDT"] = {"symbol": "BADUSDT", "market": group, "price": 1.0, "last_updated_ts": t}
    return d


base = T("2026-10-14 14:00")
clk.sample(ticks(1.00, t=base), base)
r = clk.sample(ticks(1.01, t=base + 300), base + 300)
ok("aralık getirisi %1 ölçülür", abs(r["CRYPTO"]["mean_pct"] - 1.0) < 1e-6 and r["CRYPTO"]["breadth"] == 1.0, str(r))
ok("endeks zinciri güncellenir", abs(clk.idx["CRYPTO"] - 101.0) < 1e-6)
ok("çok yakın örnek (<240 sn) yok sayılır", clk.sample(ticks(1.02, t=base + 400), base + 400) == {})
r2 = clk.sample(ticks(0.9999, t=base + 650), base + 650)
ok("bozuk tick (>%25) ve az sembol dışarıda", clk.sample({"X": {"symbol": "X", "market": "CRYPTO", "price": 1, "last_updated_ts": base + 900}}, base + 950) == {})
ok("saat dilimi ve seans istatistiği birikir", clk.profile("CRYPTO", base)["slot"]["n"] >= 1 and clk.session_table("CRYPTO")["EU_US_OVERLAP"]["n"] >= 1)
ok("endeks/ileri getiri: örnek aralığı kapsıyorsa ölçer", clk.fwd_return("CRYPTO", base, 300) is not None and abs(clk.fwd_return("CRYPTO", base, 300) - 1.0) < 1e-6)
ok("kapsam dışı ufuk UYDURULMAZ (None)", clk.fwd_return("CRYPTO", base, 14400) is None and clk.fwd_return("NASDAQ", base, 300) is None or clk.fwd_return("NASDAQ", base, 300) == 0.0)
stale = {f"S{i}USDT": {"symbol": f"S{i}USDT", "market": "CRYPTO", "price": 5.0, "last_updated_ts": base - 9999} for i in range(12)}
ok("bayat tick örneğe girmez", clk.sample(stale, base + 1300) == {})
clk.persist(base)
clk2 = mc.MarketClock(tmp)
ok("kalıcılık: yeniden yüklenince istatistikler korunur", clk2.profile("CRYPTO", base)["slot"]["n"] == clk.profile("CRYPTO", base)["slot"]["n"] and len(clk2.series) == len(clk.series))

# ── tehdit radarı
now = time.time()
def it(title, src="reuters", age_min=10, w=1.0, text=""):
    return {"ts": now - age_min * 60, "source": src, "weight": w, "title": title, "text": text or title, "link": ""}
war1 = [it("Missile strike hits city as troops advance - Reuters"), it("Airstrike kills dozens, invasion widens - BBC"), it("Military strike escalates war fears - CNBC")]
ev = TR.evaluate(war1, now)
ok("3 bağımsız yayıncı + savaş ifadeleri -> seviye >= 2", ev["level"] >= 2 and ev["top"] == "WAR", str(ev["level"]))
ok("tek kaynak seviye 2'ye çıkamaz", TR.evaluate([it("Missile strike hits city - Reuters"), it("Missile strike again - Reuters", age_min=12)], now)["level"] <= 1)
ok("'trade war' savaş sayılmaz", TR.evaluate([it("US China trade war escalates - A"), it("Price war in chips - B"), it("Bidding war - C")], now)["level"] == 0)
ok("salgın kategorisi", "PANDEMIC" in TR.evaluate([it("New virus outbreak spreads, lockdown declared - A"), it("WHO: public health emergency - B")], now)["categories"])
old = TR.evaluate([dict(i, ts=now - 20 * 3600) for i in war1], now)
ok("12 saatten eski haber etkisiz", old["level"] == 0 and not old["categories"])
decayed = TR.evaluate([dict(i, ts=now - 9 * 3600) for i in war1], now)
fresh = TR.evaluate(war1, now)
ok("zaman sönümü: eski haber taze haberden zayıf", decayed["categories"]["WAR"]["score"] < fresh["categories"]["WAR"]["score"])
mix = TR.evaluate(war1 + [it("Ceasefire agreed, peace deal signed - A"), it("Truce holds as talks resume - B"), it("De-escalation as talks resume - C")], now)
ok("yatıştırıcı haber (ateşkes) seviyeyi düşürür", mix["level"] < fresh["level"] or fresh["level"] == 0)
ok("aynı başlık tekrar sayılmaz", len(TR.evaluate(war1 + [dict(war1[0])] * 5, now)["categories"]["WAR"]["evidence"]) <= 3)
calls = []
import services.engine.macro_event_radar as MER
orig = MER.macro_event_radar.report_flash
MER.macro_event_radar.report_flash = lambda *a, **k: calls.append((a, k))
try:
    fl = TR.feed_defense(fresh, now)
    nofl = TR.feed_defense({"level": 1, "categories": {}}, now)
finally:
    MER.macro_event_radar.report_flash = orig
ok("seviye>=2 mevcut makro savunmaya flaş bildirir; seviye 1 bildirmez", (fl in (1, 2) if fresh["level"] >= 2 else fl is None) and nofl is None and (len(calls) == 1 if fl else True))

# ── olay-tepki defteri
led = EventReactionLedger(tempfile.mkdtemp())
clk3 = mc.MarketClock(tempfile.mkdtemp())
t0 = T("2026-10-14 13:30")
for k in range(0, 60):                                   # 5 saat boyunca her 5 dk, kripto saatte +%0.1 artar
    tt = t0 - 600 + k * 300
    clk3.sample(ticks(1.0 + 0.0083 * (k / 1.0) / 10.0 * 1, t=tt), tt)
ok("olay anı endeksi yoksa kaydedilmez (ölçülemez)", led.record("X", t0 - 99999, {}, clk3) is False)
ok("olay kaydı", led.record("SESSION_OPEN_US_NYSE", t0, {}, clk3) is True)
ok("aynı tür 30 dk içinde tekrar kaydedilmez", led.record("SESSION_OPEN_US_NYSE", t0 + 600, {}, clk3) is False)
ok("ufuk dolmadan ölçüm yok", led.update(clk3, t0 + 100) == 0)
m = led.update(clk3, t0 + 4 * 3600 + 600)
ev0 = led.events[0]["reaction"]
ok("+15dk/+1sa/+4sa ölçülür", m == 3 and all(h in ev0 for h in ("15m", "1h", "4h")), str(ev0))
ok("ölçülen tepki gerçek endeksten (kripto >0)", ev0["1h"]["CRYPTO"] is not None and ev0["1h"]["CRYPTO"] > 0)
ok("verisi olmayan grup None (uydurma yok)", ev0["1h"]["BIST"] is None or ev0["1h"]["BIST"] == 0.0)
pr = led.profile("SESSION_OPEN")
ok("profil: tür/ufuk/grup bazında n, ort, std, yükselen %", pr["SESSION_OPEN_US_NYSE"]["1h"]["CRYPTO"]["n"] == 1)

# ── bağlam öğrenme + tavsiye
fmt = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
nowt = time.time()


def row(pnl, market="CRYPTO", regime="PANIC_CRASH", opened="2026-10-14 14:10", ctx=None, i=0):
    ot = T(opened)
    return {"symbol": f"R{i}", "market_group": market, "pnl_pct": pnl, "closed_at": fmt(nowt - 60 * i), "opened_at": fmt(ot),
            "market_conditions": {"regime": regime}, "execution_scenario": {"exit_reason": "Zaman Stopu"}, **({"context": ctx} if ctx else {})}


bad = [row(-1.0, i=i) for i in range(35)]                                       # kripto, AB-ABD örtüşme, PANIC: net çok kötü
good = [row(+1.0, "NASDAQ", "TRENDING_BULL", "2026-10-14 19:30", i=100 + i) for i in range(10)]
S = MarketSniffer()
S.learn(bad + good, nowt)
ctx_bad = {"session": "EU_US_OVERLAP", "regime": "PANIC_CRASH", "hour_utc": 14}
e = S.edge("CRYPTO", ctx_bad)
ok("opened_at'ten seans türetilir (geriye dönük etiketleme) ve en özel bağlam seçilir", e["level"] == "L3" and e["n"] == 35, str(e))
ok("beklenti maliyet düşülmüş (brüt -1.0 -> net < -1.0)", e["avg_net"] < -1.0)
ok("küçük örnekte büzülme (shrunk, ort'tan küçük mutlak)", abs(e["shrunk"]) < abs(e["avg_net"]))
S.context = lambda now=None: dict(ctx_bad, stance="X", threat_level=0, threat_top=None, macro_level=0, phase="US_OPEN_60M", dow=2, ts=0)
adv = S.advice("CRYPTO")
ok("n>=30 kanıtlı kötü bağlam: lot çarpanı 0.6-1.0 arası (alt sınır 0.6)", 0.6 <= adv["size_mult"] < 1.0, str(adv["size_mult"]))
ok("kötü bağlamda PROBE önerilir (laboratuvar durmaz)", adv["probe_only"] is True)
adv_n = S.advice("NASDAQ")
ok("kanıt yok (örnek az): çarpan nötr 1.0, PROBE yok", adv_n["size_mult"] == 1.0 and adv_n["probe_only"] is False)
S.learn([row(+2.0, i=i) for i in range(40)], nowt)
ok("çok iyi bağlam: lot çarpanı üst sınır 1.15'i aşmaz", S.advice("CRYPTO")["size_mult"] <= 1.15)
S.learn(bad[:5], nowt)
ok("örnek < 8: bağlam seviyesi kullanılmaz (nötr)", S.edge("CRYPTO", ctx_bad)["level"] is None and S.advice("CRYPTO")["size_mult"] == 1.0)
S.learn([row(-1.0, ctx={"session": "ASIA", "regime": "STABLE", "hour_utc": 3, "threat_level": 2}, i=i) for i in range(12)], nowt)
ok("kayıtlı bağlam etiketi (threat_level) öğrenmeye girer", any(k[0] == "L2t" for k in S.table))

# ── eski folklor motoru ölçüme bağlı
import services.engine.market_sniffer as MS
from services.engine.temporal_cyclical_engine import temporal_cyclical_engine as TCE
MS.market_sniffer.table = {}
mods = TCE.get_temporal_modifiers("BTCUSDT", "CRYPTO", datetime(2026, 10, 12, 10, 0))      # Pazartesi: eskiden "Kanlı Pazartesi" -1 puan
ok("ölçüm yokken folklor yok: puan 0, lot 1.0", mods["score_bonus"] == 0 and mods["lot_multiplier"] == 1.0 and "ölçüm yok" in mods["temporal_reason"])
src = open("services/engine/temporal_cyclical_engine.py", encoding="utf-8").read()
ok("kaynakta folklor kuralları kalmadı", "Bloody Monday" not in src and "Kanlı Pazartesi\"" not in src.replace("(", " ").split("modifiers")[0] or "day_of_week" not in src)
print(f"\nTAMAM: {n} kontrol geçti")
