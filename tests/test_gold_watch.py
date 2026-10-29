"""Altın masası (services/engine/gold_watch.py) — saf mantık testleri; ağ YOK."""
import math
import time

import numpy as np
import pytest

from services.engine import gold_watch as gw

T0 = 1_700_000_000 // gw.D1 * gw.D1 + 3 * gw.D1   # UTC gün başı (Pazartesi değil; hafta sonu kapısı ayrıca test edilir)


def make_bars(closes, t0=T0, spread=0.002):
    c = np.asarray(closes, float)
    o = np.concatenate([[c[0]], c[:-1]])
    h = np.maximum(o, c) * (1 + spread / 2)
    l = np.minimum(o, c) * (1 - spread / 2)
    ts = (t0 + np.arange(len(c)) * gw.H1).astype(np.int64)
    return {"ts": ts, "o": o, "h": h, "l": l, "c": c}


def random_walk(n, seed=1, vol=0.003, start=2000.0):
    rng = np.random.default_rng(seed)
    return start * np.exp(np.cumsum(rng.normal(0, vol, n)))


@pytest.fixture(autouse=True)
def no_weekend_gate(monkeypatch):
    """Sentetik zaman çizelgesi hafta sonlarına da düşer; kapı ayrı testte sınanır."""
    for a in gw.ASSETS.values():
        monkeypatch.setitem(a, "weekend_gate", False)


# ----------------------------------------------------------------------------- göstergeler
def test_rsi_extremes():
    up = np.linspace(100, 200, 100)
    assert gw.rsi(up)[-1] == pytest.approx(100.0)
    dn = np.linspace(200, 100, 100)
    assert gw.rsi(dn)[-1] < 1.0


def test_atr_positive_and_supertrend_flips():
    c = np.concatenate([np.linspace(100, 150, 120), np.linspace(150, 90, 120)])
    b = make_bars(c)
    a = gw.atr(b["h"], b["l"], b["c"])
    assert np.nanmin(a) > 0
    st = gw.supertrend(b["h"], b["l"], b["c"])
    assert st[110] == 1 and st[-1] == -1


def test_resample_ohlc():
    b = make_bars(np.arange(1, 9, dtype=float))     # 8 saat -> 2 adet 4s mum
    r = gw.resample(b, gw.H4, session=False)                 # OHLC mekaniği (seans hizası ayrı testte)
    assert len(r["ts"]) == 2
    assert r["o"][0] == b["o"][0] and r["c"][0] == b["c"][3] and r["h"][1] == b["h"][4:8].max()


# ----------------------------------------------------------------------------- ileriye bakma yok (backtest dürüstlüğü)
def test_no_lookahead_prefix_equals_full():
    c = random_walk(24 * 70, seed=7, vol=0.004)
    full = gw.Series("XAU", make_bars(c))
    checked = 0
    for i in range(24 * 40, len(c), 37):
        pref = gw.Series("XAU", {k: v[:i + 1] for k, v in make_bars(c).items()})
        a = [(e["kind"], round(e["level"], 6), e.get("tier")) for e in gw.detect_at(full, i)]
        b = [(e["kind"], round(e["level"], 6), e.get("tier")) for e in gw.detect_at(pref, i)]
        assert a == b, f"i={i}: tam={a} önek={b}"
        ca, cb = full.context_at(i), pref.context_at(i)
        assert [round(x["price"], 6) for x in ca["levels"]] == [round(x["price"], 6) for x in cb["levels"]]
        checked += 1
    assert checked > 10


# ----------------------------------------------------------------------------- olaylar
def range_then_break(direction=1):
    rng = np.random.default_rng(3)
    n_range = 24 * 35
    base = 2000 + 15 * np.sin(np.arange(n_range) / 9.0) + rng.normal(0, 1.5, n_range)
    move = 2000 + direction * np.linspace(20, 120, 24)
    return np.concatenate([base, move, np.full(12, move[-1])])


@pytest.mark.parametrize("direction,kind", [(1, "BREAK_UP"), (-1, "BREAK_DOWN")])
def test_range_break_is_tier1(direction, kind):
    c = range_then_break(direction)
    s = gw.Series("XAU", make_bars(c))
    evs = [e for i in range(len(c)) for e in gw.detect_at(s, i)]
    t1 = [e for e in evs if e["kind"] == kind and e["tier"] == 1]
    assert t1, f"20G aralık kırılımı bulunamadı: {[(e['kind'], e['tier']) for e in evs][-10:]}"
    first = t1[0]
    assert gw.is_major({"src": first["src"]})
    assert first["t"] > s.b1["ts"][24 * 35]          # kırılım hareketten ÖNCE değil


def test_flat_range_no_tier1_break():
    rng = np.random.default_rng(5)
    c = 2000 + 10 * np.sin(np.arange(24 * 50) / 7.0) + rng.normal(0, 1.0, 24 * 50)
    s = gw.Series("XAU", make_bars(c))
    t1 = [e for i in range(24 * 25, len(c)) for e in gw.detect_at(s, i) if e["kind"].startswith("BREAK") and e["tier"] == 1]
    assert t1 == []


def test_shock_detected_and_small_move_ignored():
    c = random_walk(24 * 40, seed=11, vol=0.0015)
    c2 = c.copy()
    c2[-1] = c2[-2] * 1.025                           # 1 saatte +%2.5
    s = gw.Series("XAU", make_bars(c2))
    kinds = [e["kind"] for e in gw.detect_at(s, len(c2) - 1)]
    assert "SHOCK_UP" in kinds
    c3 = c.copy()
    c3[-1] = c3[-2] * 1.004                           # +%0.4: asgari eşiğin altında
    s3 = gw.Series("XAU", make_bars(c3))
    assert not any(k.startswith("SHOCK") for k in (e["kind"] for e in gw.detect_at(s3, len(c3) - 1)))


def test_usdtry_breaks_disabled_and_shock_needs_persistence():
    c = range_then_break(1) / 2000 * 40
    s = gw.Series("USDTRY", make_bars(c, spread=0.0005))
    evs = [e for i in range(len(c)) for e in gw.detect_at(s, i)]
    assert not any(e["kind"].startswith("BREAK") for e in evs)
    base = 40 * np.exp(np.cumsum(np.random.default_rng(2).normal(0, 0.0005, 24 * 40)))
    spike = base.copy()
    spike[-2] = spike[-3] * 1.02                       # tek mumluk sıçrama ...
    spike[-1] = spike[-3] * 1.001                      # ... hemen geri döndü
    s2 = gw.Series("USDTRY", make_bars(spike, spread=0.0005))
    assert not any(e["kind"].startswith("SHOCK") for e in gw.detect_at(s2, len(spike) - 1))
    held = base.copy()
    held[-2] = held[-3] * 1.02
    held[-1] = held[-3] * 1.019                        # kalıcı
    s3 = gw.Series("USDTRY", make_bars(held, spread=0.0005))
    assert any(e["kind"] == "SHOCK_UP" for e in gw.detect_at(s3, len(held) - 1))


def test_weekend_gate(monkeypatch):
    monkeypatch.setitem(gw.ASSETS["XAU"], "weekend_gate", True)
    sat = 1_793_448_000                                  # Cumartesi 12:00 UTC
    assert gw.is_spot_closed(sat)
    assert not gw.is_spot_closed(sat + 2 * gw.D1)        # Pazartesi
    assert gw.is_spot_closed(1_793_397_600 + 30 * 60)    # Cuma 22:30 UTC


# ----------------------------------------------------------------------------- kapı
def ev(asset, kind, t, level=100.0, tier=1):
    return {"asset": asset, "kind": kind, "t": t, "level": level, "atr_d": 2.0, "tier": tier}


def test_gate_cooldown_and_zone():
    g = gw.AlertGate()
    assert g.allow(ev("XAU", "BREAK_UP", 0))
    assert not g.allow(ev("XAU", "BREAK_UP", 3600, level=130))          # bekleme süresi
    assert g.allow(ev("XAU", "BREAK_DOWN", 3600))                         # ters yön ayrı anahtar
    assert g.allow(ev("XAU", "BREAK_UP", 25 * 3600, level=200))           # bekleme bitti, başka bölge


def test_gate_gram_copy_suppressed_and_tiers_independent():
    g = gw.AlertGate()
    assert g.allow(ev("XAU", "BREAK_UP", 0))
    assert not g.allow(ev("GRAM", "BREAK_UP", 3 * 3600))
    assert "XAU" in g.suppressed_reason
    assert g.allow(ev("GRAM", "BREAK_DOWN", 3 * 3600))                    # farklı tür: gönderilir
    assert g.allow(ev("XAU", "BREAK_UP", 3600, tier=2))                   # panel kademesi Telegram kapısını tüketmez


# ----------------------------------------------------------------------------- yardımcılar
def test_merge_bars_new_wins_and_trims():
    old = make_bars([1, 2, 3, 4])
    new = make_bars([30, 40, 50], t0=T0 + 2 * gw.H1)
    m = gw.merge_bars(old, new, keep_from=T0 + gw.H1)
    assert list(m["c"]) == [2, 30, 40, 50]


def test_move_confirmed_by():
    other = make_bars([40.0, 40.0, 40.0, 40.8])
    t_close = float(other["ts"][-1]) + gw.H1
    assert gw.move_confirmed_by(other, t_close, math.log(1.02)) is True
    assert gw.move_confirmed_by(other, t_close, -math.log(1.02)) is False
    assert gw.move_confirmed_by({"ts": np.array([])}, t_close, 0.02) is None


def test_clean_json_nan_and_numpy():
    out = gw.clean_json({"a": np.float64("nan"), "b": np.int64(3), "c": [np.float32(1.5), float("inf")], "d": np.bool_(True)})
    assert out == {"a": None, "b": 3, "c": [1.5, None], "d": True}


def test_make_gram():
    xau = make_bars([2000.0, 2100.0])
    g = gw.make_gram(xau, np.array([40.0, np.nan]))
    assert len(g["c"]) == 1 and g["c"][0] == pytest.approx(2000 * 40 / gw.GRAM_PER_OZ)


def test_format_alert_has_disclaimer_and_weekend_note():
    e = {**ev("XAU", "SHOCK_DOWN", 0), "price": 4000.0, "detail": "1 saatte %-2", "weekend": True}
    msg = gw.format_alert([e], {"assets": {}})
    assert "al/sat önerisi değildir" in msg and "Hafta sonu" in msg and "ŞOK DÜŞÜŞ" in msg


# ----------------------------------------------------------------------------- konsey 29 Eki regresyonları
def test_major_level_is_raw_20d_extreme_not_cluster_mean():
    c = range_then_break(1)
    s = gw.Series("XAU", make_bars(c))
    i = 24 * 35 - 1
    ctx = s.context_at(i)
    nd = ctx["nd"]
    majors = [x for x in ctx["levels"] if gw.is_major(x)]
    tops = [x["price"] for x in majors if "tepe" in x["src"][0]]
    assert tops == [pytest.approx(float(s.bd["h"][nd - gw.RANGE_DAYS:nd].max()))]
    rng = gw.major_range(ctx["levels"])
    sc = gw.build_scenarios(float(c[i]), gw.nearest_levels(ctx["levels"], float(c[i])), ctx["atr_d"], 2, rng, True)
    assert sc["up_trigger"] == pytest.approx(tops[0] + gw.BUF_ATR * ctx["atr_d"])   # panel eşiği = tespit eşiği


def test_weekend_hours_excluded_from_session_bars(monkeypatch):
    monkeypatch.setitem(gw.ASSETS["XAU"], "weekend_gate", True)
    c = random_walk(24 * 21, seed=4)
    s = gw.Series("XAU", make_bars(c))
    # hiçbir seans mumu yalnız hafta sonu saatlerinden oluşmaz; 3 haftada ~15 işlem günü
    assert 14 <= len(s.bd["ts"]) <= 17
    et = s.bd["ts"] + gw.et_offset(s.bd["ts"])
    assert all(t % gw.D1 == 17 * 3600 for t in et)          # seans New York 17:00'de açılır


def test_dst_session_and_weekend_close():
    import calendar
    summer_fri_21 = calendar.timegm((2026, 7, 10, 21, 0, 0))   # Cuma 21:00 UTC = 17:00 EDT -> kapalı
    winter_fri_21 = calendar.timegm((2026, 12, 11, 21, 0, 0))  # Cuma 21:00 UTC = 16:00 EST -> açık
    assert gw.is_spot_closed(summer_fri_21) and not gw.is_spot_closed(winter_fri_21)
    assert gw.is_spot_closed(winter_fri_21 + 3600)               # 22:00 UTC = 17:00 EST
    sun_summer_22 = calendar.timegm((2026, 7, 12, 22, 0, 0))     # 18:00 EDT açılış
    sun_winter_22 = calendar.timegm((2026, 12, 13, 22, 0, 0))    # 17:00 EST hâlâ kapalı
    assert not gw.is_spot_closed(sun_summer_22) and gw.is_spot_closed(sun_winter_22)
    a, b = gw._us_dst_bounds(2026)
    assert time.gmtime(a)[:4] == (2026, 3, 8, 7) and time.gmtime(b)[:4] == (2026, 11, 1, 6)


def test_usdtry_gapped_series_keeps_session_flip(monkeypatch):
    """Yahoo boşlukları (hafta sonu + gece eksik mumlar) olsa da günlük dönüş, sonraki mumda yakalanır (konsey 2. tur Ö1)."""
    monkeypatch.setitem(gw.ASSETS["USDTRY"], "weekend_gate", True)
    n = 24 * 140
    c = 40 * np.concatenate([np.linspace(1.0, 1.3, n // 2), np.linspace(1.3, 1.0, n - n // 2)])
    b = make_bars(c, spread=0.001)
    keep = ~gw.closed_mask(b["ts"])
    hr = (b["ts"] % gw.D1) // 3600
    keep &= ~np.isin(hr, [20, 21, 22])                 # her gün seans kapanışı etrafında mum yok
    b = {k: v[keep] for k, v in b.items()}
    s = gw.Series("USDTRY", b)
    flips = [j for j in range(1, len(s.std)) if s.std[j] != s.std[j - 1] and s.std[j - 1] != 0]
    assert flips
    evs = [e for i in range(len(b["c"])) for e in gw.detect_at(s, i) if e["kind"].startswith("TREND") and e.get("tf") == "1g"]
    assert len(evs) == len(flips)


def test_no_lookahead_with_weekend_gate_on(monkeypatch):
    monkeypatch.setitem(gw.ASSETS["XAU"], "weekend_gate", True)
    c = random_walk(24 * 75, seed=13, vol=0.005)
    full = gw.Series("XAU", make_bars(c))
    n_ev = 0
    for i in range(24 * 40, len(c) - 1, 17):
        pb = {k: v[:i + 2].copy() for k, v in make_bars(c).items()}
        pb["c"][-1] *= 0.97
        pref = gw.Series("XAU", pb)
        a = [(e["kind"], round(e["level"], 6)) for e in gw.detect_at(full, i)]
        assert a == [(e["kind"], round(e["level"], 6)) for e in gw.detect_at(pref, i)], f"i={i}"
        n_ev += len(a)
    assert n_ev > 0


def test_snapshot_changes_use_closed_bars(monkeypatch):
    now = time.time()
    t_last = int(now // 3600) * 3600 - 3600                    # son KAPANMIŞ mumun açılışı
    c = random_walk(24 * 60, seed=17)
    b = make_bars(c, t0=t_last - (len(c) - 1) * 3600)
    w = gw.GoldWatch(sender=lambda m: None)
    w.series = {"XAU": gw.Series("XAU", b)}
    w._analyze()
    w.ticks = {"paxg": float(c[-1]) * 1.01}
    w.tick_ts = {"paxg": now}
    snap = w._build_snapshot()
    x = snap["assets"]["XAU"]
    # 1 saat önce kapanmış mum = sondan bir önceki (now−1h anında kapanmış son mum)
    j = int(np.searchsorted(b["ts"] + 3600, now - 3600, side="right")) - 1
    assert x["chg_1h"] == pytest.approx((c[-1] * 1.01 / c[j] - 1) * 100)
    assert abs(x["chg_1h"]) > 0.5


def test_friday_daily_trend_flip_not_lost(monkeypatch):
    """Cuma seansı kapanışındaki günlük SuperTrend dönüşü hafta sonu kapısına takılmamalı."""
    monkeypatch.setitem(gw.ASSETS["XAU"], "weekend_gate", True)
    c = np.concatenate([np.linspace(2000, 2600, 24 * 60), np.linspace(2600, 2000, 24 * 40)])
    s = gw.Series("XAU", make_bars(c))
    flips = [j for j in range(1, len(s.std)) if s.std[j] != s.std[j - 1] and s.std[j - 1] != 0]
    assert flips
    evs = [e for i in range(len(c)) for e in gw.detect_at(s, i) if e["kind"].startswith("TREND") and e.get("tf") == "1g"]
    assert len(evs) == len(flips)          # her dönüş tam bir kez, hangi güne düşerse düşsün


def test_death_cross_message_is_html_safe():
    e = {**ev("XAU", "DEATH", 0), "price": 4000.0, "detail": "Günlük EMA50, EMA200'ü aşağı kesti <test>"}
    msg = gw.format_alert([e], {"assets": {}})
    body = msg.replace("<b>", "").replace("</b>", "")
    assert "<" not in body and "&lt;" in body


def test_daily_cap_and_same_hour_counts_once():
    g = gw.AlertGate()
    assert g.allow(ev("XAU", "SHOCK_UP", 0)) and g.allow(ev("USDTRY", "SHOCK_UP", 0))    # aynı saat = tek mesaj
    assert g.allow(ev("XAU", "BREAK_UP", 2 * 3600)) and g.allow(ev("XAU", "TREND_UP", 4 * 3600))
    assert len(g.msg_hours) == 3
    assert not g.allow(ev("XAU", "BREAK_DOWN", 6 * 3600))
    assert "sınır" in g.suppressed_reason
    assert g.allow(ev("XAU", "GOLDEN", 6 * 3600))                                         # kesişim muaf
    assert g.allow(ev("XAU", "BREAK_DOWN", 6 * 3600, tier=2))                             # panel kademesi sınırsız
    assert g.allow(ev("XAU", "BREAK_DOWN", 25 * 3600))                                    # 24 saat sonra açılır


def test_quiet_hours():
    assert gw.is_quiet_hour(1_793_404_800 + 0 * 3600)          # 00:00 UTC = 03:00 TR
    assert not gw.is_quiet_hour(1_793_404_800 + 9 * 3600)      # 12:00 TR

def test_dispatch_failure_counted(monkeypatch):
    calls = []
    w = gw.GoldWatch(sender=lambda m: calls.append(m) or False)     # Telegram False döndürürse
    monkeypatch.setattr(gw.time, "sleep", lambda s: None)
    assert w._dispatch("a\nb\nc") is False
    assert len(calls) == 2 and w.sent_count == 0 and w.failed_count == 1 and "telegram" in w.errors


def test_fetch_yahoo_drops_unaligned_forming_bar():
    payload = {"chart": {"result": [{"meta": {}, "timestamp": [T0, T0 + 3600, T0 + 3600 + 1010],
                                     "indicators": {"quote": [{"open": [1, 2, 3], "high": [1, 2, 3], "low": [1, 2, 3], "close": [1, 2, None]}]}}]}}
    b, _ = gw.fetch_yahoo("TRY=X", "1h", "5d", get=lambda url: payload)
    assert list(b["ts"]) == [T0, T0 + 3600]
    payload["chart"]["result"][0]["indicators"]["quote"][0]["close"][2] = 3
    b, _ = gw.fetch_yahoo("TRY=X", "1h", "5d", get=lambda url: payload)
    assert list(b["ts"]) == [T0, T0 + 3600]


def test_no_lookahead_with_forming_bar_and_gram():
    """Canlı koşul: önekin sonunda bozulmuş, oluşmakta olan bir mum var; gram önekten yeniden kurulur."""
    rng = np.random.default_rng(9)
    xc = random_walk(24 * 60, seed=21, vol=0.004)
    uc = 40 * np.exp(np.cumsum(rng.normal(0.0001, 0.0006, len(xc))))
    xb, ub = make_bars(xc), make_bars(uc, spread=0.0005)
    g_full = gw.Series("GRAM", gw.make_gram(xb, gw.align_hourly(xb, ub)))
    events = 0
    for i in range(24 * 35, len(xc) - 1, 41):
        cut = lambda b: {k: v[:i + 2].copy() for k, v in b.items()}
        xp, up_ = cut(xb), cut(ub)
        xp["c"][-1] *= 1.03; xp["h"][-1] *= 1.03                  # oluşmakta olan i+1 mumu: geleceği bozuk
        g_pref = gw.Series("GRAM", gw.make_gram(xp, gw.align_hourly(xp, up_)))
        a = [(e["kind"], round(e["level"], 6)) for e in gw.detect_at(g_full, i)]
        b = [(e["kind"], round(e["level"], 6)) for e in gw.detect_at(g_pref, i)]
        assert a == b, f"i={i}"
        events += len(a)
    assert events >= 0


def test_live_first_run_silent_then_new_bar_processed():
    sent = []
    w = gw.GoldWatch(sender=sent.append)
    c = range_then_break(1)
    bars = make_bars(c, t0=int(__import__("time").time()) // gw.H1 * gw.H1 - len(c) * gw.H1)
    # açılış: tüm geçmiş, kırılım dahil -> sessiz
    w.series = {"XAU": gw.Series("XAU", bars)}
    assert w._process_new_bars(first_run=True) == []
    assert w.alerts == []
    # yeni mum yok -> olay yok
    assert w._process_new_bars(first_run=False) == []


def test_num_tr_format():
    assert gw.num_tr(6492.8627, 2) == "6.492,86"
    assert gw.num_tr(-0.384, 2, True) == "-0,38"
    assert gw.num_tr(49.82671, 4) == "49,8267"


def test_ticker_light_and_not_ok_before_data():
    w = gw.GoldWatch(sender=lambda m: None)
    assert w.ticker()["ok"] is False
    now = time.time()
    t_last = int(now // 3600) * 3600 - 3600
    c = random_walk(24 * 60, seed=19)
    w.series = {"XAU": gw.Series("XAU", make_bars(c, t0=t_last - (len(c) - 1) * 3600))}
    w._analyze()
    w.snapshot = w._build_snapshot()
    w.alerts = [{"asset": "XAU", "kind": "BREAK_UP", "t": now - 600, "sent": True}]
    tk = w.ticker()
    assert tk["ok"] and set(tk["assets"]) == {"XAU"} and "YUKARI KIRILIM" in tk["last_alert"]
    assert len(__import__("json").dumps(tk)) < 1000


# ----------------------------------------------------------------------------- uzun vade (haftalık / aylık)
def daily_bars(closes, t0):
    c = np.asarray(closes, float)
    ts = (t0 + np.arange(len(c)) * gw.D1).astype(np.int64)
    return {"ts": ts, "o": c, "h": c * 1.01, "l": c * 0.99, "c": c}


def test_resample_weekly_monday_aligned():
    import calendar
    mon = calendar.timegm((2026, 10, 5, 4, 0, 0))                 # Pazartesi 04:00 UTC (Yahoo günlük zamanı)
    w = gw.resample_weekly(daily_bars(np.arange(1, 15), mon))      # 14 gün -> 2 hafta
    assert len(w["ts"]) == 2
    assert time.gmtime(int(w["ts"][0])).tm_wday == 0 and w["c"][0] == 7 and w["h"][1] == pytest.approx(14 * 1.01)


def test_month_keys_and_align_prev():
    import calendar
    ts = np.array([calendar.timegm((2026, 9, 1, 4, 0, 0)), calendar.timegm((2026, 10, 1, 4, 0, 0))])
    assert list(gw.month_keys(ts)) == [2026 * 12 + 8, 2026 * 12 + 9]
    got = gw.align_prev(np.array([5, 15, 25]), np.array([10, 20]), np.array([1.0, 2.0]))
    assert np.isnan(got[0]) and list(got[1:]) == [1.0, 2.0]          # ileriye bakmaz


def test_long_levels_use_completed_bars():
    w = daily_bars(list(range(1, 61)) + [500], 0)                    # son mum oluşmakta (500) -> 52 hafta/geçen hafta'ya girmez
    m = daily_bars([10, 30, 20, 25], 0)
    lv = gw.long_levels(w, m)
    assert lv["w52"]["high"] == pytest.approx(60 * 1.01) and lv["prev_week"]["close"] == 60
    assert lv["ath"]["price"] == pytest.approx(30 * 1.01) and lv["prev_month"]["close"] == 20


def test_refresh_long_scales_comex_to_paxg(monkeypatch):
    import calendar
    t0 = calendar.timegm((2017, 1, 2, 4, 0, 0))
    n = 24 * 0 + 2600
    gc_d = daily_bars(np.linspace(1200, 4000, n), t0)
    m0 = calendar.timegm((2005, 1, 1, 4, 0, 0))
    gc_m = {k: v for k, v in daily_bars(np.linspace(400, 4000, 260), m0).items()}
    gc_m["ts"] = np.array([calendar.timegm((2005 + i // 12, i % 12 + 1, 1, 4, 0, 0)) for i in range(260)], dtype=np.int64)
    ut_d = daily_bars(np.linspace(3, 50, n), t0)
    ut_m = dict(gc_m, c=np.linspace(1.3, 50, 260), o=np.linspace(1.3, 50, 260), h=np.linspace(1.3, 50, 260), l=np.linspace(1.3, 50, 260))
    data = {("GC=F", "1d"): gc_d, ("GC=F", "1mo"): gc_m, ("TRY=X", "1d"): ut_d, ("TRY=X", "1mo"): ut_m}
    monkeypatch.setattr(gw, "fetch_yahoo", lambda sym, iv, rng, get=None: (data[(sym, iv)], {}))
    w = gw.GoldWatch(sender=lambda m: None)
    last = gc_d["ts"][-1]
    hours = np.arange(last - 80 * gw.D1, last + gw.D1, gw.H1, dtype=np.int64)
    w.raw["XAU"] = {"ts": hours, "o": None, "h": None, "l": None, "c": np.interp(hours, gc_d["ts"], gc_d["c"]) * 0.997}
    w._refresh_long()
    assert w.long_basis == pytest.approx(0.997, rel=1e-3)                 # vadeli -> spot ölçeği
    x = w.long_an["XAU"]
    assert x["tf"]["1hf"] and x["tf"]["1ay"] and x["weeks"] > 300 and x["months"] == 260
    assert x["levels"]["ath"]["price"] == pytest.approx(4000 * 1.01 * 0.997, rel=1e-3)
    g = w.long_an["GRAM"]["chart"]["1hf"][-1]["close"]
    assert g == pytest.approx(4000 * 0.997 * 50 / gw.GRAM_PER_OZ, rel=1e-3)
    ch = w.chart("XAU", "1ay")
    assert ch["ok"] is False or ch["long"]                                  # snapshot kurulmadan da çökmez


def test_merge_monthly_collapses_live_duplicate_row():
    import calendar
    ts = np.array([calendar.timegm((2026, 9, 1, 4, 0, 0)), calendar.timegm((2026, 10, 1, 4, 0, 0)),
                   calendar.timegm((2026, 10, 29, 15, 11, 0))], dtype=np.int64)       # Yahoo: son satır 'şu an' zamanlı
    b = {"ts": ts, "o": np.array([1.0, 2.0, 2.5]), "h": np.array([3.0, 4.0, 5.0]), "l": np.array([0.5, 1.5, 1.0]), "c": np.array([2.0, 2.4, 2.6])}
    m = gw.merge_monthly(b)
    assert len(m["ts"]) == 2 and m["o"][1] == 2.0 and m["h"][1] == 5.0 and m["l"][1] == 1.0 and m["c"][1] == 2.6
    lv = gw.long_levels(gw.resample_weekly(daily_bars(np.arange(1, 30), int(ts[0]))), m)
    assert lv["prev_month"]["high"] == 3.0                                             # geçen ay = Eylül, Ekim değil
