"""Dinamik hedef liste KUTUCUKLARI — gerçek tarayıcı (Chromium/Playwright) testi.
Çalıştır: python tests/test_frontend_dashboard.py   (ağ yok: API'ler sahte, CDN engelli)"""
import json, os, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import re
HTML = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()
# Jinja şablonu: sunucu tarafı yer tutucuları test için sabitlenir (içerik/mantık değişmez)
HTML = re.sub(r"\{%\s*include[^%]*%\}", "", HTML)
HTML = re.sub(r"\{%[^%]*%\}", "", HTML)
HTML = HTML.replace("{{ settings.base_portfolio_size }}", "10000").replace("{{ settings.dynamic_capital_allocation_pct }}", "10")
HTML = re.sub(r"\{\{[^}]*\}\}", "", HTML)

try:
    from playwright.sync_api import sync_playwright
except Exception:
    print("playwright yok: ön yüz testi ATLANDI")
    if "pytest" in sys.modules:
        import pytest
        pytest.skip("playwright yok", allow_module_level=True)   # sys.exit pytest toplamayı tümden durduruyordu
    sys.exit(0)

NOW = time.time()
def it(sym, tier, conf, **kw):
    d = {"symbol": sym, "market": "CRYPTO", "price": 10.0, "change_pct": 0.3, "rsi": 48.0, "volume_ratio": 1.8, "xray_ratio": 1.2,
         "cmf": 0.08, "atr_pct": 3.0, "adx": 26.0, "decision": "BUY", "decision_gate": "ALLOW_ENTRY", "tier": tier,
         "confidence_score": conf, "rank_key": conf + 5, "runway_pct": 6.0, "podium_eligible": tier >= 2, "is_reversal": False,
         "momentum_phase": "ACCUMULATION", "badge": "🌟 KURUMSAL BİRİKİM", "reason": f"backend-neden-{sym}", "is_market_open": True,
         "data_age_seconds": 3.0}
    d.update(kw); return d

SPRING = it("SPRINGUSDT", 4, 95.0, xray_age_s=4.0, xray_window_min=45, xray_source="BINANCE_TAKER", momentum_phase="COILED_SPRING", badge="💎 VCP SIKIŞMASI", reason="💎 Yay Gerildi: backend", xray_ratio=1.6, change_pct=-0.1, rsi=44.0, volume_ratio=1.1)
ACC = it("ACCUSDT", 2, 70.0)
LATE = it("LATEUSDT", 1, 90.0, momentum_phase="LATE_MOMENTUM", badge="⏸️ GEÇ KALINDI / DÜZELTME", rsi=62.0, change_pct=4.0, volume_ratio=2.5, decision="WAIT", reason="backend-late")
BLK = it("BLKUSDT", -1, 0.0, momentum_phase="COILED_SPRING", badge="💎 VCP SIKIŞMASI", decision_gate="DATA_BLOCKED", xray_ratio=-1.0, volume_ratio=1.5, reason="backend-blk")
LEGACY = {"symbol": "OLDUSDT", "market": "CRYPTO", "price": 5.0, "change_pct": 0.2, "rsi": 55.0, "volume_ratio": 1.6, "cmf": 0.1, "xray_ratio": -1.0,
          "decision": "WAIT", "confidence_score": 40.0, "reason": "eski-biçim"}      # tier/badge yok -> eski veri biçimi

def payload(items):
    return {"missed_risers": state.get("missed"), "status": "ok", "timestamp": NOW, "markets_overview": {"CRYPTO": {"is_open": True, "status_badge": "🟢"},
            "BIST": {"is_open": False, "status_badge": "🔴"}, "NASDAQ": {"is_open": False, "status_badge": "🔴"}},
            "grouped": {"CRYPTO": items, "BIST": [], "NASDAQ": []}, "matrix": items, "total_monitored_assets": len(items)}

PASS = 0
def ok(n, c, x=""):
    global PASS
    assert c, f"FAIL: {n} {x}"; PASS += 1; print(f"  ✓ {n}")

state = {"mode": "ok", "items": [SPRING, ACC, LATE, BLK, LEGACY]}
def handler(route):
    url = route.request.url
    if url.startswith("http://dash.test/api/market/live-matrix"):
        if state["mode"] == "fail":
            return route.fulfill(status=500, body="boom")
        return route.fulfill(status=200, content_type="application/json", body=json.dumps(payload(state["items"])))
    if url.startswith("http://dash.test/api/engine/news/"):
        state["news_calls"] = state.get("news_calls", 0) + 1
        body = {"symbol": "SPRINGUSDT", "scanned": True, "evidence_ok": True, "pts": 1.8, "score": 0.45, "n": 2, "sources": ["google_news", "yahoo_symbol"],
                "items": [{"title": "SPRING listing <b>x</b>", "link": "https://example.com/a", "source": "google_news", "age_min": 12.0, "direction": 0.6, "strength": 0.55},
                          {"title": "Unsafe link item", "link": "javascript:alert(1)", "source": "yahoo_symbol", "age_min": 30.0, "direction": -0.5, "strength": 0.4}]}
        return route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    if url.startswith("http://dash.test/api/engine/explain/"):
        body = {"symbol": "SPRINGUSDT", "headline": "SPRINGUSDT #1/5 — VCP sıkışma (en üst)", "lines": ["SPRINGUSDT #1/5 — VCP sıkışma (en üst), faz COILED_SPRING, güven %95.0.", "Podyum şartlarının <b>hepsi</b> geçti."],
                "parts": [{"key": "state_bonus", "label": "Faz bonusu/cezası", "pts": 25.0}, {"key": "darwin", "label": "Darwin arena", "pts": -2.0}],
                "gates": [{"name": "Veri", "ok": True, "detail": "tam"}, {"name": "İvme (geç kalma)", "ok": False, "detail": "aşıldı: chg_1h+3.0%"}], "blockers": []}
        return route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    if url.startswith("http://dash.test/api/engine/system-truth"):
        body = {"quota": {"per_market": {"CRYPTO": 4, "NASDAQ": 4, "BIST": 2}, "total_max": 10}, "risk": {"open_real": 2, "last3_real_losses": True, "lot_mult_cooldown": 0.25},
                "loss_guard": {"mode": "PROBE", "regime": "CHOPPY", "why": "rejim zararda"}, "macro": {"level": 2, "block_new_entries": True, "reasons": ["FOMC"]},
                "tape": {"CRYPTO": "RISK_OFF"}, "darwin": {"winners": 3, "penalized": 1, "boost_min": -8.0, "boost_max": 5.0}, "final_check": "3 kural — kural tabanlı, LLM değil"}
        return route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
    if url.startswith("http://dash.test/api/"):
        return route.fulfill(status=200, content_type="application/json", body="{}")
    if url == "http://dash.test/":
        return route.fulfill(status=200, content_type="text/html; charset=utf-8", body=HTML)
    return route.abort()

with sync_playwright() as p:
    br = p.chromium.launch()
    pg = br.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.on("console", lambda m: errs.append("console:" + m.text) if m.type == "error" and "fetchLiveMatrix" in m.text else None)
    pg.route("**/*", handler)
    pg.goto("http://dash.test/", wait_until="domcontentloaded")
    pg.wait_for_selector("#heatmap-box-SPRINGUSDT", timeout=15000)

    def box(sym):
        return pg.evaluate("""s => { const b = document.getElementById('heatmap-box-' + s); if (!b) return null;
            return { order: Number(b.style.order), rank: b.querySelector('.rank-badge').innerText, rec: b.querySelector('.ai-rec-text').innerText,
                     conf: b.querySelector('.conf-badge-wrap').innerText, row2: b.querySelector('.vol-rsi').innerText,
                     hedef: b.querySelector('.hedef-price').innerText, title: b.title, rowHtml: b.querySelector('.vol-rsi').innerHTML }; }""", sym)

    print("— F1 sıra ve madalya")
    b = {s: box(s) for s in ("SPRINGUSDT", "ACCUSDT", "LATEUSDT", "BLKUSDT", "OLDUSDT")}
    ok("backend sırası korunur", [b[s]["order"] for s in ("SPRINGUSDT", "ACCUSDT", "LATEUSDT", "BLKUSDT", "OLDUSDT")] == [0, 1, 2, 3, 4])
    ok("1. uygun adaya altın", b["SPRINGUSDT"]["rank"] == "🥇" and b["ACCUSDT"]["rank"] == "🥈")
    ok("geç kalınmış varlık madalya almaz (3. sırada olsa da)", b["LATEUSDT"]["rank"] == "#3", b["LATEUSDT"]["rank"])
    ok("bloklu varlık madalya almaz", b["BLKUSDT"]["rank"] == "#4")
    ok("bloklu varlıkta 'Güven %0.0' yazmaz: VERİ EKSİK rozeti", "VERİ EKSİK" in b["BLKUSDT"]["conf"] and "%0.0" not in b["BLKUSDT"]["conf"] and "%-" not in b["BLKUSDT"]["conf"], b["BLKUSDT"]["conf"])

    print("— F2 backend kararı ezilmez")
    ok("VCP açıklaması backend'den (FOMO TUZAĞI yazılmaz)", b["SPRINGUSDT"]["rec"] == "💎 Yay Gerildi: backend", b["SPRINGUSDT"]["rec"])
    ok("bloklu: -1 sentinel 'ÖLÜMCÜL TUZAK' üretmez", "TUZAK" not in b["BLKUSDT"]["rec"] and b["BLKUSDT"]["rec"] == "backend-blk")
    ok("eski biçimde de -1 sentinel tuzak sayılmaz", "TUZAK" not in b["OLDUSDT"]["rec"] and "KAPİTÜL" not in b["OLDUSDT"]["rec"], b["OLDUSDT"]["rec"])

    print("— F3 doğru veri gösterimi")
    ok("VCP rozeti görünür", "VCP YAY" in b["SPRINGUSDT"]["conf"], b["SPRINGUSDT"]["conf"])
    ok("geç kalındı rozeti görünür", "GEÇ KALINDI" in b["LATEUSDT"]["conf"])
    ok("güven değeri", "95.0" in b["SPRINGUSDT"]["conf"] and "70.0" in b["ACCUSDT"]["conf"])
    ok("gerçek XR '~' işaretsiz", "XR: 1.60" in b["SPRINGUSDT"]["row2"], b["SPRINGUSDT"]["row2"])
    ok("gerçek XR yoksa XR UYDURULMAZ (sentinel -1 dahil)", "XR" not in b["OLDUSDT"]["row2"] and "YÜKLENİYOR" not in b["OLDUSDT"]["row2"], b["OLDUSDT"]["row2"])
    tip = pg.evaluate("document.querySelector('#heatmap-box-SPRINGUSDT .vol-rsi span[title^=\"Gerçek Binance\"]')?.title || ''")
    ok("XR ipucu: kaynak + pencere + yaş", "son 45 dk" in tip and "sn önce" in tip, tip)
    ok("bloklu varlıkta -1 sentinel XR rozeti yok", "XR" not in b["BLKUSDT"]["row2"], b["BLKUSDT"]["row2"])
    ok("bloklu varlıkta hedef '—'", "—" in b["BLKUSDT"]["hedef"], b["BLKUSDT"]["hedef"])
    ok("açık kapılı varlıkta hedef yüzdesi runway (6.0%)", "6.0%" in b["SPRINGUSDT"]["hedef"], b["SPRINGUSDT"]["hedef"])
    ok("tooltip sıralama puanı + veri yaşı", "Sıralama puanı: 100.0" in b["SPRINGUSDT"]["title"] and "Veri yaşı: 3" in b["SPRINGUSDT"]["title"], b["SPRINGUSDT"]["title"])

    state["items"] = [SPRING, dict(it("NODATAUSDT", -1, 0.0, decision_gate="DATA_BLOCKED", rsi=None, volume_ratio=None, cmf=None, xray_ratio=None, atr_pct=None, runway_pct=None, momentum_phase="NEUTRAL", badge="👁️ İZLEMEDE"))]
    pg.evaluate("fetchLiveMatrix()"); pg.wait_for_timeout(400)
    nd = box("NODATAUSDT")
    ok("eksik veri '-' gösterilir, uydurma sayı yok", "RSI(MTF):-" in nd["row2"].replace(" ", "") and "Hac:-" in nd["row2"].replace(" ", "") and "XR" not in nd["row2"], nd["row2"])
    ok("eksik veride hedef '—'", "—" in nd["hedef"], nd["hedef"])
    state["items"] = [SPRING, ACC, LATE, BLK, LEGACY]

    print("— F4 'ramak kala/füze' kuralı yükselmişi seçmez")
    r = pg.evaluate("""([a,c,d,e]) => [isMissileOpportunity(a), isMissileOpportunity(c), isMissileOpportunity(d), isMissileOpportunity(e)]""", [SPRING, ACC, LATE, LEGACY])
    ok("VCP füze adayı", r[0] is True)
    ok("tier-2 birikim füze değil", r[1] is False)
    ok("RSI62/chg+4 yükselmiş füze DEĞİL (eski kuralda True idi)", r[2] is False)
    ok("eski biçim eski kurala düşer", r[3] is False)
    legacy_old = pg.evaluate("""() => { const x = {decision:'BUY', change_pct:4.0, volume_ratio:2.5, rsi:62, cmf:0.1, adx:30, confidence_score:90}; return isMissileOpportunity(x); }""")
    ok("tier/podyum alanı yoksa eski kural çalışır (geri uyum)", legacy_old is True)

    print("— F5 saf yardımcılar")
    ok("sanitizeXray", pg.evaluate("[sanitizeXray(-1), sanitizeXray(0), sanitizeXray(null), sanitizeXray('x'), sanitizeXray(1.3)]") == [None, None, None, None, 1.3])
    ok("rankDisplay", pg.evaluate("[rankDisplay(1,{podium_eligible:true}).text, rankDisplay(1,{podium_eligible:false}).text, rankDisplay(5,{}).text, rankDisplay(2,{}).text]") == ["🥇", "#1", "#5", "🥈"])
    ok("isAuthoritative", pg.evaluate("[isAuthoritative({tier:1,badge:'x'}), isAuthoritative({tier:1}), isAuthoritative({badge:'x'}), isAuthoritative({tier:2,badge:'x',is_reversal:true})]") == [True, False, False, False])

    print("— F6 canlılık / bayat veri")
    pg.evaluate("fetchLiveMatrix()"); pg.wait_for_timeout(300)
    chip = pg.evaluate("({t: document.getElementById('matrixFreshnessChip').textContent, s: document.getElementById('matrixFreshnessChip').dataset.stale})")
    ok("başarılı çekimde CANLI", "CANLI" in chip["t"] and chip["s"] == "0", str(chip))
    state["mode"] = "fail"
    pg.evaluate("fetchLiveMatrix()"); pg.wait_for_timeout(200)
    pg.evaluate("fetchLiveMatrix()"); pg.wait_for_timeout(300)
    chip = pg.evaluate("({t: document.getElementById('matrixFreshnessChip').textContent, s: document.getElementById('matrixFreshnessChip').dataset.stale, o: document.getElementById('top15CryptoBody').style.opacity})")
    ok("2 başarısız çekimde BAYAT uyarısı + kutular solar", "BAYAT" in chip["t"] and chip["s"] == "1" and chip["o"] == "0.45", str(chip))
    state["mode"] = "ok"
    pg.evaluate("fetchLiveMatrix()"); pg.wait_for_timeout(300)
    chip = pg.evaluate("({t: document.getElementById('matrixFreshnessChip').textContent, o: document.getElementById('top15CryptoBody').style.opacity})")
    ok("toparlanınca CANLI'ya döner", "CANLI" in chip["t"] and chip["o"] == "", str(chip))
    ok("30 sn eski veri BAYAT sayılır", pg.evaluate("matrixFreshnessState(100000, 60000, 0).stale") is True and pg.evaluate("matrixFreshnessState(100000, 90000, 0).stale") is False)

    print("— F7 sıra değişimi (yarış) DOM'a yansır")
    state["items"] = [ACC, SPRING, LATE, BLK, LEGACY]
    pg.evaluate("fetchLiveMatrix()"); pg.wait_for_timeout(400)
    b2 = {s: box(s) for s in ("SPRINGUSDT", "ACCUSDT")}
    ok("yeni sıra ve madalya", b2["ACCUSDT"]["order"] == 0 and b2["ACCUSDT"]["rank"] == "🥇" and b2["SPRINGUSDT"]["rank"] == "🥈")
    state["items"] = [ACC]
    pg.evaluate("fetchLiveMatrix()"); pg.wait_for_timeout(400)
    ok("listeden düşen kutu DOM'dan kalkar", pg.evaluate("document.getElementById('heatmap-box-LATEUSDT')") is None)

    print("— F8 gerçek haber rozeti + etkileşimli panel")
    state["items"] = [dict(SPRING, news_scanned=True, news_n=2, news_score=0.45, news_pts=1.8, news_sources=["google_news"], news_top="SPRING listing"),
                      dict(ACC, news_scanned=False, news_n=0, news_score=None, news_pts=0.0),
                      dict(LATE, news_scanned=True, news_n=0, news_score=None, news_pts=0.0),
                      dict(BLK, news_scanned=True, news_n=3, news_score=None, news_pts=0.0)]
    pg.evaluate("fetchLiveMatrix()"); pg.wait_for_timeout(500)
    chips = pg.evaluate("""() => Object.fromEntries([...document.querySelectorAll('.news-chip')].map(c => [c.dataset.sym, {t: c.innerText, title: c.title}]))""")
    ok("haberli varlık: sayı + puan payı", "2" in chips["SPRINGUSDT"]["t"] and "+1.8" in chips["SPRINGUSDT"]["t"], str(chips.get("SPRINGUSDT")))
    ok("taranmamış: nötr '📰…' (uydurma yok)", chips["ACCUSDT"]["t"].startswith("📰…") and "henüz yapılmadı" in chips["ACCUSDT"]["title"])
    ok("haber yok: 📰0, puan etkisi yok", chips["LATEUSDT"]["t"] == "📰0" and "puan etkisi yok" in chips["LATEUSDT"]["title"])
    ok("kanıt yetersiz: puan göstermez", chips["BLKUSDT"]["t"] == "📰3" and "yetersiz" in chips["BLKUSDT"]["title"], str(chips["BLKUSDT"]))
    pg.click("#heatmap-box-SPRINGUSDT .news-chip"); pg.wait_for_selector("#news-panel-modal a", timeout=5000)
    panel = pg.evaluate("document.getElementById('news-panel-modal').innerText")
    ok("panel gerçek başlık + kaynak + puan payı", "SPRING listing" in panel and "google_news" in panel and "+1.8" in panel, panel[:200])
    ok("HTML enjeksiyonu kaçırılır (<b> etiketi oluşmaz)", pg.evaluate("document.querySelectorAll('#news-panel-modal b').length") <= 3 and "<b>" in panel)
    hrefs = pg.evaluate("[...document.querySelectorAll('#news-panel-modal a')].map(a => a.href)")
    ok("yalnız http(s) bağlantı tıklanabilir (javascript: engellenir)", hrefs == ["https://example.com/a"], str(hrefs))
    ok("bağlantı güvenli (noopener)", "noopener" in pg.evaluate("document.querySelector('#news-panel-modal a').rel"))
    c0 = state.get("news_calls", 0)
    pg.click("#news-panel-modal .np-refresh"); pg.wait_for_timeout(500)
    ok("yenile düğmesi API'yi yeniden çağırır", state.get("news_calls", 0) == c0 + 1)
    pg.click("#news-panel-modal .np-close")
    ok("kapat düğmesi paneli kaldırır", pg.evaluate("document.getElementById('news-panel-modal')") is None)
    state["items"] = [ACC]

    print("— F9 çok zaman dilimli kanıt rozeti")
    MT = lambda m, v, h, mac, comp=0.7: {"composite": comp, "layers": {"micro": m, "inter": h, "macro": mac}, "coverage": {"micro": 1, "inter": 1, "macro": 1}, "pts": 30.0,
                                         "weights_mode": "PRIOR", "trigger": {"muazzam": v, "vol_q": 0.93, "cmf_q": 0.81, "xr_exhaustion": False, "measured": True, "actionable": True}}
    state["items"] = [dict(SPRING, mtf=MT(0.7, True, -0.4, 0.05)), dict(ACC, mtf=None), dict(LATE, mtf=MT(None, False, 0.5, 0.5)),
                      dict(BLK, mtf=dict(MT(0.2, False, 0.1, 0.1), trigger={"muazzam": False, "vol_q": 0.2, "cmf_q": 0.2, "xr_exhaustion": True, "measured": True, "actionable": True}))]
    pg.evaluate("fetchLiveMatrix()"); pg.wait_for_timeout(500)
    chips = pg.evaluate("""() => Object.fromEntries([...document.querySelectorAll('.mtf-chip')].map(c => [c.closest('[id^=heatmap-box-]').id.replace('heatmap-box-', ''), {t: c.innerText, title: c.title}]))""")
    ok("tetikli varlık: 🎯 + katman okları (μ▲ H▼ M●)", "🎯" in chips["SPRINGUSDT"]["t"] and "μ▲" in chips["SPRINGUSDT"]["t"] and "H▼" in chips["SPRINGUSDT"]["t"] and "M●" in chips["SPRINGUSDT"]["t"], str(chips.get("SPRINGUSDT")))
    ok("ipucu: katman skorları, pay, tetik yüzdeleri, dürüst uyarı", "Mikro 5-15m +0.70" in chips["SPRINGUSDT"]["title"] and "30.0/45" in chips["SPRINGUSDT"]["title"] and "garanti DEĞİL" in chips["SPRINGUSDT"]["title"] and "Hacim %93" in chips["SPRINGUSDT"]["title"])
    ok("mtf yoksa rozet GÖSTERİLMEZ (uydurma yok)", "ACCUSDT" not in chips)
    ok("eksik katman '·' ile gösterilir (uydurma değer yok)", "μ·" in chips["LATEUSDT"]["t"] and "🎯" not in chips["LATEUSDT"]["t"], str(chips.get("LATEUSDT")))
    ok("XR aşırı uç uyarısı ipucunda", "XR aşırı uçta" in chips["BLKUSDT"]["title"])
    state["items"] = [dict(SPRING, mtf=dict(MT(0.7, True, 0.1, 0.1), trigger={"muazzam": True, "vol_q": 0.95, "cmf_q": 0.9, "xr_exhaustion": False, "measured": False, "actionable": True})),
                      dict(ACC, mtf=dict(MT(0.7, True, 0.1, 0.1), trigger={"muazzam": True, "vol_q": 0.95, "cmf_q": 0.9, "xr_exhaustion": False, "measured": True, "actionable": False}))]
    pg.evaluate("fetchLiveMatrix()"); pg.wait_for_timeout(500)
    chips2 = pg.evaluate("""() => Object.fromEntries([...document.querySelectorAll('.mtf-chip')].map(c => [c.closest('[id^=heatmap-box-]').id.replace('heatmap-box-', ''), {t: c.innerText, title: c.title}]))""")
    ok("ölçülmemiş piyasada (NASDAQ/BIST) 🎯 YOK, gri ⚡ ve 'ÖLÇÜLMEDİ' uyarısı", "🎯" not in chips2["SPRINGUSDT"]["t"] and "⚡" in chips2["SPRINGUSDT"]["t"] and "ÖLÇÜLMEDİ" in chips2["SPRINGUSDT"]["title"], str(chips2.get("SPRINGUSDT")))
    ok("rütbe/kapı uygun değilse (actionable False) 🎯 YOK, 'destek verilmedi'", "🎯" not in chips2["ACCUSDT"]["t"] and "destek verilmedi" in chips2["ACCUSDT"]["title"], str(chips2.get("ACCUSDT")))
    state["items"] = [dict(SPRING, mtf=MT(0.7, True, -0.4, 0.05)), dict(ACC, mtf=None), dict(LATE, mtf=MT(None, False, 0.5, 0.5)),
                      dict(BLK, mtf=dict(MT(0.2, False, 0.1, 0.1), trigger={"muazzam": False, "vol_q": 0.2, "cmf_q": 0.2, "xr_exhaustion": True, "measured": True, "actionable": True}))]
    pg.evaluate("fetchLiveMatrix()"); pg.wait_for_timeout(500)
    ok("haber rozeti ile birlikte aynı satırda (news-badge-wrap)", pg.evaluate("document.querySelectorAll('.news-badge-wrap .mtf-chip').length") >= 3)
    print("— F-MR kaçırılan yükselenler şeridi")
    state["missed"] = {"min_pct_2h": 1.5, "min_n": 30, "updated": 1, "items": [
        {"symbol": "DUSKUSDT", "market": "CRYPTO", "price": 0.1099, "pct_2h": 7.53, "pct_day": 7.5, "status": "ELENDİ", "phase": "LATE_MOMENTUM", "tier": 1,
         "reasons": [{"code": "RUNWAY", "text": "Yol %0.8 < %3.0 (üstte duvar)"}, {"code": "FLOW", "text": "Alım akışı <b>yok</b>"}], "breakout_try": True, "rsi": 55.3, "vol": 4.25,
         "verdict": "KAÇIRILDI", "since_seen_pct": 2.4, "first_seen_ago_min": 130},
        {"symbol": "OKUSDT", "market": "CRYPTO", "price": 12.5, "pct_2h": 3.1, "pct_day": 3.0, "status": "ADAY", "phase": "ACCUMULATION", "tier": 2,
         "reasons": [], "breakout_try": False, "rsi": 50.0, "vol": 1.9}],
        "gates": [{"code": "RUNWAY", "label": "Yol / duvar", "n": 12, "missed": 5, "rate": 0.42, "avg_after": 1.1, "advice": "kanıt birikiyor 12/30"}]}
    state["items"] = [SPRING, ACC]
    pg.evaluate("fetchLiveMatrix()"); pg.wait_for_timeout(500)
    strip = pg.evaluate("document.getElementById('missedRisersStrip').innerText")
    ok("şerit: yükselen + neden + durum görünür", "DUSKUSDT" in strip and "Yol %0.8" in strip and "ELENDİ" in strip and "PODYUM ADAYI" in strip, strip)
    ok("şerit: kırılım denemesi + defter sonucu", "duvar kırılım denemesi" in strip and "KAÇIRILDI" in strip, strip)
    ok("şerit: neden metni HTML olarak yorumlanmaz (XSS yok)", pg.evaluate("document.querySelectorAll('#missedRisersStrip b').length") == 2 and "<b>yok</b>" in strip, strip)
    ev = pg.evaluate("document.getElementById('missedGateEvidence').innerText")
    ok("kapı kanıtı n ve öneri gösterir (kanıt yetersizse gevşetme yok)", "Yol / duvar" in ev and "n=12" in ev and "kanıt birikiyor 12/30" in ev and "GEVŞETME" not in ev, ev)
    print("— F-KI karar izi + sistem gerçekliği")
    pg.evaluate("window.__bot = []; window.appendMessage = (r, h) => window.__bot.push(h); window.toggleCopilot = () => {};")
    pg.evaluate("explainSymbol('SPRINGUSDT')"); pg.wait_for_timeout(500)
    kb = pg.evaluate("(window.__bot || []).join(' ')")
    ok("karar izi: başlık + puan dökümü + kapılar basılır", "KARAR İZİ" in kb and "Faz bonusu" in kb and "İvme (geç kalma)" in kb and "⛔" in kb, kb[:300])
    ok("karar izi metni HTML yorumlanmaz (XSS yok)", "&lt;b&gt;hepsi&lt;/b&gt;" in kb, kb[:300])
    pg.evaluate("window.__bot = []")
    pg.dispatch_event("#heatmap-box-SPRINGUSDT", "contextmenu"); pg.wait_for_timeout(500)
    ok("kutucukta sağ tık karar izini açar", "KARAR İZİ" in pg.evaluate("(window.__bot || []).join(' ')"))
    pg.evaluate("fetchSystemTruth()"); pg.wait_for_timeout(400)
    intel = pg.evaluate("(() => { const p = getCategorizedIntelThoughts(); return p.risk.concat(p.council).join(' | '); })()")
    ok("istihbarat şeridi canlı değerden: kota/lot/kayıp koruması/makro/yön/Darwin", all(x in intel for x in ("kripto 4", "0.25x", "PROBE", "L2", "RISK_OFF", "3 kanıtlı kazanan", "LLM değil")), intel[:400])
    ok("eski sabit iddialar şeritte yok", "24 kantitatif" not in intel and "milisaniyelik" not in intel and "+3.5 puan" not in intel, intel[:300])
    state["missed"] = None
    pg.evaluate("fetchLiveMatrix()"); pg.wait_for_timeout(400)
    ok("veri yokken şerit çökmez, bilgi metni verir", "Elenen yükselen yok" in pg.evaluate("document.getElementById('missedRisersStrip').innerText"))
    state["items"] = [ACC]
    real_errs = [e for e in errs if "Chart" not in e and not e.startswith("console:")]
    ok("sayfa JS hatası yok (Chart.js CDN engelli hariç)", not real_errs, str(real_errs[:3]))
    br.close()
print(f"\nTAMAM: {PASS} ön yüz kontrolü geçti")
