"""Sembol bazlı gerçek haber köprüsü: ayrıştırma, alaka, bağımsızlık, adil tarama, dayanıklılık (python tests/test_symbol_news.py)"""
import os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
n = 0
def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1; print("  ✓", name)
from email.utils import format_datetime
from datetime import datetime, timezone, timedelta
from services.engine import symbol_news as SN
from services.engine.symbol_news import SymbolNews, relevant, build_queries, classify_item, score_items, outlet_of

def rss(*entries):
    now = datetime.now(timezone.utc)
    items = "".join(f"<item><title>{t}</title><link>{l}</link><description>{d}</description><pubDate>{format_datetime(now - timedelta(minutes=m))}</pubDate></item>"
                    for t, l, d, m in entries)
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{items}</channel></rss>'

# alaka
ok("ticker başlıkta bağımsız kelime", relevant("NVIDIA (NASDAQ:NVDA) Shares Down", "NVDA") and not relevant("UPS Will Miss Estimates", "NVDA"))
ok("alt-string eşleşmez", not relevant("ABBVIE rises", "BBV") and not relevant("PENDLEXYZ", "PENDLE"))
ok("≤2 harfli ticker aranmaz (gürültü)", not relevant("A great day for V and T", "V"))
ok("≤3 harf büyük harf şartı", relevant("Sui (SUI) Drops", "SUI") and not relevant("sui generis ruling", "SUI"))
ok("sorgu: BIST için KAP haberleri dahil", {q["source"] for q in build_queries("THYAO", "BIST")} == {"google_news_tr", "kap_haberleri"})
ok("sorgu: kripto tabanı (USDT atılır)", "SUI+crypto" in build_queries("SUIUSDT", "CRYPTO")[0]["url"])
ok("yayıncı bağımsızlığı", outlet_of("Hisse düştü - Finans Hattı", "google_news_tr") == "finans hattı" and outlet_of("x", "yahoo_symbol") == "Yahoo Finance")

# yön sözlüğü (EN + TR)
ok("EN başlık: Shares Drop negatif", classify_item("NVIDIA (NVDA) Shares Drop 3.16% Amid AI Concerns")["direction"] < 0)
ok("EN başlık: inflows pozitif", classify_item("SUI Demand Explodes as ETFs Rack Up Five Straight Weeks of Inflows")["direction"] > 0)
ok("TR başlık: yüklü satış negatif, yüklü alım pozitif", classify_item("ASELS hisselerinde yüklü satış")["direction"] < 0 and classify_item("THYAO yüklü alım geldi")["direction"] > 0)
ok("yönsüz başlık 0 (uydurma yön yok)", classify_item("Citigroup THYAO hedef fiyatını 300 TL'ye çekti: Nötr tavsiye")["strength"] == 0.0)

# çekme (sahte HTTP, gerçek RSS biçimi)
calls = []
def fake_http(url):
    calls.append(url)
    if "yahoo" in url:
        return rss(("UPS Will Miss Estimates", "https://y/1", "", 5),                    # alakasız -> elenir
                   ("NVDA stock jumps on upgrade", "https://y/2", "", 10))
    return rss(("NVIDIA (NVDA) Shares Drop 3% - GuruFocus", "https://g/1", "", 20),
               ("NVDA record inflows - MarketBeat", "https://g/2", "", 30),
               ("NVDA record inflows - MarketBeat", "https://g/2", "", 30),           # tekrar -> tek sayılır
               ("Bitcoin rises", "https://g/3", "", 40),                              # alakasız
               ("NVDA old story - Foo", "https://g/4", "", 60 * 30))                  # 24 saatten eski -> elenir
S = SymbolNews(); S.http_get = fake_http
cnt = S.fetch_symbol("NVDA", "NASDAQ")
g = S.get("NVDA")
titles = [i["title"] for i in g["items"]]
ok("alakasız / eski / tekrar elenir", cnt == 3 and not any("UPS" in t or "Bitcoin" in t or "old story" in t for t in titles) and len(set(titles)) == 3, str(titles))
ok("yayıncı sayısı ≥2 ve bilgilendirici ≥2 -> kanıt tamam", g["evidence_ok"] and g["n_informative"] >= 2, str(g["sources"]))
ok("bağlantılar gerçek kayıttan taşınır", all(i["link"].startswith("https://") for i in g["items"]))
ok("taranmamış sembol nötr", S.get("ZZZ")["scanned"] is False and S.get("ZZZ")["pts"] == 0.0)

# dayanıklılık
def boom(url): raise RuntimeError("429 Too Many Requests")
S2 = SymbolNews(); S2.http_get = boom
ok("kaynak çökerse hata yutulur, haber uydurulmaz", S2.fetch_symbol("NVDA", "NASDAQ") == 0 and S2.get("NVDA")["items"] == [])
now = time.time()
S2.universe_fn = lambda: [("AAA", "CRYPTO", False)]
S2.run_once(now)
ok("429'da kaynak 10 dk dinlendirilir", S2._pause_until > now and S2.run_once(now + 5) == 0)

# adil tarama: öncelik + dönüşümlü, herkes sıra alır
S3 = SymbolNews(); S3.http_get = lambda u: rss()
uni = [(f"S{i:03d}USDT", "CRYPTO", i < 3) for i in range(40)]
S3.universe_fn = lambda: uni
seen = set(); t = time.time()
for cyc in range(8):
    for s, m in S3.due(t):
        S3.fetch_symbol(s, m, t); seen.add(s)
    t += 60
ok("öncelikliler ilk turda taranır", {"S000USDT", "S001USDT", "S002USDT"} <= seen)
ok("tur başına en fazla 8 sembol", len(S3.due(t + 10_000)) <= 8)
ok("8 turda tüm evren (40) en az bir kez taranır — kimse dışarıda kalmaz", len(seen) == 40, str(len(seen)))
t_after = t + 700            # 11 dk sonra: yalnız öncelikliler bayatlar
ok("öncelikli sembol 10 dk sonra yeniden taranır, öncelik dışı 30 dk dolana kadar beklemez",
   {s for s, _ in S3.due(t_after)} == {"S000USDT", "S001USDT", "S002USDT"}, str(S3.due(t_after)))

# skor: bayat haber azalır, çelişen haber nötrler
t0 = time.time()
mk = lambda d, age_min, o: {"title": "x", "link": "", "source": "g", "outlet": o, "weight": 0.7, "ts": t0 - age_min * 60, "direction": d, "strength": 0.8}
fresh = score_items([mk(1, 10, "a"), mk(1, 20, "b")], t0)["score"]
old = score_items([mk(1, 600, "a"), mk(1, 620, "b")], t0)["score"]
mixed = score_items([mk(1, 10, "a"), mk(-1, 10, "b")], t0)["score"]
ok("taze haber > eski haber (zaman sönümü)", fresh > old > 0)
ok("çelişen haberler birbirini nötrler", abs(mixed) < 0.01)
print(f"\nTAMAM: {n} kontrol geçti")
