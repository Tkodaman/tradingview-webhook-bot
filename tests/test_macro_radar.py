"""Makro Olay Radarı + Haber Nabzı testleri (düz assert, ağ yok): python tests/test_macro_radar.py"""
import json, logging, os, sys, tempfile, time, types
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
m = types.ModuleType("core.logger"); m.logger = logging.getLogger("t"); sys.modules["core.logger"] = m

from services.engine import macro_event_radar as MR
from services.engine import news_pulse as NP
from services.engine import darwin_arena_rotation as AR

T0 = 1_800_000_000.0


def radar():
    return MR.MacroEventRadar(data_dir=tempfile.mkdtemp())


def pulse():
    d = tempfile.mkdtemp()
    p = NP.NewsPulse(data_dir=d)
    p.radar = radar()
    return p


# ------------------------------------------------------------------ ayrıştırma / sınıflama
def test_parse_actual_vs_expected():
    r = MR.parse_actual_vs_expected("U.S. CPI rose 0.4% vs 0.3% expected in September")
    assert r == {"actual": 0.4, "expected": 0.3}, r
    r = MR.parse_actual_vs_expected("Payrolls 227K vs 180K expected")
    assert r == {"actual": 227000.0, "expected": 180000.0}, r
    r = MR.parse_actual_vs_expected("CPI came in at 0.4%, compared with 0.3% expected")
    assert r and r["actual"] == 0.4 and r["expected"] == 0.3
    assert MR.parse_actual_vs_expected("Fed holds rates steady, Powell speaks") is None
    assert MR.parse_actual_vs_expected("") is None


def test_surprise_direction_by_kind():
    assert MR.surprise_score("CPI", 0.4, 0.3) == 1.0                    # sıcak enflasyon = şahin (+)
    assert MR.surprise_score("CPI", 0.2, 0.3) == -1.0                   # soğuk = güvercin (-)
    assert MR.surprise_score("JOBLESS", 260000, 230000) < 0             # başvuru yüksek = güvercin
    assert MR.surprise_score("UNEMPLOYMENT", 4.5, 4.2) < 0
    assert MR.surprise_score("CPI", None, 0.3) is None
    assert MR.classify_kind("Core CPI m/m") == "CORE_CPI" and MR.classify_kind("Non-Farm Employment Change") == "NFP"


def test_classify_context_sensitive():
    c = NP.classify("US September CPI above expectations as inflation stays hot")
    assert c["kind"] == "CPI" and c["direction"] < 0 and c["strength"] >= 0.8 and c["macro"]
    c = NP.classify("US CPI below expectations, cooler inflation")
    assert c["direction"] > 0
    c = NP.classify("Initial jobless claims above expectations")        # ters: claims yüksek = güvercin
    assert c["kind"] == "JOBLESS" and c["direction"] > 0
    c = NP.classify("Spot Bitcoin ETF inflows surge, record high")
    assert c["direction"] > 0 and "BTCUSDT" in c["symbols"] and c["crypto"]
    c = NP.classify("Exchange hacked, funds stolen, withdrawals halted")
    assert c["direction"] < 0 and c["strength"] >= 0.7
    weak = NP.classify("Rumor: exchange hacked, funds stolen")
    assert weak["strength"] < c["strength"]
    c = NP.classify("Powell signals higher for longer; $NVDA falls")
    assert "powell" in c["figures"] and "NVDA" in c["symbols"] and c["direction"] < 0


# ------------------------------------------------------------------ savunma merdiveni
def test_ladder_pre_event_and_surprise_decay():
    r = radar()
    ev = r.add_event("US CPI m/m", T0, 3, forecast=0.3, kind="CPI")
    assert r.get_defense(T0 - 7200)["level"] == 0
    d = r.get_defense(T0 - 1800)
    assert d["level"] == 1 and d["size_mult"] == 0.7 and not d["block_new_entries"]
    r.set_actual(ev["id"], 0.5, now=T0 + 60)                            # z = 2.0 -> L3
    d = r.get_defense(T0 + 120)
    assert d["level"] == 3 and d["block_new_entries"] and d["size_mult"] == 0.3
    assert r.get_defense(T0 + 60 + 5400 - 5)["level"] == 3
    assert r.get_defense(T0 + 60 + 5400 + 60)["level"] == 1             # kuyruk
    assert r.get_defense(T0 + 60 + 10900 + 100)["level"] == 0           # tamamen düştü


def test_ladder_moderate_and_dovish_surprise():
    r = radar()
    ev = r.add_event("US PPI", T0, 3, forecast=0.2, kind="PPI")
    r.set_actual(ev["id"], 0.3, now=T0 + 30)                            # z = 1.0 -> L2
    assert r.get_defense(T0 + 1000)["level"] == 2
    r2 = radar()
    ev = r2.add_event("US CPI", T0, 3, forecast=0.3, kind="CPI")
    r2.set_actual(ev["id"], 0.2, now=T0 + 30)                           # güvercin sürpriz
    assert r2.get_defense(T0 + 1500)["level"] == 0, "olumlu sürpriz savunma açmamalı (pencere dışında)"


def test_flash_and_tripwire_ttl():
    r = radar()
    r.report_flash(2, "iki kaynak sert makro haber", ttl_s=600, now=T0)
    assert r.get_defense(T0 + 10)["level"] == 2
    assert r.get_defense(T0 + 700)["level"] == 0


def test_blackout_only_on_fomc_day_not_every_day():
    r = radar()
    # ESKİ HATA: boş takvimde bile her hafta içi 18:45-19:10 UTC kilitleniyordu
    wk = datetime(2026, 10, 14, 18, 50, tzinfo=timezone.utc).timestamp()
    assert r.is_blackout_window_active(wk) == (False, "")
    cpi = r.add_event("US CPI", wk + 300, 3, forecast=0.3, kind="CPI")
    assert r.is_blackout_window_active(wk)[0] is False, "TÜFE için sabit karartma yok (kullanıcı kararı)"
    r.add_event("FOMC Federal Funds Rate", wk + 300, 3, kind="FOMC")
    assert r.is_blackout_window_active(wk)[0] is True
    assert r.get_defense(wk)["level"] == 2
    assert r.is_blackout_window_active(wk + 4000)[0] is False


def test_macro_fundamental_engine_uses_radar():
    from services.engine import macro_fundamental_engine as MF
    r = radar()
    MF_radar = MR.macro_event_radar
    MR.macro_event_radar.events, saved = [], MR.macro_event_radar.events
    try:
        MR.macro_event_radar._save = lambda: None
        assert MF.macro_fundamental_engine.is_blackout_window_active() == (False, "")
        MR.macro_event_radar.events.append({"id": "F", "title": "FOMC", "kind": "FOMC", "ts": time.time() + 300, "importance": 3})
        assert MF.macro_fundamental_engine.is_blackout_window_active()[0] is True
    finally:
        MR.macro_event_radar.events = saved


def test_calendar_refresh_free_json():
    r = radar()
    ts = datetime(2026, 10, 15, 8, 30, tzinfo=timezone.utc)
    rows = [
        {"title": "CPI m/m", "country": "USD", "date": "2026-10-15T04:30:00-04:00", "impact": "High", "forecast": "0.3%", "previous": "0.4%"},
        {"title": "German Ifo", "country": "EUR", "date": "2026-10-15T04:30:00-04:00", "impact": "High", "forecast": "", "previous": ""},
        {"title": "Low thing", "country": "USD", "date": "2026-10-15T04:30:00-04:00", "impact": "Low"},
        {"title": "Unemployment Claims", "country": "USD", "date": "2026-10-15T08:30:00-04:00", "impact": "Medium", "forecast": "230K", "previous": "225K"},
    ]
    r.http_get = lambda url: json.dumps(rows)
    assert r.refresh_calendar() == 2
    cpi = [e for e in r.events if e["kind"] == "CPI"][0]
    assert cpi["ts"] == ts.timestamp() and cpi["forecast"] == 0.3 and cpi["importance"] == 3
    jc = [e for e in r.events if e["kind"] == "JOBLESS"][0]
    assert jc["forecast"] == 230000.0
    r.http_get = lambda url: (_ for _ in ()).throw(RuntimeError("net down"))
    assert r.refresh_calendar() == 0 and len(r.events) == 2, "hata takvimi silmemeli"
    r2 = MR.MacroEventRadar(data_dir=r.data_dir)
    assert len(r2.events) == 2, "kalıcılık"


def test_ingest_headline_sets_surprise():
    r = radar()
    r.add_event("US CPI m/m", T0, 3, forecast=0.3, kind="CPI")
    ev = r.ingest_headline("U.S. CPI rose 0.5% vs 0.3% expected", now=T0 + 90)
    assert ev and ev["actual"] == 0.5 and ev["surprise"] == 2.0
    assert r.get_defense(T0 + 200)["level"] == 3
    assert r.ingest_headline("PPI rose 0.5% vs 0.3% expected", now=T0 + 90) is None   # ilgili olay yok


# ------------------------------------------------------------------ haber nabzı
RSS = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>{t}</title><description>{d}</description><pubDate>{p}</pubDate><link>http://x/{n}</link></item>
</channel></rss>"""


def rss(title, desc="", ts=None, n=1):
    ts = ts or time.time()
    p = datetime.fromtimestamp(ts, timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")
    return RSS.format(t=title, d=desc, p=p, n=n)


def test_parse_rss_atom_bluesky_telegram():
    items = NP.parse_rss(rss("Fed holds rates", "Powell says <b>patient</b>"))
    assert items and "Fed holds rates" in items[0]["title"] and "<b>" not in items[0]["text"] and items[0]["ts"]
    atom = '<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>A</title><summary>S</summary><link href="http://a"/><updated>2026-10-14T10:00:00Z</updated></entry></feed>'
    a = NP.parse_rss(atom)
    assert a[0]["link"] == "http://a" and a[0]["ts"]
    bs = json.dumps({"feed": [{"post": {"record": {"text": "BTC breaking out", "createdAt": "2026-10-14T10:00:00Z"}}}]})
    assert NP.parse_bluesky(bs, "x.bsky.social")[0]["text"] == "BTC breaking out"
    tg = '<div class="tgme_widget_message_wrap js-widget_message_wrap"><div class="tgme_widget_message"><div class="tgme_widget_message_text js-message_text">Fed <b>hawkish</b></div><time datetime="2026-10-14T10:00:00+00:00"></time></div></div>'
    t = NP.parse_telegram(tg, "chan")
    assert t and t[0]["text"] == "Fed hawkish"
    assert NP.parse_rss("<not xml") == []


def test_poll_dedupe_warmup_flash_and_two_source_l2():
    p = pulse()
    now = time.time()
    feeds = {"coindesk": rss("Markets calm", "", now - 100, 1), "investing_macro": rss("Quiet day", "", now - 100, 2)}
    def get(url):
        for k, v in p_urls.items():
            if url == v:
                return feeds.get(k, rss("nothing special", "", now, 99))
        raise RuntimeError("bilinmeyen url")
    p_urls = {s["name"]: s["url"] for s in p.sources}
    p.http_get = get
    p.sources = [s for s in p.sources if s["name"] in ("coindesk", "investing_macro")]
    n1 = p.poll_once(now)
    assert n1 == 2 and p.radar.get_defense(now)["level"] == 0, "ilk çekim ısınma: flaş tetiklemez"
    # sert haber, bir kaynak
    feeds["coindesk"] = rss("Fed hawkish: tariff war escalation triggers market crash", "", now + 5, 3)
    p._next_due.clear()
    p.poll_once(now + 60)
    d = p.radar.get_defense(now + 60)
    assert d["level"] == 1, d
    # ikinci bağımsız kaynak aynı yönde -> L2
    feeds["investing_macro"] = rss("Sanction escalation and selloff: stocks plunge, recession fears", "", now + 70, 4)
    p._next_due.clear()
    p.poll_once(now + 120)
    assert p.radar.get_defense(now + 120)["level"] == 2
    # tekilleştirme: aynı başlık tekrar eklenmez
    before = len(p.items)
    p._next_due.clear(); p.poll_once(now + 180)
    assert len(p.items) == before


def test_source_failure_isolated_with_backoff():
    p = pulse()
    now = time.time()
    p.sources = [{"name": "bad", "kind": "rss", "url": "u1", "weight": 1, "interval": 60},
                 {"name": "good", "kind": "rss", "url": "u2", "weight": 1, "interval": 60}]
    def get(url):
        if url == "u1":
            raise TimeoutError("boom")
        return rss("Bitcoin ETF inflows surge", "", now, 7)
    p.http_get = get
    assert p.poll_once(now) == 1
    assert p.health["bad"]["err"] == 1 and p.health["bad"]["backoff"] == 60 and "boom" in p.health["bad"]["last_error"]
    assert p.health["good"]["ok"] == 1
    assert p.poll_once(now + 10) == 0 and p.health["bad"]["err"] == 1, "geri çekilme süresinde tekrar denemez"
    p.poll_once(now + 70)
    assert p.health["bad"]["backoff"] == 120, "üstel geri çekilme"


def test_inflation_headline_drives_radar_via_pulse():
    p = pulse()
    now = time.time()
    p.radar.add_event("US CPI m/m", now - 120, 3, forecast=0.3, kind="CPI")
    p.sources = [{"name": "bls_latest", "kind": "rss", "url": "u", "weight": 1.5, "interval": 60}]
    p._warm.add("bls_latest")
    p.http_get = lambda url: rss("U.S. CPI rose 0.5% vs 0.3% expected", "", now - 30, 11)
    p.poll_once(now)
    d = p.radar.get_defense(now)
    assert d["level"] == 3 and any("sürpriz" in r for r in d["reasons"]), d


def test_aggregate_decay_and_external_signals_file_feeds_arena():
    p = pulse()
    now = time.time()
    p.known_symbols = lambda: {"BTCUSDT", "ETHUSDT", "NVDA"}
    p.sources = [{"name": "coindesk", "kind": "rss", "url": "u", "weight": 1.0, "interval": 60},
                 {"name": "bsky_trader", "kind": "bluesky", "url": "b", "handle": "t", "weight": 0.8, "interval": 60}]
    p._warm.update({"coindesk", "bsky_trader"})
    def get(url):
        if url == "u":
            return rss("Bitcoin ETF inflows surge to record high", "", now - 60, 21)
        return json.dumps({"feed": [{"post": {"record": {"text": "Exchange hacked, ETH funds stolen, ether crash", "createdAt": datetime.fromtimestamp(now - 60, timezone.utc).isoformat()}}}]})
    p.http_get = get
    p.poll_once(now)
    sig = p.write_signals(now)
    assert sig["BTCUSDT"]["news"] > 0, sig
    assert sig["ETHUSDT"]["social"] < 0, sig
    # bozunma: 6 saat sonra etki yarıdan azalır
    later = p.aggregate(now + 6 * 3600)
    assert abs(later["BTCUSDT"]["news"]) < abs(sig["BTCUSDT"]["news"]) * 0.5
    # Darwin Arena bu dosyayı okur
    a = AR.DarwinArenaRotation(data_dir=p.data_dir)
    a.regime_fn = lambda: {"regime": "", "stance": ""}
    t = {"symbol": "BTCUSDT", "market": "CRYPTO", "price": 100.0}
    s_with = a.score_asset(t, a.get_genes(), "")["score"]
    os.remove(p.signals_file)
    s_without = a.score_asset(t, a.get_genes(), "")["score"]
    assert s_with > s_without


def test_flash_override_for_council_hook():
    p = pulse()
    now = time.time()
    p.sources = [{"name": "coindesk", "kind": "rss", "url": "u", "weight": 1.0, "interval": 60}]
    p._warm.add("coindesk")
    p.http_get = lambda url: rss("Bitcoin exchange hacked, funds stolen, crash and depeg", "", now - 10, 31)
    p.poll_once(now)
    assert p.check_for_flash_override("BTCUSDT", now) == "EXTREME_BEAR"
    assert p.check_for_flash_override("NVDA", now) == "NONE"


# ------------------------------------------------------------------ öncü göstergeler
def chart(values, step=300, t0=T0):
    ts = [int(t0 + i * step) for i in range(len(values))]
    return json.dumps({"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [{"close": values}]}}]}})


def test_change_over_and_tripwires():
    c = NP.change_over(chart([100, 100, 100, 100, 100, 100, 99.0]), 30)
    assert c and round(c["pct"], 2) == -1.0 and c["last"] == 99.0
    assert NP.change_over("garbage") is None and NP.change_over(chart([1, 2])) is None
    trips = NP.evaluate_tripwires({"DXY": {"pct": 0.4, "abs": .4}, "NQ": {"pct": -0.7, "abs": -100}})
    assert [t["level"] for t in trips] == [1]
    trips = NP.evaluate_tripwires({"US10Y": {"pct": 1.9, "abs": 0.09}, "NQ": {"pct": -0.8, "abs": -1}, "DXY": {"pct": 0.1, "abs": 0}})
    assert any(t["level"] == 2 for t in trips)
    assert NP.evaluate_tripwires({"DXY": {"pct": 0.05, "abs": 0}, "NQ": {"pct": -0.1, "abs": 0}}) == []
    trips = NP.evaluate_tripwires({"NQ": {"pct": -0.2, "abs": 0}, "BTC_FUNDING": 0.0008})
    assert trips and trips[0]["level"] == 1


def test_poll_lead_indicators_feeds_radar_and_survives_failures():
    p = pulse()
    now = time.time()
    def get(url):
        if "DX-Y.NYB" in url:
            return chart([100, 100, 100, 100, 100, 100, 100.5])
        if "NQ%3DF" in url or "NQ=F" in url:
            return chart([20000, 20000, 20000, 20000, 20000, 20000, 19850])
        if "binance" in url:
            raise RuntimeError("geo-block")
        raise RuntimeError("down")
    p.http_get = get
    trips = p.poll_lead_indicators(now)
    assert trips and p.radar.get_defense(now)["level"] == 1
    assert "DXY" in p.lead and "BTC_FUNDING" not in p.lead


# ------------------------------------------------------------------ entegrasyonlar
def test_arena_extra_wave_throttled_by_macro_level():
    d = tempfile.mkdtemp()
    a = AR.DarwinArenaRotation(data_dir=d)
    a.regime_fn = lambda: {"regime": "TRENDING_BULL", "stance": "ATTACK"}
    a.macro_level_fn = lambda: 2
    q = a._wave_quota("EXTRA")
    assert q["CRYPTO"] == 2 and q["NASDAQ"] == 2 and q["BIST"] == 2
    assert a._wave_quota("ROTATION") == {"CRYPTO": 4, "NASDAQ": 4, "BIST": 2}
    a.macro_level_fn = lambda: 0
    assert a._wave_quota("EXTRA")["CRYPTO"] == 4


def test_news_macro_feed_direction_fix():
    for name in ("feedparser", "deep_translator"):
        if name not in sys.modules:
            try:
                __import__(name)
            except Exception:
                mod = types.ModuleType(name); mod.GoogleTranslator = object; mod.parse = lambda *_: None
                sys.modules[name] = mod
    from services.data_ingestion import news_macro_feed as NF
    svc = NF.NewsMacroFeedService()
    hot = svc.analyze_text_sentiment("US CPI above expectations as inflation accelerates")
    cool = svc.analyze_text_sentiment("US CPI below expectations, inflation cools")
    assert hot["sentiment_score"] < -50 and hot["macro_impact_score"] >= 70
    assert cool["sentiment_score"] > 50, "eski kod 'inflation'ı hep negatif sayıyordu"


def test_order_router_and_livestream_hooks_present():
    src = open(os.path.join(ROOT, "services", "order_router.py"), encoding="utf-8").read()
    assert "macro_event_radar" in src and "size_mult" in src
    src = open(os.path.join(ROOT, "services", "market_feed", "live_stream.py"), encoding="utf-8").read()
    assert "block_new_entries" in src


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
