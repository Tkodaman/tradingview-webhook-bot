"""Haber/duygu/istihbarat köprülerinde SAHTE veri olmadığını doğrular (python tests/test_real_sources.py)."""
import os, sys, asyncio, time, glob
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
n = 0
def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1; print("  ✓", name)

from services.intelligence.llm_market_intelligence import llm_market_intelligence as L
from services.engine.news_pulse import news_pulse

with news_pulse._lock:
    news_pulse.items.clear()
ok("KAP bağlı değil: boş", L.get_kap_disclosures() == [])
ok("Bloomberg lisanslı veri yok: boş", L.get_bloomberg_macro_feed() == [])
ok("bilanço uydurulmaz", L.get_financial_earnings_breakdown("NVDA")["status"] == "NO_DATA")
s = L.generate_comprehensive_intelligence_summary()
ok("veri yokken özet dürüst", s["status"] == "NO_LIVE_DATA" and s["composite_score"] is None and not s["social_stream"])
ok("bağlı olmayanlar açıkça listelenir", any("KAP" in x for x in s["not_connected"]) and any("Bloomberg" in x for x in s["not_connected"]))

now = time.time()
with news_pulse._lock:
    news_pulse.items.append({"ts": now - 60, "source": "reddit_crypto", "weight": .4, "text": "BTC rally $BTC", "direction": 0.5,
                             "strength": 0.5, "kind": "OTHER", "macro": False, "crypto": True, "figures": {}, "symbols": ["BTCUSDT"], "why": []})
    news_pulse.items.append({"ts": now - 60, "source": "fed_press", "weight": 1.5, "text": "FOMC statement", "direction": 0.0,
                             "strength": 0.0, "kind": "FOMC", "macro": True, "crypto": False, "figures": {}, "symbols": [], "why": []})
ok("sosyal akış gerçek kayıttan", [x["source"] for x in L.get_fintwit_social_sentiment("ALL")] == ["reddit_crypto"])
ok("sembol filtresi", len(L.get_fintwit_social_sentiment("BTCUSDT")) == 1 and L.get_fintwit_social_sentiment("ETHUSDT") == [])
ok("makro akış Fed kaydından", [x["source"] for x in L.get_macro_feed()] == ["fed_press"])

# RSS çökerse sahte haber üretilmez
import feedparser
from services.data_ingestion.news_macro_feed import NewsMacroFeedService
orig = feedparser.parse
feedparser.parse = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("ağ yok"))
try:
    svc = NewsMacroFeedService()
    ok("RSS çökünce haber listesi boş (uydurma yok)", svc.fetch_live_news() == [])
    r = svc.evaluate_macro_risk("BTCUSDT")
    ok("risk özeti news_available=False", r["news_available"] is False and r["recent_news_count"] == 0)
finally:
    feedparser.parse = orig

# FinBERT yoksa duygu uydurulmaz
async def fin():
    from services.ai.finbert_sentiment import FastSentimentRadar
    r = FastSentimentRadar.__new__(FastSentimentRadar); r._is_loaded = False; r._model = None
    return await r.analyze_sentiment_fast("great news")
res = asyncio.run(fin())
ok("FinBERT yokken 'positive' uydurulmaz", res["label"] == "unavailable" and res["score"] is None, str(res))

from services.risk_engine.decision_arbiter import decision_arbiter
async def arb():
    d = {"latest_news_headline": "great news", "price": 1.0, "volume_ratio": 1.0, "timestamp": time.time()}
    import services.ai.finbert_sentiment as fb
    fb.ai_sentiment_radar = type("R", (), {"analyze_sentiment_fast": staticmethod(lambda t: asyncio.sleep(0, {"label": "positive", "score": 1.0, "note": "MODEL_NOT_LOADED"}))})()
    await decision_arbiter.evaluate_candidate("X", d, 0.0)
    return d.get("audacious_multiplier")
ok("doğrulanmamış duygu lot çarpanını değiştirmez", asyncio.run(arb()) == 1.0)

from services.engine.advanced_analytics import advanced_analytics_engine as A
v = A.evaluate_symbol("BTCUSDT")
ok("hybrid_score uydurulmaz", v["hybrid_score"] is None and v["price"] is None)
ok("seasonal sabit anlatı yok", A.get_seasonal_evaluation()["narrative"] is None)

# Kaynak kodunda bilinen sahte metinler kalmadı
bad = ["Bloomberg: Fed Başkanından", "Blackwell B200 teslimatlarında", "ASELSAN radar ve elektro-optik", "\"hybrid_score\": 85.5",
       "MODEL_LOADING_ASSUMED_POSITIVE", "Küresel Ticaret Anlaşmaları ve Gümrük"]
hits = []
for f in glob.glob("services/**/*.py", recursive=True) + glob.glob("routers/**/*.py", recursive=True):
    t = open(f, encoding="utf-8", errors="ignore").read()
    hits += [(f, b) for b in bad if b in t]
ok("kaynakta sabit sahte haber/tweet/skor yok", not hits, str(hits))
print(f"\nTAMAM: {n} kontrol geçti")
