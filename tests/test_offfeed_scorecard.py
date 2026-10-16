"""Akış-dışı çift karnesi: ayrı kayıt, n>=30 hükmü, kalıcılık, ana sisteme dokunmama + Telegram gerçek-veri yardımcıları (python tests/test_offfeed_scorecard.py)"""
import asyncio
import os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

from pathlib import Path
from services.engine.offfeed_scorecard import OffFeedScorecard, STATE_FILE, MIN_N

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


tmp = Path(tempfile.mkdtemp()) / "card.json"
c = OffFeedScorecard(path=tmp)

# 1) iki grup AYRI tutulur
c.record("KORUBUSDT", True, -1.0, -1.0, 60, "TIME_STOP", "CRYPTO", 0.4)
c.record("BTCUSDT", False, 2.0, 2.0, 30, "TP", "CRYPTO", 2.5)
c.record("NVDABUSDT", True, 0.0, 0.0, 60, "TIME_STOP", "CRYPTO", 0.0)
s = c.summary()
ok("akış-dışı n=2, akışta n=1", s["offfeed"]["n"] == 2 and s["infeed"]["n"] == 1, s)
ok("akışta kazanç akış-dışına karışmaz", s["offfeed"]["total_pnl_usd"] == -1.0 and s["infeed"]["total_pnl_usd"] == 2.0)
ok("yatay (kıpırdamayan) işlem ayrı sayılır", s["offfeed"]["flat_pct"] == 50.0, s["offfeed"])
ok("kararlı başarı oranı yataylar hariç", s["offfeed"]["win_rate_decided_pct"] == 0.0, s["offfeed"])
ok("sembol dökümü yalnız akış-dışı", [x["symbol"] for x in s["by_symbol"]] and all(x["symbol"] != "BTCUSDT" for x in s["by_symbol"]))

# 2) n<30 iken hüküm yok
ok("n<30: 'VERİ YETERSİZ' (hüküm yok)", "YETERSİZ" in s["verdict"], s["verdict"])

# 3) n>=30 iken hüküm verilir
for i in range(MIN_N):
    c.record(f"X{i}USDT", True, -0.5, -0.5, 60, "TIME_STOP", "CRYPTO")
    c.record(f"Y{i}USDT", False, 0.3, 0.3, 60, "TP", "CRYPTO")
s = c.summary()
ok("n>=30: akış-dışı beter denir", "BETER" in s["verdict"], s["verdict"])

# 4) kalıcılık
c2 = OffFeedScorecard(path=tmp)
ok("yeniden yükleyince aynı sayılar", c2.summary()["offfeed"]["n"] == s["offfeed"]["n"] and c2.summary()["infeed"]["n"] == s["infeed"]["n"])

# 5) dosya yolu deploy dışı kalıpla eşleşir (data/shadow_*.json) ve ana sistem modüllerini içe aktarmaz
ok("durum dosyası data/shadow_*.json kalıbında (deploy dışı)", STATE_FILE.name.startswith("shadow_") and STATE_FILE.suffix == ".json" and STATE_FILE.parent.name == "data", STATE_FILE)
src = open(os.path.join(ROOT, "services", "engine", "offfeed_scorecard.py"), encoding="utf-8").read()
ok("Darwin/ML/karantina/kayıp sigortası içe aktarılmaz", not any(k in src for k in ("import darwin", "from services.engine.darwin", "consecutive_loss_breaker", "ml_signal_predictor", "experience_memory")))

# 5b) Oynaklık bandı ölçümü: açılışta not, kapanışta eşleşir; piyasa x band ayrı; hüküm n>=30 sonrası; engelleme yok
from services.engine.offfeed_scorecard import vol_band
ok("vol_band sınırları", vol_band(0.3) == "düşük" and vol_band(0.5) == "orta" and vol_band(0.89) == "orta" and vol_band(0.9) == "yüksek" and vol_band(None) == "bilinmiyor")
cv = OffFeedScorecard(path=Path(tempfile.mkdtemp()) / "vol.json")
cv.note_open("P1", 0.3)
cv.record("AAA", False, 0.0, 0.0, 60, "TIME", "CRYPTO", pos_id="P1")
sv = cv.summary()
ok("açılış notu kapanışta eşleşir (CRYPTO|düşük)", "CRYPTO|düşük" in sv["by_vol"] and sv["by_vol"]["CRYPTO|düşük"]["n"] == 1, sv["by_vol"])
ok("eşleşen not tüketilir (dosyada kalmaz)", "P1" not in cv.state["open_notes"])
cv.record("BBB", False, 1.0, 1.0, 60, "TP", "CRYPTO", pos_id="YOK")
ok("notu olmayan işlem 'bilinmiyor' bandına", "CRYPTO|bilinmiyor" in cv.summary()["by_vol"])
ok("n<30: oynaklık hükmü 'veri yetersiz'", "yetersiz" in cv.summary()["vol_verdict"], cv.summary()["vol_verdict"])
for i in range(MIN_N):
    cv.note_open(f"L{i}", 0.2); cv.record(f"L{i}", False, 0.0, 0.0, 60, "TIME", "CRYPTO", pos_id=f"L{i}")
    cv.note_open(f"H{i}", 1.2); cv.record(f"H{i}", False, 0.4, 0.4, 60, "TP", "CRYPTO", pos_id=f"H{i}")
vv = cv.summary()["vol_verdict"]
ok("n>=30: hüküm düşük vs diğer rakamlarını verir", "düşük oynaklık" in vv and "diğerleri" in vv, vv)
src_l = open(os.path.join(ROOT, "services", "market_feed", "live_stream.py"), encoding="utf-8").read()
ok("oynaklık ölçümü girişi ENGELLEMEZ (note_open sonrası return None yok)", "offfeed_scorecard.note_open(pos_id" in src_l and "oynaklık notu atlandı" in src_l)

# 6) Telegram gerçek-veri yardımcıları
import services.engine.telegram_ai_agent as ag

ok("_history_digest veri yoksa None", ag._history_digest(None) is None and ag._history_digest({"recent_trades": []}) is None)
d = ag._history_digest({"recent_trades": [{"symbol": "QQQ", "reason": "CLOSED_SL", "net_pnl": -14.44, "currency_symbol": "$"}]})
ok("_history_digest sembol/neden/PnL içerir", "QQQ" in d and "CLOSED_SL" in d and "-14.44" in d, d)
ok("_fmt None -> tire", ag._fmt(None) == "—" and ag._fmt(5, "%") == "5%")

ag.API_URL = "http://127.0.0.1:9"  # dinleyen yok
ok("API'ye ulaşılamazsa _api_json None (uydurma yok)", asyncio.run(ag._api_json("/x", timeout=1)) is None)

orig = ag.is_armed
for val, word in ((True, "ATEŞ SERBEST"), (False, "SİLAHLAR BIRAKILDI"), ("SHADOW", "GÖLGE")):
    ag.is_armed = (lambda v=val: v)
    ok(f"_armed_label({val!r}) -> {word}", word in ag._armed_label())
ag.is_armed = orig

src2 = open(os.path.join(ROOT, "services", "engine", "telegram_ai_agent.py"), encoding="utf-8").read()
ok("sahte rastgele PnL eğrisi kalmadı", "np.random" not in src2)
ok("olmayan API adresleri kalmadı", "/api/v1/positions" not in src2 and "auto_trade_state" not in src2)
ok("sabit sahte 'Başarılı: 7' metni kalmadı", "Başarılı: 7" not in src2 and "%100 Nakit" not in src2)

print(f"\n{n} kontrol geçti")
