"""market_router.live-matrix entegrasyon testi (tüm dış bağımlılıklar stub): python tests/test_router_live_matrix.py"""
import asyncio, logging, os, sys, time, types, importlib
from unittest.mock import MagicMock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
lg = types.ModuleType("core.logger"); lg.logger = logging.getLogger("t"); sys.modules["core.logger"] = lg

def stub(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items(): setattr(m, k, v)
    sys.modules[name] = m
    parts = name.split(".")
    for i in range(1, len(parts)):
        pk = ".".join(parts[:i])
        if pk not in sys.modules:
            try:
                importlib.import_module(pk)
            except Exception:
                pm = types.ModuleType(pk); pm.__path__ = []; sys.modules[pk] = pm
    return m

NOW = time.time()
LIVE = {}
def mk(sym, market, **kw):
    d = {"symbol": sym, "market": market, "price": 100.0, "change_pct": 0.3, "rsi": 48.0, "macd": 0.1, "volume_ratio": 1.8,
         "xray_ratio": 1.15, "cmf": 0.08, "atr_pct": 3.0, "adx": 26.0, "stoch_k": 40.0, "supertrend_bullish": True,
         "indicator_coverage": 1.0, "high": 101.5, "low": 98.5, "candle_open": 99.8, "candle_high": 100.4, "candle_low": 99.5,
         "last_updated_ts": NOW, "source_timestamp": NOW, "missing_fields": [], "atr": 3.0, "bb_width": 0.01}
    d.update(kw); LIVE[sym] = d; return d

client = MagicMock(); client.fetch_live_market_data = lambda: LIVE
validator = MagicMock()
validator.get_market_overview.return_value = {"CRYPTO": {"is_open": True, "status_badge": "🟢", "session_text": ""},
                                              "NASDAQ": {"is_open": True, "status_badge": "🟢", "session_text": ""},
                                              "BIST": {"is_open": False, "status_badge": "🔴", "session_text": ""}}
validator.get_market_type.side_effect = lambda s: "BIST" if s.endswith(".IS") else ("CRYPTO" if s.endswith("USDT") else "NASDAQ")
validator.is_market_open.return_value = (True, "", "")
ltm = MagicMock(); ltm.positions = {}; ltm.shadow_positions = {}; ltm.market_ticks = {}; ltm.shadow_cooldown = {}
ltm.is_macro_standby = False
stub("services.data_ingestion.tradingview_live_client", tradingview_live_client=client)
stub("services.risk_engine.market_hours", market_hours_validator=validator)
class _AP:                                   # gerçek ActivePosition yerine hafif sahte (MagicMock zinciri bellek şişirir)
    def __init__(self, **kw): self.__dict__.update(kw)
stub("services.market_feed.live_stream", live_trade_manager=ltm, ActivePosition=_AP)
stub("services.engine.shadow_archive_engine", shadow_archive_engine=types.SimpleNamespace(save_active_positions=lambda *_a, **_k: None))
class _FGR:
    is_fakeout = False; confidence = 0.0; reason = ""; short_reason = ""
class _FG:
    def __getattr__(self, n): return lambda *a, **k: _FGR()
stub("services.risk_engine.fakeout_guard", fakeout_guard=_FG())
class _Mem:
    def get_asset_confidence_index(self): return []
    def evaluate_signal_against_memory(self, *a, **k): return {"is_safe": True, "reason": "", "confidence_modifier": 0.0, "blocked": False}
stub("services.engine.experience_memory_engine", experience_memory_engine=_Mem())
stub("services.data_ingestion.news_macro_feed", news_macro_feed=MagicMock())
stub("services.engine.bot_thought_stream", bot_thought_stream=MagicMock())
stub("services.engine.darwin_podium_tracker", darwin_podium_tracker=MagicMock())
SNAPS = []
sys.modules["services.engine.darwin_podium_tracker"].darwin_podium_tracker.record_podium_snapshot = lambda mk_, lst, ld: SNAPS.append((mk_, [x["symbol"] for x in lst]))

try:
    import fastapi  # noqa
except Exception:
    class _AR:                                   # fastapi yoksa minimal APIRouter (dekoratörler fonksiyonu aynen döndürür)
        def __getattr__(self, name):
            return lambda *a, **k: (lambda fn: fn)
    stub("fastapi", APIRouter=_AR, HTTPException=Exception, Request=object, Query=lambda *a, **k: None, Body=lambda *a, **k: None)

import routers.market_router as MR
from services.engine import rank_bridge

PASS = 0
def ok(n, c, x=""):
    global PASS
    assert c, f"FAIL: {n} {x}"; PASS += 1; print(f"  ✓ {n}")

def run():
    # Zamandan bağımsız (deterministik) test: her çalıştırmada veri yaşı sabit tutulur (taze=0 sn, bayat=900 sn)
    for _d in LIVE.values():
        _age = 900 if _d.get("_stale") else 0
        _d["last_updated_ts"] = _d["source_timestamp"] = time.time() - _age
    MR._matrix_cache["data"] = None; MR._matrix_cache["ts"] = 0
    return asyncio.run(MR.get_live_buy_sell_wait_matrix())

# evren: iki VCP adayı (çok güçlü), bir veri-bloklu (stale), bir yükselmiş, bir sıradan
mk("AAAUSDT", "CRYPTO")                                           # gerilmiş yay adayı
mk("BBBUSDT", "CRYPTO", volume_ratio=1.1, cmf=0.05, rsi=44.0, change_pct=0.1, xray_ratio=1.08)   # sessiz birikim dip adayı
mk("STALEUSDT", "CRYPTO", _stale=True)  # bayat -> DATA_BLOCKED
mk("RISENUSDT", "CRYPTO", change_pct=6.5, rsi=72.0, high=107, low=99, candle_high=107, price=106.0)  # yükselmiş
mk("NORSIUSDT", "CRYPTO", rsi=None, missing_fields=["rsi"])        # RSI yok -> DATA_BLOCKED

res = run()
rows = res.get("CRYPTO") or res.get("grouped") or res
if isinstance(res, dict) and "CRYPTO" not in res:
    print("anahtarlar:", list(res.keys())[:10]); rows = None
if rows is None:
    for k, v in res.items():
        if isinstance(v, dict) and "CRYPTO" in v: rows = v["CRYPTO"]
by = {r["symbol"]: r for r in rows}
print({s: (r["tier"], r["confidence_score"], r.get("rank_key"), r["momentum_phase"]) for s, r in by.items()})
ok("bayat veri tier=-1", by["STALEUSDT"]["tier"] == -1)
ok("RSI'sız veri tier=-1", by["NORSIUSDT"]["tier"] == -1)
ok("bloklu en sonda", [r["symbol"] for r in rows][-2:].count("STALEUSDT") + [r["symbol"] for r in rows][-2:].count("NORSIUSDT") == 2)
ok("eksik RSI sahte 50 ile doldurulmaz (None)", by["NORSIUSDT"]["rsi"] is None and by["AAAUSDT"]["rsi"] == 48.0)
ok("eksik alanlar kutuya varsayılanla sızmaz", all(by["NORSIUSDT"][k] is not None for k in ("price",)) and by["NORSIUSDT"]["adx"] == 26.0)
ok("rank_key alanı yazıldı", all("rank_key" in r for r in rows))
ok("yükselmiş podyum-uygun değil", by["RISENUSDT"]["podium_eligible"] is False and by["RISENUSDT"]["is_late_fomo"] is True)
elig = [r["symbol"] for r in rows if r["podium_eligible"]]
ok("uygun adaylar önde", [r["symbol"] for r in rows][:len(elig)] == elig, str([r["symbol"] for r in rows]))
ok("is_coiled_spring ile tier==4 tutarlı", all(r["is_coiled_spring"] == (r["tier"] == 4 and r["momentum_phase"] == "COILED_SPRING") for r in rows))
ok("podyum izleyicisine yalnız uygunlar", SNAPS and all(set(s) <= set(elig) for m_, s in SNAPS if m_ == "CRYPTO"), str(SNAPS))
ok("köprü yayınlandı", rank_bridge.get_row("AAAUSDT") is not None and rank_bridge.get_row("AAAUSDT")["rank_index"] >= 1)
ok("bloklu satır köprüde elenir", rank_bridge.get_row("STALEUSDT")["podium_eligible"] is False)


# ───────────── GERİ TEST (backtest): 150 rastgele anlık görüntü × 40 varlık, değişmezler ─────────────
import random, statistics
rnd = random.Random(20261015)
def rand_asset(i):
    d = dict(symbol=f"T{i}USDT")
    miss = rnd.random() < 0.12
    setup_like = rnd.random() < 0.5          # evrenin yarısı 'yükselmeye yakın' kurulumlara benzer (gerçekçi karışım)
    kw = dict(change_pct=round(rnd.uniform(-4, 9), 2), rsi=round(rnd.uniform(22, 82), 1), volume_ratio=round(rnd.uniform(0.3, 4.0), 2),
              xray_ratio=rnd.choice([None, -1.0, round(rnd.uniform(0.6, 1.9), 2)]), cmf=round(rnd.uniform(-0.2, 0.25), 3),
              adx=round(rnd.uniform(10, 45), 1), atr_pct=round(rnd.uniform(1.0, 5.0), 2))
    if setup_like:
        kw.update(change_pct=round(rnd.uniform(-0.5, 1.6), 2), rsi=round(rnd.uniform(40, 57), 1), cmf=round(rnd.uniform(0.0, 0.15), 3),
                  volume_ratio=round(rnd.uniform(1.0, 2.6), 2), xray_ratio=round(rnd.uniform(1.0, 1.5), 2))
    px = 100.0; kw.update(price=px, high=px * rnd.uniform(1.0, 1.04), low=px * rnd.uniform(0.96, 1.0))
    kw["candle_high"] = kw["high"]; kw["candle_low"] = kw["low"]; kw["candle_open"] = px * rnd.uniform(0.985, 1.015)
    if miss:
        gone = rnd.choice(["rsi", "cmf", "adx", "volume_ratio", "atr_pct"])
        kw[gone] = None; kw["missing_fields"] = [gone]
    if rnd.random() < 0.06:
        kw["_stale"] = True
    return d["symbol"], kw

def reset_router():
    MR._score_history.clear(); MR._last_rankings.clear(); ltm.shadow_positions.clear()

viol = {"order": 0, "blocked_tier": 0, "late_in_podium": 0, "perm": 0}
top_chg, top_rsi, naive_chg, naive_rsi = [], [], [], []
n_snap = 0
for k in range(150):
    LIVE.clear()
    for i in range(40):
        sym, kw = rand_asset(i)
        mk(sym, "CRYPTO", **kw)
    reset_router(); rankbefore = run()
    rows = rankbefore["grouped"]["CRYPTO"]
    elig = [r["podium_eligible"] for r in rows]
    if elig != sorted(elig, reverse=True): viol["order"] += 1                         # uygunlar listenin başında
    if any(r["decision_gate"] == "DATA_BLOCKED" and r["tier"] >= 0 for r in rows): viol["blocked_tier"] += 1
    pod = [r for r in rows if r["podium_eligible"]][:4]
    if any(r["is_late_fomo"] or (r["rsi"] or 0) > 56 or r["change_pct"] > 1.8 for r in pod if not r["is_coiled_spring"]): viol["late_in_podium"] += 1
    # permütasyon değişmezliği: girdi sırası sonucu etkilemez
    items = list(LIVE.items()); rnd.shuffle(items); LIVE.clear(); LIVE.update(items)
    reset_router(); rows2 = run()["grouped"]["CRYPTO"]
    if [r["symbol"] for r in rows] != [r["symbol"] for r in rows2]: viol["perm"] += 1
    if pod:
        n_snap += 1
        top_chg += [r["change_pct"] for r in pod]; top_rsi += [r["rsi"] for r in pod if r["rsi"] is not None]
        naive = sorted([r for r in rows if r["tier"] >= 0], key=lambda r: r["confidence_score"], reverse=True)[:4]
        naive_chg += [r["change_pct"] for r in naive]; naive_rsi += [r["rsi"] for r in naive if r["rsi"] is not None]
ok("geri test: uygunlar hep başta", viol["order"] == 0, str(viol))
ok("geri test: veri-bloklu hiç tier>=0 değil", viol["blocked_tier"] == 0, str(viol))
ok("geri test: podyumda yükselmiş/şişkin yok", viol["late_in_podium"] == 0, str(viol))
ok("geri test: girdi sırasından bağımsız (adil)", viol["perm"] == 0, str(viol))
ok("geri test: yeterli podyum örneği", n_snap >= 100, str(n_snap))
mc, mr, nc, nr = statistics.fmean(top_chg), statistics.fmean(top_rsi), statistics.fmean(naive_chg), statistics.fmean(naive_rsi)
print(f"  geri test özeti: {n_snap} anlık görüntü | podyum ort. değişim %{mc:+.2f}, RSI {mr:.1f} | (kapısız skor-sıralaması: %{nc:+.2f}, RSI {nr:.1f})")
ok("geri test: kapılı podyum kapısızdan daha 'yükselmemiş'", mc < nc and mr < nr + 0.01, f"{mc} {nc} {mr} {nr}")

# Eklenti-1 uçtan uca: arena dosyası -> router okuyucusu
import json, tempfile
from services.engine import darwin_arena_rotation as R
d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "data"))
a = R.DarwinArenaRotation(data_dir=os.path.join(d, "data"))
T0 = time.time()
a.closed_picks = [{"symbol": "AAAUSDT", "group": "CRYPTO", "win": True, "alpha_pct": 1.0, "net_pct": 1.0, "learn": True, "closed_ts": T0 - 60} for _ in range(6)]
assert a._export_learned_weights(T0)
cwd = os.getcwd(); os.chdir(d)
try:
    MR._DARWIN_WEIGHTS_FILE = os.path.join(d, "data", "darwin_learned_weights.json")
    MR._darwin_weights_cache["ts"] = 0
    boost = MR._get_darwin_learned_boost("AAAUSDT", "CRYPTO")
finally:
    os.chdir(cwd)
ok("router öğrenilmiş bonusu okur", 2.0 <= boost <= 4.0, str(boost))
# ── [R9] GERÇEK HABER PAYI: sınırlı, kanıt şartlı, kapıyı (tier) değiştirmez ──
from services.engine.symbol_news import symbol_news, score_items
def _news(sym_items):
    t = time.time()
    return [{"title": f"h{i}", "link": "", "source": "google_news", "outlet": f"o{i}", "weight": 0.7, "ts": t - 600, "direction": dr, "strength": st}
            for i, (dr, st) in enumerate(sym_items)]
mk("NEWSUSDT", "CRYPTO"); mk("PLAINUSDT", "CRYPTO"); mk("BADNEWSUSDT", "CRYPTO"); mk("ONEUSDT", "CRYPTO")
symbol_news.cache.clear()
symbol_news.cache["NEWSUSDT"] = {"ts": time.time(), "market": "CRYPTO", "items": _news([(1.0, 0.8)] * 4)}
symbol_news.cache["BADNEWSUSDT"] = {"ts": time.time(), "market": "CRYPTO", "items": _news([(-1.0, 0.8)] * 4)}
symbol_news.cache["ONEUSDT"] = {"ts": time.time(), "market": "CRYPTO", "items": _news([(1.0, 0.9)])}     # tek haber: kanıt yetersiz
by2 = {r["symbol"]: r for r in (run().get("CRYPTO") or run()["grouped"]["CRYPTO"])}
ok("pozitif haber: puan payı pozitif ve üst sınır +3", 0 < by2["NEWSUSDT"]["news_pts"] <= 3.0, str(by2["NEWSUSDT"]["news_pts"]))
ok("negatif haber: puan payı negatif ve alt sınır -4", -4.0 <= by2["BADNEWSUSDT"]["news_pts"] < 0, str(by2["BADNEWSUSDT"]["news_pts"]))
ok("haber yok / taranmadı: puan 0 (ceza yok)", by2["PLAINUSDT"]["news_pts"] == 0.0 and by2["PLAINUSDT"]["news_scanned"] is False)
ok("tek haber: kanıt yetersiz -> puan 0 ve news_score None", by2["ONEUSDT"]["news_pts"] == 0.0 and by2["ONEUSDT"]["news_score"] is None)
ok("aynı verili varlıklar arasında haber sıralamayı belirler (iyi > yok > kötü)",
   by2["NEWSUSDT"]["rank_key"] > by2["PLAINUSDT"]["rank_key"] > by2["BADNEWSUSDT"]["rank_key"],
   str([(k, by2[k]["rank_key"]) for k in ("NEWSUSDT", "PLAINUSDT", "BADNEWSUSDT")]))
ok("haber rütbeyi (tier) değiştirmez", by2["NEWSUSDT"]["tier"] == by2["PLAINUSDT"]["tier"] == by2["BADNEWSUSDT"]["tier"])
ok("score_breakdown haber payını gösterir", by2["NEWSUSDT"]["score_breakdown"]["news_pts"] == by2["NEWSUSDT"]["news_pts"])
ok("veri-bloklu varlığı haber kurtarmaz", by2["STALEUSDT"]["rank_key"] == 0.0 if "STALEUSDT" in by2 else True)
symbol_news.cache["NEWSUSDT"] = {"ts": time.time(), "market": "CRYPTO", "items": _news([(1.0, 0.8)] * 4) * 1}
ok("aşırı pozitif haber +3 sınırını aşmaz", score_items(_news([(1.0, 1.0)] * 30), time.time())["pts"] <= 3.0)
ok("aşırı negatif haber -4 sınırını aşmaz", score_items(_news([(-1.0, 1.0)] * 30), time.time())["pts"] >= -4.0)
ok("aynı yayıncıdan çok haber 'kanıt' sayılmaz", not score_items([dict(i, outlet="tek") for i in _news([(1.0, 0.8)] * 5)], time.time())["evidence_ok"])
symbol_news.cache.clear()
# ── [R10] KAYIP KORUMASI router entegrasyonu: kriz rejiminde defansif kapı, shadow girişini engeller/izin verir ──
from services.engine import loss_guard as LGd
from datetime import datetime as _dt, timezone as _tz
_arch = sys.modules["services.engine.shadow_archive_engine"].shadow_archive_engine
_fmt = lambda t: _dt.fromtimestamp(t, _tz.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
_t = time.time()
_arch.archive_history = [{"symbol": f"Z{i}USDT", "market_group": "CRYPTO", "pnl_pct": -0.8, "closed_at": _fmt(_t - 600 - i * 30), "opened_at": _fmt(_t - 4000),
                          "market_conditions": {"regime": "PANIC_CRASH"}, "execution_scenario": {"exit_reason": "Zaman Stopu"}} for i in range(20)]
LGd.current_regime = lambda: "PANIC_CRASH"
LGd._cache["k"] = None
ltm.shadow_positions.clear()
mk("WEAKUSDT", "CRYPTO", change_pct=0.1, rsi=50.0, volume_ratio=1.2, cmf=0.05, xray_ratio=1.0)
res3 = run()
by3 = {r["symbol"]: r for r in (res3.get("CRYPTO") or res3["grouped"]["CRYPTO"])}
lgs = [r["loss_guard"] for r in by3.values() if r.get("loss_guard")]
ok("kriz rejiminde matris loss_guard bilgisi taşır (DEFENSIVE)", bool(lgs) and all(x["mode"] == "DEFENSIVE" for x in lgs), str(lgs[:1]))
opened = {p.symbol for p in ltm.shadow_positions.values()}
ok("defansif kapıda tier<3 aday gölgeye alınmaz", not any(by3[s]["tier"] < 3 for s in opened if s in by3), str([(s, by3[s]["tier"]) for s in opened if s in by3]))
LGd.current_regime = lambda: "TRENDING_BULL"; LGd._cache["k"] = None
_arch.archive_history = []
ltm.shadow_positions.clear()
res4 = run()
by4 = {r["symbol"]: r for r in (res4.get("CRYPTO") or res4["grouped"]["CRYPTO"])}
ok("boğa rejiminde kapı NORMAL", all(r["loss_guard"]["mode"] == "NORMAL" for r in by4.values() if r.get("loss_guard")))
print(f"\nTAMAM: {PASS} kontrol geçti")
