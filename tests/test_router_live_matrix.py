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
import tempfile as _tf
from services.engine.board_recorder import board_recorder as _BREC
from services.engine.wall_cache import wall_cache as _WC; _WC.autostart = False   # testte ağ iş parçacığı açılmasın
_BREC.path = os.path.join(_tf.mkdtemp(), 'board_snapshots.jsonl')   # test sentetik satırları gerçek data/ dizinine yazmasın
from services.engine.feature_lab import feature_lab as _FL
_FL.data_dir = _tf.mkdtemp(); _FL.path = os.path.join(_FL.data_dir, "feature_panel.json"); _FL.snaps = []   # repo data/ klasörünü kirletme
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
ok("bloklu satır sahte piyasa yorumu taşımaz: rozet VERİ EKSİK + neden metni", by["STALEUSDT"]["badge"] == "⛔ VERİ EKSİK" and "Veri eksik" in by["STALEUSDT"]["reason"] and by["NORSIUSDT"]["badge"] == "⛔ VERİ EKSİK", str((by["STALEUSDT"]["badge"], by["STALEUSDT"]["reason"])))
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
    from services.engine.persistence import persistence as _P; _P.clear()

viol = {"order": 0, "blocked_tier": 0, "late_in_podium": 0, "perm": 0}
top_chg, top_rsi, naive_chg, naive_rsi = [], [], [], []
n_cont = 0
n_late_gate = 0
from services.engine import late_gate as LG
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
    if any(r["is_late_fomo"] or (r["rsi"] or 0) > 56 or r["change_pct"] > 1.8 for r in pod
           if not r["is_coiled_spring"] and not r.get("is_continuation") and not r.get("late_override")): viol["late_in_podium"] += 1
    # GEÇ-KALMA KAPISI: podyuma alınan geç aday yalnız kapı şartlarıyla (önünde gerçek yol, RSI sınırı, kripto, tuzak değil)
    if any(not ((r["runway_real"] or 0) >= LG.LATE_RUNWAY_RELAXED and (r["rsi"] or 0) < LG.LATE_RSI_MAX and r["market"] == "CRYPTO"
                and r["momentum_phase"] not in LG.BAD_PHASES) for r in pod if r.get("late_override")): viol["perm"] += 100
    n_late_gate += sum(1 for r in pod if r.get("late_override"))
    # DEVAM adayı (yükselmiş ama bitmemiş) podyuma girebilir; yalnız kanıt sınırları içinde (iğne yok, RSI/% sınırı, önü açık, akış baskın)
    if any(not (0 <= r["change_pct"] <= 8.0 and (r["rsi"] or 0) <= 66.0 and r["peak_drawdown_pct"] <= 1.2 and (r["runway_real"] or 0) >= 1.0
               and r["momentum_phase"] == "CONTINUATION" and not r["is_late_fomo"]) for r in pod if r.get("is_continuation")): viol["perm"] += 100
    # permütasyon değişmezliği: girdi sırası sonucu etkilemez
    items = list(LIVE.items()); rnd.shuffle(items); LIVE.clear(); LIVE.update(items)
    reset_router(); rows2 = run()["grouped"]["CRYPTO"]
    if [r["symbol"] for r in rows] != [r["symbol"] for r in rows2]: viol["perm"] += 1
    if pod:
        n_snap += 1
        pe = [r for r in pod if not r.get("is_continuation")]      # DEVAM adayları bilerek yükselmiş: "erken" ölçüsü yalnız erken kurulumlarda
        n_cont += len(pod) - len(pe)
        top_chg += [r["change_pct"] for r in pe]; top_rsi += [r["rsi"] for r in pe if r["rsi"] is not None]
        naive = sorted([r for r in rows if r["tier"] >= 0], key=lambda r: r["confidence_score"], reverse=True)[:4]
        naive_chg += [r["change_pct"] for r in naive]; naive_rsi += [r["rsi"] for r in naive if r["rsi"] is not None]
ok("geri test: uygunlar hep başta", viol["order"] == 0, str(viol))
ok("geri test: veri-bloklu hiç tier>=0 değil", viol["blocked_tier"] == 0, str(viol))
ok("geri test: podyumda yükselmiş/şişkin yok", viol["late_in_podium"] == 0, str(viol))
ok("geri test: girdi sırasından bağımsız (adil)", viol["perm"] == 0, str(viol))
ok("geri test: yeterli podyum örneği", n_snap >= 100, str(n_snap))
mc, mr, nc, nr = statistics.fmean(top_chg), statistics.fmean(top_rsi), statistics.fmean(naive_chg), statistics.fmean(naive_rsi)
print(f"  geri test özeti: {n_snap} anlık görüntü | podyum ort. değişim %{mc:+.2f}, RSI {mr:.1f} | (kapısız skor-sıralaması: %{nc:+.2f}, RSI {nr:.1f})")
ok("geri test: kapılı podyum kapısızdan daha 'yükselmemiş' (değişim) ve aşırı alımda değil (RSI<=58; MTF skor düşük RSI'ı zaten öne alır)", mc < nc and mr <= 58.0, f"{mc} {nc} {mr} {nr}")

# Eklenti-1 uçtan uca: arena dosyası -> router okuyucusu
import json, tempfile
from services.engine import darwin_arena_rotation as R
d = tempfile.mkdtemp(); os.makedirs(os.path.join(d, "data"))
a = R.DarwinArenaRotation(data_dir=os.path.join(d, "data"))
T0 = time.time()
a.evidence_gate = False         # okuma yolu testi (kanıt kapısı test_arena_rotation'da sınanır)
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
ok("kriz rejiminde matris loss_guard bilgisi taşır (PROBE)", bool(lgs) and all(x["mode"] == "PROBE" for x in lgs), str(lgs[:1]))
opened = {p.symbol for p in ltm.shadow_positions.values()}
_per_mkt = len([s for s in opened if s in by3])
ok("PROBE: laboratuvar kapanmaz ama piyasa başına en fazla 1 gölge açılır", _per_mkt <= 1, str(opened))
LGd.current_regime = lambda: "TRENDING_BULL"; LGd._cache["k"] = None
_arch.archive_history = []
ltm.shadow_positions.clear()
res4 = run()
by4 = {r["symbol"]: r for r in (res4.get("CRYPTO") or res4["grouped"]["CRYPTO"])}
ok("boğa rejiminde kapı NORMAL", all(r["loss_guard"]["mode"] == "NORMAL" for r in by4.values() if r.get("loss_guard")))
# ── [R12] MTF kanıt dilimi router entegrasyonu (kesit >= 10 varlık): RSI+Hacim/CMF dilimlerinin YERİNE geçer
LIVE.clear(); ltm.shadow_positions.clear(); _arch.archive_history = []
LGd.current_regime = lambda: "TRENDING_BULL"; LGd._cache["k"] = None
import random as _rnd
_rnd.seed(3)
def mtf_raw(i, vol=1.0, cmf15=0.0):
    return {"rsi_15": 50.0, "cmf_15": cmf15, "rsi_1h": 45.0 + i % 9, "cmf_1h": 0.0 + (i % 5) * 0.02, "macd_1h": 0.0, "dist_ema20_1h": 0.0,
            "rsi_5": 50.0, "cmf_5": 0.0, "volr_5": vol, "rsi_4h": 45.0 + i % 11, "cmf_4h": 0.0, "dist_ema200_4h": 0.0, "rsi_1d": 50.0, "cmf_1d": 0.0, "dist_ema200_1d": 2.0}
for i in range(24):
    mk(f"M{i:02d}USDT", "CRYPTO", mtf=mtf_raw(i, vol=0.5 + i * 0.1, cmf15=-0.2 + i * 0.015))
mk("TRIGUSDT", "CRYPTO", mtf=mtf_raw(3, vol=9.0, cmf15=0.30))          # hacim ve CMF kesitte en üst: tetik
mk("BLOCKEDUSDT", "CRYPTO", mtf=mtf_raw(3, vol=9.0, cmf15=0.30), _stale=True)
res5 = run()
by5 = {r["symbol"]: r for r in (res5.get("matrix") or res5["grouped"]["CRYPTO"])}
ok("kesit>=10: satırlar mtf kanıtı taşır", by5["M10USDT"]["mtf"] is not None and set(by5["M10USDT"]["mtf"]["layers"]) == {"micro", "inter", "macro"})
bd = by5["M10USDT"]["score_breakdown"]
ok("MTF dilimi aktif; eski RSI+Hacim/CMF dilimleri SIFIR (çifte sayım yok)", bd["mtf_evidence"] > 0 and bd["rsi_momentum"] == 0 and bd["volume_cmf"] == 0, str(bd))
ok("MTF dilimi en çok 45 puan", all((r.get("score_breakdown") or {}).get("mtf_evidence", 0) <= 45.0 + 1e-6 for r in by5.values()))
ok("muazzam tetik varlığı işaretlenir ve +%10 destek alır", by5["TRIGUSDT"]["mtf"]["trigger"]["muazzam"] is True and by5["M10USDT"]["mtf"]["trigger"]["muazzam"] is False)
ok("veri-bloklu varlık kesite/skora girmez (mtf yok, skor 0)", by5["BLOCKEDUSDT"]["mtf"] is None and by5["BLOCKEDUSDT"]["rank_key"] == 0.0)
ok("yüksek mikro kanıt (CMF+hacim) düşük olandan yüksek kompozit alır", by5["M22USDT"]["mtf"]["composite"] > by5["M01USDT"]["mtf"]["composite"])
_rk = sorted([r for r in by5.values() if r["symbol"].startswith("M") and r["tier"] == by5["M22USDT"]["tier"]], key=lambda r: r["rank_key"])
ok("aynı rütbede sıralama MTF kanıtını izler", by5["M22USDT"]["rank_key"] >= by5["M01USDT"]["rank_key"], str((by5['M22USDT']['rank_key'], by5['M01USDT']['rank_key'])))
# [R12-düzeltme] tetik tier kapısına bağlı + kapalı piyasa kesite girmez
tg = by5["TRIGUSDT"]
ok("tetik 'actionable' = rütbe>=2 & giriş izni & geç kalınmamış", tg["mtf"]["trigger"]["actionable"] == (tg["tier"] >= 2 and tg["decision_gate"] == "ALLOW_ENTRY" and tg["momentum_phase"] not in ("LATE_MOMENTUM", "TRAP_DISTRIBUTION", "PANIC_DUMP")), str((tg["tier"], tg["momentum_phase"])))
ok("kripto + actionable tetik: sıralama desteği +4.5 puan (tetikli varlık gerçekten actionable: test anlamlı)", tg["mtf"]["trigger"]["actionable"] is True and tg["mtf"]["boost_pts"] == 4.5 and tg["mtf"]["trigger"]["measured"] is True, str((tg["tier"], tg["momentum_phase"], tg["mtf"]["trigger"])))
LIVE.clear()
for i in range(24):
    mk(f"L{i:02d}USDT", "CRYPTO", mtf=mtf_raw(i, vol=0.5 + i * 0.1, cmf15=-0.2 + i * 0.015))
mk("LATETRIGUSDT", "CRYPTO", mtf=mtf_raw(3, vol=9.0, cmf15=0.30), change_pct=4.0, rsi=72.0, high=107, low=99, candle_high=107, price=106.0)
res7 = run()
by7 = {r["symbol"]: r for r in (res7.get("matrix") or [])}
lt = by7["LATETRIGUSDT"]
ok("geç kalınmış varlık hacim/CMF sıçraması yaşasa da DESTEK ALMAZ (tier<2 / LATE)", lt["mtf"]["trigger"]["muazzam"] is True and lt["mtf"]["trigger"]["actionable"] is False and lt["mtf"]["boost_pts"] == 0.0, str((lt["tier"], lt["momentum_phase"], lt["mtf"]["trigger"])))
LIVE.clear()
for i in range(20):
    mk(f"BIS{i:02d}", "BIST", mtf=mtf_raw(i, vol=0.5 + i * 0.1, cmf15=-0.2 + i * 0.015))
res8 = run()
by8 = {r["symbol"]: r for r in (res8.get("matrix") or []) if r["symbol"].startswith("BIS")}
ok("kapalı piyasa (BIST kapalı): kesite/yüzdeliğe GİRMEZ (bayat mikro veri tetik üretmesin)", by8 and all(r.get("mtf") is None for r in by8.values()), str([r.get("mtf") for r in list(by8.values())[:1]]))
LIVE.clear()
for i in range(4):
    mk(f"F{i}USDT", "CRYPTO", mtf=mtf_raw(i))
res6 = run()
by6 = {r["symbol"]: r for r in (res6.get("matrix") or res6["grouped"]["CRYPTO"])}
ok("kesit<10: eski mutlak-bant mantığına düşer (mtf None, eski dilimler dolu)", all(r.get("mtf") is None for r in by6.values() if r["symbol"].startswith("F")) and by6["F1USDT"]["score_breakdown"]["rsi_momentum"] > 0)
# ── [F8-F11] ERKEN SİNYAL KAPILARI (piyasa yönü, sıkışma, katalizör, çıkış planı) ─────────────────────────────────────────
def spring(sym, c4, bb, vol=1.6, cmf15=0.08):
    r = mtf_raw(2, vol=vol, cmf15=cmf15); r["chg_4h"] = c4; r["chg_1h"] = 0.1
    return mk(sym, "CRYPTO", mtf=r, bb_width=bb, change_pct=0.2, rsi=47.0, cmf=0.06, xray_ratio=1.1, volume_ratio=1.5)
LIVE.clear()
for i in range(22):                                       # RISK_OFF tahtası: medyan 4s ≈ -1.6%
    r = mtf_raw(i, vol=0.8, cmf15=0.0); r["chg_4h"] = -1.6 + (i - 11) * 0.02; r["chg_1h"] = -0.2
    mk(f"D{i:02d}USDT", "CRYPTO", mtf=r, bb_width=0.020 + i * 0.001, change_pct=-1.0, rsi=40.0, cmf=-0.05, xray_ratio=0.9, volume_ratio=0.9)
spring("STRONGUSDT", -0.5, 0.0205)                        # piyasadan +1.1 iyi, dar bant, katalizörlü
spring("WEAKUSDT", -1.55, 0.0205)                         # piyasayla aynı: rölatif güç yok
spring("WIDEUSDT", -0.5, 0.060)                           # bant akranların en genişi: sıkışma YOK (ölçüldü)
spring("NOCATUSDT", -0.5, 0.0205, vol=0.7, cmf15=-0.05)   # katalizör YOK (ölçüldü)
res9 = run()
by9 = {r["symbol"]: r for r in (res9.get("matrix") or res9["grouped"]["CRYPTO"])}
ok("tape RISK_OFF algılandı", by9["STRONGUSDT"]["tape"] == "RISK_OFF", str(by9["STRONGUSDT"].get("tape")))
ok("RISK_OFF: piyasadan iyi + sıkışık + katalizörlü aday geçer (VCP)", by9["STRONGUSDT"]["tier"] >= 2 and by9["STRONGUSDT"]["tape_block"] is False and by9["STRONGUSDT"]["rs_4h"] > 0.5, str((by9["STRONGUSDT"]["tier"], by9["STRONGUSDT"]["momentum_phase"], by9["STRONGUSDT"]["rs_4h"])))
ok("RISK_OFF: rölatif gücü olmayan aday TAPE_BLOCK (rütbe 1, podyum dışı)", by9["WEAKUSDT"]["momentum_phase"] == "TAPE_BLOCK" and by9["WEAKUSDT"]["tier"] == 1 and by9["WEAKUSDT"]["podium_eligible"] is False, str((by9["WEAKUSDT"]["tier"], by9["WEAKUSDT"]["momentum_phase"])))
ok("bant geniş (sıkışma ölçüldü ve YOK): tier 4 VCP olamaz", by9["WIDEUSDT"]["tier"] != 4 and by9["WIDEUSDT"]["squeeze_pct"] is not None and by9["WIDEUSDT"]["squeeze_pct"] > 0.9, str((by9["WIDEUSDT"]["tier"], by9["WIDEUSDT"]["squeeze_pct"])))
ok("katalizör ölçüldü ve YOK: tier 4 VCP olamaz", by9["NOCATUSDT"]["catalyst"] is False and by9["NOCATUSDT"]["tier"] != 4, str((by9["NOCATUSDT"]["tier"], by9["NOCATUSDT"]["catalyst"])))
pl = by9["STRONGUSDT"]["plan"]
ok("çıkış planı oynaklıktan türer (sabit %7/%3.5 değil) ve köprüye gider", pl and pl["tp_pct"] < 7.0 and pl["tp_pct"] >= pl["sl_pct"] * 1.5 and rank_bridge.get_row("STRONGUSDT")["plan"] == pl, str(pl))
ok("rank_bridge erken-sinyal alanlarını taşır", rank_bridge.get_row("WEAKUSDT")["tape_block"] is True and rank_bridge.get_row("STRONGUSDT")["squeeze_src"] == "XSEC")

# ── Kaçırılan yükselenler: DUSK benzeri (duvar altında hacimli yükselen) artık DEVAM; ZAMA benzeri (RSI tavanı) nedenle elenir ──
from services.engine.missed_risers import missed_risers as _MRS
from services.engine.persistence import persistence as _PERS
_MRS.path = None; _PERS.path = None
LIVE.clear()
for i in range(12):
    mk(f"Q{i:02d}USDT", "CRYPTO", change_pct=0.0, mtf=mtf_raw(i))
def _mtfx(**kw):
    d = mtf_raw(5); d.update(kw); return d
import time as _t
_WC._data["DUSKUSDT"] = {"ts": _t.time(), "next_ts": _t.time() + 600, "highs": [99.0, 100.0, 100.82, 100.2, 99.5, 99.0]}   # fiyat 100: duvar +%0.82
mk("DUSKUSDT", "CRYPTO", change_pct=7.5, rsi=55.3, volume_ratio=4.25, cmf=0.014, xray_ratio=None, atr_pct=2.44, high=102.0, low=93.0,
   candle_open=100.05, candle_high=100.3, candle_low=99.9, price=100.0,
   mtf=_mtfx(volr_5=4.06, cmf_5=0.143, chg_1h=-0.18, chg_4h=0.4, chg_2h=7.5, dist_ema200_4h=29.9, dist_ema200_1d=28.8))
mk("ZAMAUSDT", "CRYPTO", change_pct=9.3, rsi=68.7, volume_ratio=2.5, cmf=0.345, xray_ratio=None, atr_pct=1.43, high=101.0, low=91.0,
   candle_open=100.05, candle_high=100.1, candle_low=99.9, price=100.0,
   mtf=_mtfx(volr_5=2.9, cmf_5=0.30, chg_1h=0.01, chg_4h=0.5, chg_2h=9.3, dist_ema200_4h=5.0, dist_ema200_1d=5.0))
res10 = run()
by10 = {r["symbol"]: r for r in (res10.get("matrix") or [])}
du = by10["DUSKUSDT"]
ok("DUSK: dakikalık kırmızı mum + dar duvar artık DEVAM'ı engellemez (kırılım denemesi)", du["momentum_phase"] == "CONTINUATION" and du["breakout_try"] is True, str((du["momentum_phase"], du.get("cont_fail"), du.get("runway_real"))))
za = by10["ZAMAUSDT"]
ok("ZAMA: RSI tavanı nedeniyle elenir ve neden satırda", za["momentum_phase"] != "CONTINUATION" and any(x["code"] == "RSI" for x in za["cont_fail"]), str((za["momentum_phase"], za.get("cont_fail"))))
mrp = res10.get("missed_risers") or {}
ms = {i["symbol"]: i for i in mrp.get("items", [])}
ok("şerit yükü canlı matriste (2sa >= %1.5, azalan)", [i["symbol"] for i in mrp.get("items", [])][:2] == ["ZAMAUSDT", "DUSKUSDT"], str(list(ms)))
ok("şerit: ZAMA elendi (RSI nedeni), DUSK aday", ms["ZAMAUSDT"]["status"] == "ELENDİ" and {"RSI", "CHG"} <= {x["code"] for x in ms["ZAMAUSDT"]["reasons"]} and ms["DUSKUSDT"]["status"] == "ADAY", str(ms))

# ── Düşen bıçak cezası + tuzak rozeti korunur (yalnız gerçek veri bloğu 'VERİ EKSİK' yazar) ──
LIVE.clear()
for i in range(12):
    mk(f"R{i:02d}USDT", "CRYPTO", change_pct=0.0, mtf=mtf_raw(i))
mk("KNIFEUSDT", "CRYPTO", change_pct=-2.2, rsi=42.0, volume_ratio=1.2, cmf=0.0, xray_ratio=1.0, high=103.0, low=97.0, candle_open=100.0, candle_high=100.2, candle_low=99.8, price=100.0)
mk("MILDUSDT", "CRYPTO", change_pct=-1.0, rsi=42.0, volume_ratio=1.2, cmf=0.0, xray_ratio=1.0, high=103.0, low=97.0, candle_open=100.0, candle_high=100.2, candle_low=99.8, price=100.0)
mk("TRAPUSDT", "CRYPTO", change_pct=1.2, rsi=50.0, volume_ratio=2.2, cmf=0.02, xray_ratio=0.7, high=103.0, low=97.0, candle_open=99.5, candle_high=100.2, candle_low=99.4, price=100.0)
res11 = run()
by11 = {r["symbol"]: r for r in (res11.get("matrix") or [])}
ok("düşen bıçak (-%2.2, PANIC değil) hafif düşenden en az 8 puan geride", by11["KNIFEUSDT"]["momentum_phase"] != "PANIC_DUMP" and by11["MILDUSDT"]["rank_key"] - by11["KNIFEUSDT"]["rank_key"] >= 8.0, str((by11["KNIFEUSDT"]["rank_key"], by11["MILDUSDT"]["rank_key"], by11["KNIFEUSDT"]["momentum_phase"])))
ok("tuzak satırı kendi rozetini korur (VERİ EKSİK değil)", by11["TRAPUSDT"]["momentum_phase"] == "TRAP_DISTRIBUTION" and by11["TRAPUSDT"]["badge"] == "🚨 TUZAK", str((by11["TRAPUSDT"]["momentum_phase"], by11["TRAPUSDT"]["badge"])))
ok("canlı matris makro savunma bilgisi taşır (gösterim)", isinstance(res11.get("macro_defense"), dict) and "level" in res11["macro_defense"], str(res11.get("macro_defense")))

# ── Düşünce akışı: tahtanın kopyası değil, yalnız DURUM DEĞİŞİMİ; karar izi uçtan uca ──
_bts = sys.modules["services.engine.bot_thought_stream"].bot_thought_stream
_bts.add_throttled.reset_mock()
MR._thought_last_state.clear()
res12 = run()
_n1 = _bts.add_throttled.call_count
res12b = run()
_n2 = _bts.add_throttled.call_count - _n1
_cats = [c.kwargs.get("category") for c in _bts.add_throttled.call_args_list]
ok("aynı durumda ikinci turda tahta satırları akışa TEKRAR yazılmaz", _n2 == 0, str((_n1, _n2)))
ok("ilk turda yalnız rütbe>=2 adaylar akışa girer (izleme satırı kopyalanmaz)", all(int(r.get("tier", 0)) >= 2 for r in res12["grouped"]["CRYPTO"][:8] if any(c.kwargs.get("symbol") == r["symbol"] for c in _bts.add_throttled.call_args_list)))
from services.engine.decision_trace import explain_from_cache as _xfc
_tr = _xfc(res12, "TRAPUSDT")
ok("karar izi canlı satırdan: tuzak engeli + puan dökümü", _tr is not None and any("Tuzak" in b for b in _tr["blockers"]) and _tr["parts"], str(_tr and _tr["blockers"]))
_bd = by11["KNIFEUSDT"]["score_breakdown"]
ok("puan dökümü üst kalemleri taşır (faz bonusu dahil düşen bıçak cezası)", _bd.get("state_bonus") is not None and _bd["state_bonus"] <= -8.0 and "darwin" in _bd and "persist" in _bd, str(_bd))

# ── Sosyal nabız: satırda gözlem alanı, PUANA ETKİSİZ ──
MR._ext_sig_cache.update(ts=time.time(), data={})
_r0 = run()
_k0 = {r["symbol"]: r.get("rank_key") for r in _r0["matrix"]}
MR._ext_sig_cache.update(ts=time.time(), data={"KNIFEUSDT": {"social": 0.9, "news": 0.4}})
_r1 = run()
_b1 = {r["symbol"]: r for r in _r1["matrix"]}
ok("sosyal/haber nabzı satırda görünür", _b1["KNIFEUSDT"]["social_pulse"] == 0.9 and _b1["KNIFEUSDT"]["news_pulse"] == 0.4)
ok("sosyal nabız sıralama puanını DEĞİŞTİRMEZ (gözlem)", abs(_b1["KNIFEUSDT"]["rank_key"] - _k0["KNIFEUSDT"]) < 1e-6, str((_b1["KNIFEUSDT"]["rank_key"], _k0["KNIFEUSDT"])))
from services.engine.board_recorder import row_of as _row_of
ok("tahta kaydı sosyal nabzı taşır (etki ölçümü için)", _row_of(_b1["KNIFEUSDT"], time.time())["social"] == 0.9)
MR._ext_sig_cache.update(ts=0.0, data={})

print(f"\nTAMAM: {PASS} kontrol geçti")
