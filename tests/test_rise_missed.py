"""Fiyat-geçmişi izleyici (dürüst 4s değişim) + kalıcılık + DEVAM kapısı düzeltmeleri + kaçırılan yükselenler defteri (saf birim testleri)."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.engine import fair_rank as FR  # noqa: E402
from services.engine.missed_risers import MissedRisers, MIN_N, RESOLVE_AFTER_S  # noqa: E402
from services.engine.persistence import PersistenceTracker, MIN_AGE_S, RESTART_GRACE_S  # noqa: E402
from services.engine.rise_tracker import RiseTracker  # noqa: E402
from services.engine.wall_cache import WallCache  # noqa: E402

N = 0


def ok(name, cond, extra=""):
    global N
    assert cond, f"FAIL: {name} {extra}"
    N += 1


tmp = tempfile.mkdtemp()
import time  # noqa: E402
T0 = time.time() - 5 * 3600.0

# ── RiseTracker ──────────────────────────────────────────────────────────────────
rt = RiseTracker(path=os.path.join(tmp, "ph.json"), fetch_fn=lambda s: [], autostart=False)
for i in range(0, 241):                                   # 4 saat, dakikada bir, 100 -> 104 doğrusal
    rt.observe("AAAUSDT", 100.0 + i * (4.0 / 240.0), now=T0 + i * 60)
now = T0 + 240 * 60
ok("4s değişim ≈ +4%", abs(rt.change("AAAUSDT", 240, 104.0, now) - 4.0) < 0.1)
ok("2s değişim ≈ +1.9%", abs(rt.change("AAAUSDT", 120, 104.0, now) - (104.0 / 102.0 - 1) * 100) < 0.1)
ok("kapsama yetmeyen ufuk None (uydurma yok)", rt.change("AAAUSDT", 360, 104.0, now) is None)
ok("bilinmeyen sembol None", rt.change("ZZZUSDT", 60, 1.0, now) is None)
ok("bayat son örnek + fiyat yok -> None", rt.change("AAAUSDT", 60, None, now + 3600) is None)
rt.save()
rt2 = RiseTracker(path=os.path.join(tmp, "ph.json"), fetch_fn=lambda s: [], autostart=False)
ok("yeniden başlatmada geçmiş korunur (ısınma yok)", abs((rt2.change("AAAUSDT", 240, 104.0, now) or 0) - 4.0) < 0.1)
ok("top_risers sıralı", rt2.top_risers(240, {"AAAUSDT": 104.0, "BBBUSDT": 1.0}, min_pct=1.5, now=now)[0]["symbol"] == "AAAUSDT")

# geri doldurma: soğuk sembol Binance 5dk kapanışlarıyla anında 4s kapsamına kavuşur
calls = []
def fake_fetch(sym):
    calls.append(sym)
    n0 = T0 + 6 * 3600
    return [(n0 - (72 - i) * 300, 100.0 + i * 0.05) for i in range(72)]
rt3 = RiseTracker(path=None, fetch_fn=fake_fetch, autostart=False)
NOW3 = T0 + 6 * 3600
rt3.observe("NEWUSDT", 103.6, now=NOW3)
ok("backfill istendi", rt3.request_backfill("NEWUSDT", now=NOW3))
ok("hisse sembolü backfill almaz", not rt3.request_backfill("AAPL", now=NOW3))
ok("backfill öncesi 4s ölçülemez", rt3.change("NEWUSDT", 240, 103.6, NOW3) is None)
rt3.process_one(now=NOW3)
c4 = rt3.change("NEWUSDT", 240, 103.6, NOW3)
ok("backfill sonrası 4s ölçülür", c4 is not None and 2.0 < c4 < 4.0)
ok("canlı örnek backfill ile ezilmedi", rt3._h["NEWUSDT"][-1][1] == 103.6)
ok("aynı sembol tekrar kuyruğa girmez (geri çekilme)", not rt3.request_backfill("NEWUSDT", now=NOW3 + 10))

# ── PersistenceTracker: restart serisi bozmaz ────────────────────────────────────
pp = os.path.join(tmp, "pers.json")
a = PersistenceTracker(pp)
a.touch("XUSDT", True, now=T0)
a.touch("XUSDT", True, now=T0 + MIN_AGE_S + 10)
a.touch("OLDUSDT", True, now=T0 - 5 * RESTART_GRACE_S)
a.save()
b = PersistenceTracker.__new__(PersistenceTracker)
PersistenceTracker.__init__(b, None)
b.path = pp
b._load(now=T0 + MIN_AGE_S + 10 + 240)                     # 4 dk kesinti (deploy)
st = b.state("XUSDT", now=T0 + MIN_AGE_S + 10 + 240)
ok("restart sonrası seri yaşı korunur (>= MIN_AGE)", st["age_s"] >= MIN_AGE_S and st["entry_ready"])
ok("çok eski seri düşer", b.state("OLDUSDT", now=T0 + MIN_AGE_S + 250)["age_s"] == 0.0)
c = PersistenceTracker(None)
ok("yol yoksa bellek-içi (eski davranış)", c.touch("Q", True, now=T0)["age_s"] == 0.0)

# ── WallCache kalıcılık ─────────────────────────────────────────────────────────
wp = os.path.join(tmp, "wall.json")
w1 = WallCache(fetch_fn=lambda s: [100, 101, 103, 101, 100, 99, 100, 102, 100, 99], autostart=False, path=wp)
w1.request("WWWUSDT", now=T0)
w1.process_one(now=T0)
w1.save()
w2 = WallCache(fetch_fn=lambda s: [], autostart=False, path=wp)
ok("duvar önbelleği restartta diskten gelir", w2.get("WWWUSDT", 100.0, now=T0 + 10) is not None)

# ── DEVAM kapısı düzeltmeleri ───────────────────────────────────────────────────
rr_dusk = FR.real_runway(2.44, 29.9, 28.8, 0.82)           # DUSK: salınım duvarı %0.82, ATR payı 5.4
ok("DUSK yolu duvar yüzünden kısa", rr_dusk["room"] < 1.0 and rr_dusk["vol_room"] > 5.0)
ok("mikro akış eşiği", FR.micro_flow(4.06, 0.143) and not FR.micro_flow(1.0, 0.2) and not FR.micro_flow(None, 0.2))
eff, brk = FR.breakout_runway(rr_dusk, True, 3.0)
ok("hacim+para girişi onaylı duvar altı -> kırılım denemesi (ATR'nin %60'ı)", brk and abs(eff - rr_dusk["vol_room"] * 0.6) < 1e-6)
ok("mikro akış yoksa duvar eleme sebebi kalır", FR.breakout_runway(rr_dusk, False, 3.0) == (rr_dusk["room"], False))
rr_ema = FR.real_runway(2.44, -1.5, None, 0.82)            # EMA200 duvarı %1.5 üstte: aşılmaz sayılır
ok("EMA200 duvarı varken kırılım denemesi yok", FR.breakout_runway(rr_ema, True, 3.0)[1] is False)
ok("yol zaten yeterliyse kırılım bayrağı yok", FR.breakout_runway(FR.real_runway(3.0, None, None, None), True, 3.0)[1] is False)

base = dict(chg_pct=7.5, rsi=55.3, peak_drawdown_pct=0.36, pos_in_candle=0.9, runway_pct=0.82, vol_ratio=4.25, cmf=0.014,
            xray_ratio=1.0, is_green_candle=True, is_trap=False, tape_block=False, accel_wide=False)
ok("DUSK eski kurallarla DEVAM değil", not FR.is_continuation(**base))
d0 = {x["code"] for x in FR.continuation_diagnosis(**base)}
ok("teşhis: yol + akış engeli", d0 == {"RUNWAY", "FLOW"})
ok("DUSK kırılım yolu + mikro akışla DEVAM", FR.is_continuation(**{**base, "runway_pct": eff, "flow_micro": True}))
ok("teşhis: hepsi geçince boş", FR.continuation_diagnosis(**{**base, "runway_pct": eff, "flow_micro": True}) == [])
ok("ZAMA: RSI 68.7 tavanda elenir", "RSI" in {x["code"] for x in FR.continuation_diagnosis(**{**base, "rsi": 68.7, "chg_pct": 9.3, "flow_micro": True, "runway_pct": 5})})
ok("tuzak/piyasa kapıları teşhiste", {"TRAP", "TAPE"} <= {x["code"] for x in FR.continuation_diagnosis(**{**base, "is_trap": True, "tape_block": True})})
ok("negatif CMF para çıkışı teşhisi", "CMF" in {x["code"] for x in FR.continuation_diagnosis(**{**base, "cmf": -0.2})})
ok("geriye uyum: flow_micro varsayılan False", not FR.is_continuation(**{**base, "runway_pct": 5.0}))

# ── MissedRisers ────────────────────────────────────────────────────────────────
def row(sym, c2, price=1.0, phase="LATE_MOMENTUM", tier=1, cf=None, mkt="CRYPTO"):
    return {"symbol": sym, "market": mkt, "price": price, "change_pct": 5.0, "momentum_phase": phase, "tier": tier, "badge": "",
            "cont_fail": cf or [], "mtf_raw": {"chg_2h": c2}, "rsi": 55.0, "volume_ratio": 2.0}

mp = os.path.join(tmp, "missed.json")
mr = MissedRisers(mp)
rows = [row("DUSKUSDT", 7.5, 1.0, cf=[{"code": "RUNWAY", "text": "Yol %0.8 < %3.0"}]),
        row("OKUSDT", 3.0, 1.0, phase="ACCUMULATION", tier=2),
        row("SLOWUSDT", 0.4, 1.0),
        row("DUMPUSDT", 2.2, 1.0, phase="PANIC_DUMP", tier=0),
        row("AAPL", None, 1.0, mkt="NASDAQ")]
rows[-1]["mtf_raw"] = {}
p = mr.update(rows, now=T0)
syms = [i["symbol"] for i in p["items"]]
ok("şerit yalnız eşiği geçenleri, azalan sırada alır", syms == ["DUSKUSDT", "OKUSDT", "DUMPUSDT"])
ok("aday ELENDİ değil", [i for i in p["items"] if i["symbol"] == "OKUSDT"][0]["status"] == "ADAY")
ok("elenen nedeni taşır", [i for i in p["items"] if i["symbol"] == "DUSKUSDT"][0]["reasons"][0]["code"] == "RUNWAY")
ok("panik fazı nedeni PANIC", [i for i in p["items"] if i["symbol"] == "DUMPUSDT"][0]["reasons"][0]["code"] == "PANIC")
ok("deftere yalnız elenenler yazıldı", {e["sym"] for e in mr.entries} == {"DUSKUSDT", "DUMPUSDT"})
mr.update(rows, now=T0 + 60)
ok("aynı sembol 3sa içinde tekrar yazılmaz", len(mr.entries) == 2)
rows2 = [row("DUSKUSDT", 9.0, 1.05, cf=[{"code": "RUNWAY", "text": "x"}]), row("DUMPUSDT", 1.0, 0.99, phase="PANIC_DUMP", tier=0)]
mr.update(rows2, now=T0 + RESOLVE_AFTER_S + 5)
dusk = [e for e in mr.entries if e["sym"] == "DUSKUSDT"][0]
ok("2 saat sonra sonuç ölçüldü (+%5)", dusk["after"] == 5.0 and MissedRisers.verdict(dusk["after"]) == "KAÇIRILDI")
ok("doğru elenen", MissedRisers.verdict(-1.0) == "DOĞRU" and MissedRisers.verdict(1.0) == "BELİRSİZ" and MissedRisers.verdict(None) is None)
ok("kapı istatistiği n<30 iken öneri yok", all("kanıt birikiyor" in g["advice"] for g in mr.gate_stats()))
mr.save()
mr2 = MissedRisers(mp)
ok("defter restartta korunur", len(mr2.entries) == len(mr.entries) and mr2.entries[0]["sym"] == mr.entries[0]["sym"])

mr3 = MissedRisers(None)
for i in range(MIN_N):                                     # 30 'tek engel RUNWAY' girişi, hepsi sonra yükselmiş -> gevşetme adayı
    mr3.entries.append({"sym": f"S{i}", "ts": T0, "px0": 1.0, "pct2h": 4.0, "codes": ["RUNWAY"], "sole": "RUNWAY", "phase": "LATE_MOMENTUM", "after": 3.0})
g = mr3.gate_stats()[0]
ok("n>=30 ve yüksek kaçırma oranı -> GEVŞETME ADAYI", g["code"] == "RUNWAY" and g["advice"].startswith("GEVŞETME"))
mr4 = MissedRisers(None)
for i in range(MIN_N):
    mr4.entries.append({"sym": f"T{i}", "ts": T0, "px0": 1.0, "pct2h": 4.0, "codes": ["RSI"], "sole": "RSI", "phase": "X", "after": -2.0})
ok("n>=30 ve elenenler düştü -> kapı doğru çalışıyor", "doğru çalışıyor" in mr4.gate_stats()[0]["advice"])
mr5 = MissedRisers(None)
for i in range(MIN_N):
    mr5.entries.append({"sym": f"U{i}", "ts": T0, "px0": 1.0, "pct2h": 4.0, "codes": ["RSI", "VOL"], "sole": "MULTI", "phase": "X", "after": 5.0})
ok("çoklu engel için gevşetme önerilmez", "önerilmez" in mr5.gate_stats()[0]["advice"])

# ── Seans adı regresyonu: validator "REGULAR" döndürür; istemci bunu ana seans saymalı (yoksa BIST/NASDAQ hacim oranı hep None) ──
from services.data_ingestion.tradingview_live_client import _RTH_SESSIONS  # noqa: E402
from services.risk_engine.market_hours import market_hours_validator as _MHV  # noqa: E402
_c = _MHV.is_market_open("CRYPTO")
ok("kripto ana seans adı istemcinin RTH kümesinde", _c[0] and _c[2].get("session") in _RTH_SESSIONS, str(_c[2].get("session")))
_b = _MHV.is_market_open("BIST")
ok("BIST açıkken seans adı RTH kümesinde (açık değilse atlanır)", (not _b[0]) or _b[2].get("session") in _RTH_SESSIONS, str(_b[2].get("session")))

# ── Seans içi hacim oranı: gecikmeli veri + seans yeni açıldı + DST (30x sahte hacim hatası regresyonu) ──
from services.data_ingestion.tradingview_live_client import TradingViewLiveClient as _TVC  # noqa: E402
_f = _TVC._session_volume_ratio
ok("seans yeni açıldı (elapsed<20): dünün toplam hacmi oran SAYILMAZ, göreli-hacim yedeği kullanılır", _f(118e6, 102e6, 12, 390, 1.14) == 1.14)
ok("yedek de yoksa None (uydurma yok)", _f(118e6, 102e6, 12, 390, None) is None)
ok("elapsed negatif (açılış öncesi) -> yedek/None", _f(118e6, 102e6, -3, 390, None) is None and _f(1, 1, None, 390, 0.9) == 0.9)
ok("seans ortası: gerçek oran (ort.x geçen oran)", _f(50e6, 100e6, 195, 390, None) == 1.0)
ok("oran 8x ile sınırlı", _f(900e6, 100e6, 195, 390, None) == 8.0 and _f(1, 1, 5, 390, 55.0) == 8.0)
ok("erken kapanış gününde toplam süre kısa (210 dk)", _f(50e6, 100e6, 105, 210, None) == 1.0)
ok("ortalama hacim yoksa None", _f(5, 0, 100, 390, None) is None)

# ── BIST tatil / yarım gün + seans anahtarı ─────────────────────────────────────
from datetime import datetime as _dt, timezone as _tz  # noqa: E402
def _bist(ts):
    return _MHV.is_market_open("BIST", now=_dt.strptime(ts, "%Y-%m-%d %H:%M").replace(tzinfo=_tz.utc), for_exit=True)
ok("BIST resmi tatil günü kapalı + session CLOSED", (lambda r: (not r[0]) and r[2].get("session") == "CLOSED" and r[2].get("reason") == "HOLIDAY")(_bist("2026-10-29 09:00")))
ok("BIST arife: 12:15 TSİ açık, 12:40 TSİ kapalı", _bist("2026-10-28 09:15")[0] and not _bist("2026-10-28 09:40")[0])
ok("BIST hafta sonu session CLOSED (istemci varsayılanı RTH olmamalı)", _bist("2026-10-17 09:00")[2].get("session") == "CLOSED")
ok("BIST normal gün açık", _bist("2026-10-16 09:00")[0] and _bist("2026-10-16 09:00")[2].get("session") in _RTH_SESSIONS)

print(f"TAMAM: {N} kontrol geçti")
