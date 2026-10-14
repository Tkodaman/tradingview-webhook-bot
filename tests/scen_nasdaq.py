"""
NASDAQ/Alpaca Risk Komitesi - ADVERSARIAL senaryo seti (salt-okunur denetim).
Calistirma:
  cd /home/claude/work && PYTHONPATH=<stubs> python3 tests/scen_nasdaq.py

Her senaryo BEKLENEN davranisi assert eder:
  OK    -> beklenen davranis dogrulandi
  BULGU -> beklenen davranis SAGLANMIYOR (tekrar uretilebilir bulgu)
Proje dosyalari degistirilmez; yazma islemleri gecici dizinde yapilir.
"""
import os, sys, types, time, logging, tempfile, importlib.util, asyncio, ast, traceback
from datetime import datetime, timezone, timedelta, date
from types import SimpleNamespace as NS
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass"); os.environ.setdefault("passphrase", "test-pass")
NY = ZoneInfo("America/New_York")


def fake(name, **attrs):
    m = types.ModuleType(name); m.__dict__.update(attrs); sys.modules[name] = m; return m


# ---------------- fastapi golgesi ----------------
class _HTTPException(Exception):
    def __init__(self, status_code=500, detail=""):
        self.status_code, self.detail = status_code, detail
class _JSONResponse:
    def __init__(self, status_code=200, content=None):
        self.status_code, self.content = status_code, content
class _Router:
    def get(self, *a, **k): return lambda f: f
    def post(self, *a, **k): return lambda f: f
fake("fastapi", APIRouter=_Router, Depends=lambda *a, **k: None, Request=object,
     HTTPException=_HTTPException,
     status=NS(HTTP_406_NOT_ACCEPTABLE=406, HTTP_429_TOO_MANY_REQUESTS=429, HTTP_202_ACCEPTED=202))
fake("fastapi.responses", JSONResponse=_JSONResponse)

# ---------------- agir bagimlilik golgeleri ----------------
fake("core.logger", logger=logging.getLogger("scen"))
logging.getLogger("scen").setLevel(logging.CRITICAL)
_db = MagicMock(); _db.get_store.return_value = None; _db.get_all_trade_history.return_value = []
fake("core.database", db_manager=_db)
fake("services.data_ingestion.tradingview_live_client", tradingview_live_client=MagicMock())
fake("services.engine.advanced_analytics", advanced_analytics_engine=MagicMock())
ha = NS(is_leader=False)
fake("services.engine.ha_manager", ha_manager=ha)
fake("services.analyzer.agent", analyzer_agent=MagicMock())
fake("services.agent_consensus.council", council_engine=MagicMock())

# alpaca_client: router/webhook icin kontrollu sahte; gercek sinif ayrica yuklenir
class SpreadStub:
    value = 0.05
    def get_bid_ask_spread(self, sym): return self.value
    def sync_open_positions(self): return []
spread_stub = SpreadStub()
fake("services.broker.alpaca_client", alpaca_client=spread_stub)

import core.markets as CM
import core.config as CFG
settings = CFG.settings
import services.risk_engine.market_hours as MH
import services.broker.factory as FAC
import services.market_feed.live_stream as LS      # gercek LiveTradeManager (ha lider degil -> sync yok)
import services.broker.alpaca_bridge as AB
from schemas.webhook import WebhookSignal
import services.order_router as R
import routers.webhook_router as WR

# gercek AlpacaClient (sahte modulden bagimsiz) yukle
_spec = importlib.util.spec_from_file_location("alpaca_client_real", os.path.join(ROOT, "services/broker/alpaca_client.py"))
ACR = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(ACR)

REAL_LTM = LS.live_trade_manager
ORIG_IS_OPEN = MH.market_hours_validator.is_market_open
ORIG_GAP = MH.market_hours_validator.is_nasdaq_opening_gap_phase
ORIG_CLS = MH.market_hours_validator.is_nasdaq_closing_soon
os.chdir(tempfile.mkdtemp(prefix="scen_nasdaq_"))   # reasoning_logs vb. proje disina yazilsin


def et(y, m, d, hh, mm):
    """ET yerel zamanindan UTC datetime."""
    return datetime(y, m, d, hh, mm, tzinfo=NY).astimezone(timezone.utc)


def utc(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=timezone.utc)


# ---------------- sonuc toplayici ----------------
RESULTS = []
def scen(sev, title):
    def deco(fn):
        def run():
            try:
                fn(); RESULTS.append(("OK", sev, title, ""))
            except AssertionError as e:
                RESULTS.append(("BULGU", sev, title, str(e)))
            except Exception as e:
                RESULTS.append(("HATA", sev, title, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}"))
        run.__name__ = fn.__name__
        ALL.append((fn.__name__, run)); return run
    return deco
ALL = []


# ======================================================================
# A) MARKET HOURS (DST, tatil, erken kapanis, cooldown, PRE/POST, hafta sonu)
# ======================================================================
@scen("KRITIK", "S01 DST baslangic (8 Mart 2026): Pzt 09:30 EDT = 13:30 UTC REGULAR")
def s01():
    s = MH.get_us_session(utc(2026, 3, 9, 13, 30))
    assert s["session"] == "REGULAR" and s["minutes_since_open"] == 0, s
    assert MH.get_us_session(utc(2026, 3, 9, 13, 29))["session"] == "PRE"
    s = MH.get_us_session(utc(2026, 3, 6, 14, 30))      # Cuma hala EST
    assert s["session"] == "REGULAR" and s["et_time"] == "09:30", s


@scen("KRITIK", "S02 DST bitis (1 Kasim 2026): Pzt 09:30 EST = 14:30 UTC REGULAR")
def s02():
    s = MH.get_us_session(utc(2026, 11, 2, 14, 30))
    assert s["session"] == "REGULAR" and s["minutes_since_open"] == 0, s
    assert MH.get_us_session(utc(2026, 11, 2, 14, 29))["session"] == "PRE"
    s = MH.get_us_session(utc(2026, 10, 30, 13, 30))    # Cuma hala EDT
    assert s["session"] == "REGULAR" and s["et_time"] == "09:30", s


@scen("ORTA", "S03 tzdata yok (_NY=None) yedek DST kurali zoneinfo ile 2024-2028 her 15 dk ayni")
def s03():
    saved = MH._NY
    bad = []
    try:
        t = utc(2024, 1, 1, 0, 0)
        # yalniz gecis gunlerinin cevresini tara (hiz icin)
        for y in range(2024, 2029):
            for (m, d) in ((3, 1), (11, 1)):
                base = utc(y, m, d, 0, 0)
                for k in range(0, 40 * 24 * 4):
                    t = base + timedelta(minutes=15 * k)
                    MH._NY = NY
                    ref = MH.to_eastern(t)
                    MH._NY = None
                    got = MH.to_eastern(t)
                    if ref.replace(tzinfo=None) != got.replace(tzinfo=None):
                        bad.append(t.isoformat())
                        if len(bad) > 3: break
                if bad: break
            if bad: break
    finally:
        MH._NY = saved
    assert not bad, f"fallback ET != zoneinfo ET ornek UTC: {bad[:3]}"


@scen("ORTA", "S04 TSI/TRT farki: yazin 16:30 TSI, kisin 17:30 TSI = 09:30 ET (detaydaki trt_time)")
def s04():
    ok, msg, d = ORIG_IS_OPEN("AAPL", utc(2026, 7, 1, 13, 30), for_exit=True)
    assert ok and d["trt_time"] == "16:30" and d["et_time"] == "09:30", d
    ok, msg, d = ORIG_IS_OPEN("AAPL", utc(2026, 12, 2, 14, 30), for_exit=True)
    assert ok and d["trt_time"] == "17:30" and d["et_time"] == "09:30", d
    # DST'in ABD/Avrupa farki: 8-29 Mart arasi 16:30 ET degil 15:30 TSI
    ok, msg, d = ORIG_IS_OPEN("AAPL", utc(2026, 3, 16, 13, 30), for_exit=True)   # ABD EDT, TR UTC+3
    assert d["trt_time"] == "16:30", d


@scen("KRITIK", "S05 2026 ABD tatilleri tam liste (Jul 3 gozlemlenen, Good Friday, Juneteenth)")
def s05():
    exp = {date(2026,1,1), date(2026,1,19), date(2026,2,16), date(2026,4,3), date(2026,5,25),
           date(2026,6,19), date(2026,7,3), date(2026,9,7), date(2026,11,26), date(2026,12,25)}
    got = MH.us_market_holidays(2026)
    assert got == exp, f"fark: eksik={sorted(exp-got)} fazla={sorted(got-exp)}"


@scen("KRITIK", "S06 2027/2022/2023 tatil kenar durumlari (Cumartesi/Pazar kaydirma, 1 Ocak Cumartesi)")
def s06():
    exp27 = {date(2027,1,1), date(2027,1,18), date(2027,2,15), date(2027,3,26), date(2027,5,31),
             date(2027,6,18), date(2027,7,5), date(2027,9,6), date(2027,11,25), date(2027,12,24)}
    got = MH.us_market_holidays(2027)
    assert got == exp27, f"2027 fark: eksik={sorted(exp27-got)} fazla={sorted(got-exp27)}"
    assert date(2027, 12, 31) not in MH.us_market_holidays(2027)          # 1 Oca 2028 Cmt -> Cuma ACIK
    assert date(2023, 1, 2) in MH.us_market_holidays(2023)                # 1 Oca 2023 Pazar -> Pzt
    assert date(2022, 6, 20) in MH.us_market_holidays(2022)               # Juneteenth Pazar -> Pzt


@scen("ORTA", "S07 erken kapanis gunleri (2025/2026/2027/2028)")
def s07():
    assert MH.us_early_close_days(2025) == {date(2025,7,3), date(2025,11,28), date(2025,12,24)}, MH.us_early_close_days(2025)
    assert MH.us_early_close_days(2026) == {date(2026,11,27), date(2026,12,24)}, MH.us_early_close_days(2026)
    assert MH.us_early_close_days(2027) == {date(2027,11,26)}, MH.us_early_close_days(2027)
    assert date(2028,7,3) in MH.us_early_close_days(2028)


@scen("ORTA", "S08 erken kapanis 27 Kas 2026: 12:29 giris serbest, 12:30 kapanis kalkani, 13:05 POST, 17:00 kapali")
def s08():
    ok, m, d = ORIG_IS_OPEN("AAPL", et(2026, 11, 27, 12, 29)); assert ok, (m, d)
    ok, m, d = ORIG_IS_OPEN("AAPL", et(2026, 11, 27, 12, 30)); assert not ok and d["reason"] == "CLOSING_GAP_PROTECTION", d
    ok, m, d = ORIG_IS_OPEN("AAPL", et(2026, 11, 27, 13, 5)); assert d["session"] == "POST_MARKET", d
    ok, m, d = ORIG_IS_OPEN("AAPL", et(2026, 11, 27, 17, 0), for_exit=True); assert not ok and d["session"] == "CLOSED", d


@scen("ORTA", "S09 acilis cooldown / kapanis korumasi sinirlari + cikis muafiyeti (14 Eki 2026 EDT)")
def s09():
    ok, m, d = ORIG_IS_OPEN("AAPL", et(2026, 10, 14, 9, 59)); assert not ok and d["reason"] == "SESSION_OPEN_COOLDOWN", d
    ok, m, d = ORIG_IS_OPEN("AAPL", et(2026, 10, 14, 10, 0)); assert ok, d
    ok, m, d = ORIG_IS_OPEN("AAPL", et(2026, 10, 14, 15, 29)); assert ok, d
    ok, m, d = ORIG_IS_OPEN("AAPL", et(2026, 10, 14, 15, 30)); assert not ok and d["reason"] == "CLOSING_GAP_PROTECTION", d
    ok, m, d = ORIG_IS_OPEN("AAPL", et(2026, 10, 14, 9, 31), for_exit=True); assert ok
    ok, m, d = ORIG_IS_OPEN("AAPL", et(2026, 10, 14, 15, 45), for_exit=True); assert ok


@scen("ORTA", "S10 PRE/POST: ext acik -> giris serbest; kapali -> giris yok, cikis serbest")
def s10():
    saved = settings.alpaca_extended_hours
    try:
        settings.alpaca_extended_hours = True
        ok, m, d = ORIG_IS_OPEN("AAPL", et(2026, 10, 14, 8, 0)); assert ok and d["session"] == "PRE_MARKET", d
        ok, m, d = ORIG_IS_OPEN("AAPL", et(2026, 10, 14, 18, 0)); assert ok and d["session"] == "POST_MARKET", d
        settings.alpaca_extended_hours = False
        ok, m, d = ORIG_IS_OPEN("AAPL", et(2026, 10, 14, 8, 0)); assert not ok and d["reason"] == "EXTENDED_HOURS_DISABLED", d
        ok, m, d = ORIG_IS_OPEN("AAPL", et(2026, 10, 14, 8, 0), for_exit=True); assert ok, d
    finally:
        settings.alpaca_extended_hours = saved


@scen("ORTA", "S11 hafta sonu / gece / Cuma 20:00 sonrasi / Pzt 03:59 ET kapali; Cuma 19:59 POST")
def s11():
    for t in (utc(2026, 10, 17, 15, 0), utc(2026, 10, 18, 23, 0), et(2026, 10, 19, 3, 59), et(2026, 10, 16, 20, 0)):
        ok, m, d = ORIG_IS_OPEN("AAPL", t); assert not ok, (t, d)
    ok, m, d = ORIG_IS_OPEN("AAPL", et(2026, 10, 16, 19, 59)); assert ok and d["session"] == "POST_MARKET", d
    # UTC'de Cumartesi 00:30 = Cuma 20:30 ET -> kapali (POST bitti), ama ET tarihi Cuma: WEEKEND degil
    ok, m, d = ORIG_IS_OPEN("AAPL", utc(2026, 10, 17, 0, 30)); assert not ok and d["reason"] != "WEEKEND", d


@scen("KRITIK", "S12 tatilde (Sukran Gunu 26 Kas, Good Friday 3 Nis) giris/cikis kapali")
def s12():
    for t in (et(2026, 11, 26, 11, 0), et(2026, 4, 3, 11, 0)):
        ok, m, d = ORIG_IS_OPEN("AAPL", t); assert not ok and d["reason"] == "HOLIDAY", d


@scen("DUSUK", "S13 olu kod: 'acilis gap fazi' etiketi ve kapanisa-yakin risk yarilamasi ulasilabilir mi?")
def s13():
    v = MH.market_hours_validator
    hit_gap = hit_cls = 0
    base = et(2026, 10, 14, 9, 30)
    for k in range(0, 390):
        t = base + timedelta(minutes=k)
        ok = ORIG_IS_OPEN("AAPL", t)[0]
        if ok and v.is_nasdaq_opening_gap_phase("AAPL", t): hit_gap += 1
        if ok and v.is_nasdaq_closing_soon("AAPL", t): hit_cls += 1
    assert hit_gap > 0 and hit_cls > 0, (f"giris izinli iken gap-fazi={hit_gap} dk, kapanisa-yakin={hit_cls} dk "
                                          "(cooldown/guard 30 dk > gap 20 dk; order_router:519-521 ve :632-634 ulasilamaz)")


@scen("DUSUK", "S14 BIST resmi tatil (29 Eki 2026 Cumhuriyet Bayrami) kapali olmali")
def s14():
    ok, m, d = ORIG_IS_OPEN("THYAO.IS", utc(2026, 10, 29, 8, 0))     # 11:00 TSI Persembe
    assert not ok, f"BIST tatil gunu seans ACIK sayildi: {m}"


@scen("ORTA", "S15 BIST TSI penceresi: 07:00 UTC cooldown, 07:30 UTC acik, 15:05 UTC acik, 15:06 kapali (yaz/kis ayni)")
def s15():
    assert not ORIG_IS_OPEN("THYAO.IS", utc(2026, 12, 2, 7, 0))[0]
    assert ORIG_IS_OPEN("THYAO.IS", utc(2026, 12, 2, 7, 30))[0]
    assert ORIG_IS_OPEN("THYAO.IS", utc(2026, 7, 1, 15, 5))[0]
    assert not ORIG_IS_OPEN("THYAO.IS", utc(2026, 7, 1, 15, 6))[0]


# ======================================================================
# B) SINIFLANDIRMA / SEMBOL
# ======================================================================
@scen("ORTA", "S16 GBTC/ETHE/GLXY hisse (NASDAQ); BIST .IS -> BIST")
def s16():
    for s in ("GBTC", "ETHE", "BITO", "NASDAQ:MSTR", "COIN"):
        assert CM.classify_market(s) == "NASDAQ", s
        assert MH.MarketHoursValidator.get_market_type(s) == "NASDAQ", s
    assert CM.classify_market("THYAO.IS") == "BIST" and CM.classify_market("BIST:THYAO") == "BIST"


@scen("ORTA", "S17 gercek ABD hisse/ETF'leri LINK (Interlink), SOL (Emeren), BTC/ETH (Grayscale Mini) KRIPTO sayilmamali")
def s17():
    bad = {s: CM.classify_market(f"NASDAQ:{s}") for s in ("LINK", "SOL", "BTC", "ETH") if CM.classify_market(f"NASDAQ:{s}") != "NASDAQ"}
    assert not bad, f"borsa oneki ABD hissesi dedigi halde KRIPTO'ya siniflandi: {bad} (core/markets.py:29,110)"


@scen("DUSUK", "S18 BRK.B / BF.B (sinif B hisseleri) sembol dogrulamasini gecmeli")
def s18():
    try:
        out = CM.normalize_symbol("NYSE:BRK.B")
    except ValueError as e:
        raise AssertionError(f"BRK.B reddedildi: {e} (core/markets.py:41 regex '.' kabul etmiyor)")
    assert out in ("BRK.B", "BRKB"), out
    assert CM.normalize_symbol("BRK-B") != "BRKB", "BRK-B -> 'BRKB' yanlis (Alpaca sembolu BRK.B)"


# ======================================================================
# C) ORDER ROUTER (sahte LTM ile)
# ======================================================================
class FakeLTM:
    def __init__(self):
        self.positions, self.trade_history, self.cooldown_list = {}, [], {}
        self.closed, self.opened, self.shadow = [], None, []
        self.is_paused = False; self.market_prices = {}; self.ret_none = False
    def close_position(self, pid, reason):
        p = self.positions.pop(pid, None)
        if p: self.closed.append((pid, reason)); return {"id": pid}
        return None
    def open_position(self, **kw):
        if self.ret_none: return None
        px = kw.get("entry_price_override") or 100.0
        qty = kw.get("qty_override") or 1
        p = NS(id="P1", symbol=kw["symbol"], market="NASDAQ", status="OPEN", quantity=qty, entry_price=px,
               nominal_value=qty * px, target_profit_price=px * 1.03, stop_loss_price=px * 0.985, broker_order_id="X",
               side="BUY")
        self.positions[p.id] = p; self.opened = kw; return p
    def open_shadow_position(self, **kw): self.shadow.append(kw); return None
    def save_state(self): pass
    def __getattr__(self, n):
        if n.startswith("_"): raise AttributeError(n)
        return MagicMock()

brokers = []
def mk_broker(**kw):
    b = MagicMock(); b.api = MagicMock()
    b.place_bracket_order.return_value = {"status": "success", "order_id": "O1"}
    b.get_open_positions.return_value = kw.get("positions", [])
    b.get_pending_orders.return_value = kw.get("pending", [])
    b.close_position.return_value = {"status": "success"}
    b.get_cash_balance.return_value = 100000.0
    brokers.append(b); return b
CUR_BROKER = {"b": mk_broker()}
def get_broker_stub(*a, **k): return CUR_BROKER["b"]
FAC.get_broker = get_broker_stub; R.get_broker = get_broker_stub

def wire(mode="PAPER", now=None, ltm=None, bist_open=True):
    """Router'i mutlu-yol icin kur; now verilirse piyasa saati o ana sabitlenir."""
    ltm = ltm or FakeLTM()
    R.live_trade_manager = ltm
    settings.trading_mode = mode
    R._freqtrade_cooldowns.clear()
    spread_stub.value = 0.05
    R.council_engine.convene = lambda s: {"approved": True, "mode": "DIRECTIONAL", "score": 80.0, "reason": ""}
    R.analyzer_agent.analyze_and_evaluate = lambda s: {
        "risk_assessment": {"passed_hard_rules": True, "adjusted_quantity": float(s.quantity or 1), "rejection_reasons": []},
        "skills_audit": {"overall_skill_score": 70}}
    v = R.market_hours_validator
    if now is None:
        v.is_market_open = lambda sym, *a, **k: (True, "ok", {"session": "REGULAR"})
        v.is_nasdaq_opening_gap_phase = lambda *a, **k: False
        v.is_nasdaq_closing_soon = lambda *a, **k: False
    else:
        v.is_market_open = lambda sym, n=None, for_exit=False: ORIG_IS_OPEN(sym, now, for_exit=for_exit)
        v.is_nasdaq_opening_gap_phase = lambda sym, n=None: ORIG_GAP(sym, now)
        v.is_nasdaq_closing_soon = lambda sym, n=None: ORIG_CLS(sym, now)
    CUR_BROKER["b"] = mk_broker()
    return ltm

def sig(symbol, action="BUY", **kw):
    return WebhookSignal(symbol=symbol, action=action, passphrase="x", price=kw.pop("price", 100.0),
                         timestamp_ms=int(time.time() * 1000), **kw)

def kelly_cap(budget):
    from services.risk_engine.kelly_criterion import kelly_engine
    return budget * kelly_engine.calculate_allocation_pct([], ai_score=5.0)


@scen("ORTA", "S19 BIST BUY/SELL/CLOSE yalniz simulasyon: broker'a hic emir gitmez (LIVE modda bile)")
def s19():
    for mode in ("PAPER", "LIVE"):
        ltm = wire(mode)
        for a in ("BUY", "SELL", "CLOSE"):
            r = R.process_order(sig("THYAO.IS", a, price=300.0, quantity=1.0))
            assert r["status"] == "bist_simulation_only", (a, r)
        b = CUR_BROKER["b"]
        assert not b.place_bracket_order.called and not b.close_position.called
    settings.trading_mode = "PAPER"


@scen("KRITIK", "S20 SELL/CLOSE seans disinda (hafta sonu, tatil, cooldown, kapanis kalkani) ENGELLENMEMELI")
def s20():
    for t in (utc(2026, 10, 17, 15, 0), et(2026, 11, 26, 11, 0), et(2026, 10, 14, 9, 40), et(2026, 10, 14, 15, 45), et(2026, 10, 14, 2, 0)):
        ltm = wire("PAPER", now=t)
        ltm.positions["P0"] = NS(id="P0", symbol="AAPL", market="NASDAQ", status="OPEN")
        R.council_engine.convene = MagicMock(side_effect=RuntimeError("boom"))
        r = R.process_order(sig("AAPL", "SELL"))
        assert r["status"] == "success" and r["closed"] is True, (t, r)


@scen("KRITIK", "S21 BUY acilis cooldown (09:45 ET) / kapanis kalkani (15:40 ET) / hafta sonu / tatil -> MARKET_CLOSED")
def s21():
    for t in (et(2026, 10, 14, 9, 45), et(2026, 10, 14, 15, 40), utc(2026, 10, 17, 15, 0), et(2026, 11, 26, 11, 0)):
        ltm = wire("PAPER", now=t)
        r = R.process_order(sig("AAPL", "BUY", price=200.0, quantity=1.0))
        assert r["status"] == "rejected" and r["reason"] == "MARKET_CLOSED" and ltm.opened is None, (t, r)
    ltm = wire("PAPER", now=et(2026, 10, 14, 10, 5))
    r = R.process_order(sig("AAPL", "BUY", price=200.0, quantity=1.0))
    assert r["status"] == "success" and ltm.opened, r


@scen("ORTA", "S22 PRE-market girisi: tam sayi hisse, risk yarilanir, sermaye <= Kelly tavani")
def s22():
    ltm = wire("PAPER", now=et(2026, 10, 14, 8, 0))
    r = R.process_order(sig("AAPL", "BUY", price=187.31, quantity=1.0, indicators={"atr_pct": 1.5}))
    assert r["status"] == "success", r
    q = ltm.opened["qty_override"]
    assert q == int(q) and q >= 1, f"PRE'de kesirli lot: {q}"
    assert ltm.opened["capital"] <= kelly_cap(settings.stock_budget_usd) + 1.0, (ltm.opened["capital"], kelly_cap(settings.stock_budget_usd))


@scen("KRITIK", "S23 pahali hisse (tek lot butceyi/tavani asar): PRE/POST'ta giris reddedilmeli, asla tavan ustu lot")
def s23():
    cap = kelly_cap(settings.stock_budget_usd)
    for price in (cap * 1.5, settings.stock_budget_usd * 1.2, 25000.0):
        ltm = wire("PAPER", now=et(2026, 10, 14, 18, 0))     # POST
        r = R.process_order(sig("BKNG", "BUY", price=price, quantity=1.0, indicators={"atr_pct": 1.5}))
        if ltm.opened:
            assert ltm.opened["capital"] <= cap + 1.0, f"tek lot {ltm.opened['capital']:.0f} > tavan {cap:.0f} (fiyat {price:.0f})"
        else:
            assert r["status"] == "rejected", r


@scen("ORTA", "S24 pahali hisse REGULAR seans: kesirli lot ile tavan icinde")
def s24():
    cap = kelly_cap(settings.stock_budget_usd)
    ltm = wire("PAPER", now=et(2026, 10, 14, 11, 0))
    r = R.process_order(sig("BKNG", "BUY", price=9000.0, quantity=1.0, indicators={"atr_pct": 1.5}))
    assert r["status"] == "success", r
    assert ltm.opened["capital"] <= cap + 1.0 and ltm.opened["qty_override"] < 1.0, ltm.opened


@scen("ORTA", "S25 gap-up: canli fiyat sinyalin %3 uzerinde -> FOMO reddi (gap-down simetrisi ayri senaryoda)")
def s25():
    ltm = wire("PAPER", now=et(2026, 10, 14, 11, 0))
    ltm.market_prices = {"AAPL": {"price": 103.0}}
    r = R.process_order(sig("AAPL", "BUY", price=100.0, quantity=1.0, indicators={"atr_pct": 1.5}))
    assert r["status"] == "rejected" and r["reason"] == "FOMO_SLIPPAGE", r


@scen("ORTA", "S26 gap-down: canli fiyat sinyalin %6 ALTINDA -> bayat sinyal fiyatindan giris + stop canli fiyatin ustunde kalmamali")
def s26():
    ltm = wire("PAPER", now=et(2026, 10, 14, 11, 0))
    ltm.market_prices = {"AAPL": {"price": 94.0}}
    r = R.process_order(sig("AAPL", "BUY", price=100.0, quantity=1.0, indicators={"atr_pct": 1.5}))
    if r["status"] == "success":
        sl = 100.0 * (1 - 0.015)   # tipik stop; gercek stop LTM'de hesaplanir, burada sinyal fiyatindan >= %1 alti
        assert ltm.opened["entry_price_override"] <= 94.0 * 1.01, (
            f"canli {94.0} iken giris {ltm.opened['entry_price_override']} (sinyal fiyati) ile acildi; negatif sapma kontrolu yok (order_router:603 yalniz pozitif)")


@scen("ORTA", "S27 NASDAQ kotasi: 4 gercek pozisyon doluyken 5. giris reddedilir; toplam 10 kotasi")
def s27():
    ltm = wire("PAPER")
    for i, s in enumerate(("AAPL", "MSFT", "NVDA", "AMD")):
        ltm.positions[f"X{i}"] = NS(id=f"X{i}", symbol=s, market="NASDAQ", status="OPEN", nominal_value=100.0)
    r = R.process_order(sig("COST", "BUY", quantity=1.0))
    assert r["status"] == "rejected" and "CORRELATION_LIMIT" in str(r), r
    ltm = wire("PAPER")
    for i in range(10):
        ltm.positions[f"Y{i}"] = NS(id=f"Y{i}", symbol=f"C{i}USDT", market="CRYPTO", status="OPEN", nominal_value=10.0)
    r = R.process_order(sig("COST", "BUY", quantity=1.0))
    assert r["status"] == "rejected" and "PORTFOLIO_QUOTA_FULL" in str(r), r


@scen("DUSUK", "S28 SIMULATION modunda yerel pozisyon reddedilirse (sektor/kota/nakit) durum 'rejected' olmali")
def s28():
    ltm = wire("SIMULATION"); ltm.ret_none = True
    r = R.process_order(sig("AAPL", "BUY", quantity=1.0))
    settings.trading_mode = "PAPER"
    assert r["status"] != "success", f"pozisyon acilmadi ama status={r['status']!r} (order_router:753)"


@scen("ORTA", "S29 TSI gece kilidi: 23:30 UTC = 02:30 TSI altcoin reddi; 22:30 UTC = 01:30 TSI serbest (hisse etkilenmez)")
def s29():
    class FD(datetime):
        _now = None
        @classmethod
        def now(cls, tz=None): return cls._now
    saved = R.datetime
    R.datetime = FD
    try:
        FD._now = utc(2026, 10, 14, 23, 30)
        wire("PAPER"); r = R.process_order(sig("NEARUSDT", "BUY", price=5.0, quantity=1.0, indicators={"volume_ratio": 2.0}))
        assert r["status"] == "rejected" and "NOCTURNAL" in str(r), r
        FD._now = utc(2026, 10, 14, 22, 30)
        wire("PAPER"); r = R.process_order(sig("NEARUSDT", "BUY", price=5.0, quantity=1.0, indicators={"volume_ratio": 2.0}))
        assert "NOCTURNAL" not in str(r), r
        FD._now = utc(2026, 10, 14, 23, 30)
        wire("PAPER"); r = R.process_order(sig("AAPL", "BUY", price=100.0, quantity=1.0))
        assert "NOCTURNAL" not in str(r), r
    finally:
        R.datetime = saved


@scen("ORTA", "S30 LIVE micro-sync: broker'da AAPL var, yerelde yok -> cift alim engellenir")
def s30():
    ltm = wire("LIVE")
    CUR_BROKER["b"] = mk_broker(positions=[{"symbol": "AAPL"}])
    r = R.process_order(sig("AAPL", "BUY", quantity=1.0))
    settings.trading_mode = "PAPER"
    assert r["status"] == "rejected" and "MICRO_SYNC" in str(r), r


# ======================================================================
# D) WEBHOOK
# ======================================================================
class FakeReq:
    client = NS(host="127.0.0.1"); headers = {}

def hook(symbol, action, ts_off=0, **kw):
    s = WebhookSignal(symbol=symbol, action=action, passphrase="test-pass",
                      timestamp_ms=int(time.time() * 1000) + ts_off, price=kw.pop("price", 100.0), **kw)
    return s

def call_hook(s):
    seen = []
    WR.process_order = lambda sig_: (seen.append(sig_) or {"status": "success"})
    try:
        r = asyncio.run(WR.webhook_receiver(s, FakeReq()))
    except _HTTPException as e:
        r = _JSONResponse(e.status_code, {"detail": e.detail})
    return r, seen

def reset_hook():
    WR.processed_signals.clear(); WR.signal_flood_tracker.clear()
    WR.alpaca_client = spread_stub; spread_stub.value = 0.05
    REAL_LTM.is_paused = False


@scen("KRITIK", "S31 webhook: SELL/CLOSE/FLAT koruma modu, bayat zaman damgasi, makas yok iken bile process_order'a ulasir")
def s31():
    for a in ("SELL", "CLOSE", "FLAT"):
        reset_hook(); REAL_LTM.is_paused = True; spread_stub.value = None
        r, seen = call_hook(hook("AAPL", a, ts_off=-60000))
        assert seen and not isinstance(r, _JSONResponse), (a, getattr(r, "content", r))
    REAL_LTM.is_paused = False


@scen("ORTA", "S32 webhook: BUY koruma modunda 403; bayat 406; makas genis 202; LONG takma adi BUY gibi korunur")
def s32():
    reset_hook(); REAL_LTM.is_paused = True
    r, seen = call_hook(hook("AAPL", "LONG"))
    assert isinstance(r, _JSONResponse) and r.status_code == 403 and not seen, r
    reset_hook()
    r, seen = call_hook(hook("AAPL", "LONG", ts_off=-60000)); assert r.status_code == 406 and not seen
    reset_hook(); spread_stub.value = 0.9
    r, seen = call_hook(hook("AAPL", "BUY")); assert r.status_code == 202 and not seen


@scen("ORTA", "S33 webhook: BIST girisi (THYAO.IS) Alpaca makas kapisina TAKILMAMALI (yalniz simulasyon)")
def s33():
    # gercek AlpacaClient ile: anahtar var, HTTP katmani yakalanir
    cl = ACR.AlpacaClient(); cl.api_key = "PKTEST"; cl.api_secret = "S"
    urls = []
    class Resp:
        status_code = 404; text = ""
        def json(self): return {}
    cl.session = NS(get=lambda url, **k: (urls.append(url) or Resp()))
    reset_hook(); WR.alpaca_client = cl
    r, seen = call_hook(hook("THYAO.IS", "BUY", price=300.0))
    WR.alpaca_client = spread_stub
    assert seen, (f"BIST girisi process_order'a ulasmadi: HTTP {getattr(r,'status_code',None)} {getattr(r,'content',None)}; "
                  f"Alpaca sorgusu: {urls[:1]} (alpaca_client.py:269 uzunluk>5 => 'kripto' dali; webhook_router.py:158-166)")


@scen("DUSUK", "S34 'USD' alt dizgisi iceren hisse/ETF (USDU, USDX): spread/bridge kripto dalina sapmamali")
def s34():
    cl = ACR.AlpacaClient(); cl.api_key = "PKTEST"; cl.api_secret = "S"
    urls = []
    class Resp:
        status_code = 404; text = ""
        def json(self): return {}
    cl.session = NS(get=lambda url, **k: (urls.append(url) or Resp()))
    cl.get_bid_ask_spread("USDU")
    assert urls and "/v2/stocks/USDU" in urls[0], f"hisse kripto ucuna gitti: {urls}"


# ======================================================================
# E) ALPACA BRIDGE
# ======================================================================
class FakeApi:
    def __init__(self, fail_on=None):
        self.calls = []; self.fail_on = fail_on or (lambda kw: None)
    def submit_order(self, **kw):
        self.calls.append(kw)
        err = self.fail_on(kw)
        if err: raise Exception(err)
        return NS(id=f"ord{len(self.calls)}", _raw=dict(kw))

def mk_bridge(api, ext=False):
    b = AB.AlpacaBroker.__new__(AB.AlpacaBroker)
    b.api = api; b.is_paper = True
    b._in_extended_session = lambda sym: ext
    b.get_realtime_prices = lambda syms: {}
    return b


@scen("ORTA", "S35 kesirli lot (rutin: router her zaman kesirli qty uretir) -> broker tarafi bracket/OCO korumasi olmali")
def s35():
    api = FakeApi(); b = mk_bridge(api)
    r = b.place_bracket_order("AAPL", "BUY", 3.4567, 210.0, 195.0, limit_price=200.16)
    assert r["status"] == "success"
    assert any(c.get("order_class") in ("bracket", "oto", "oco") for c in api.calls), (
        f"{len(api.calls)} bagimsiz emir: " + ", ".join(f"{c['side']}/{c['type']}" for c in api.calls) +
        " -> SL ve TP ayni qty icin ayri satis emri, giris dolmadan gonderiliyor, OCO yok (alpaca_bridge.py:211-259)")


@scen("ORTA", "S36 bracket reddi (wash trade/extended hours) -> yedek duz emir 'korumasiz' diye isaretlenmeli")
def s36():
    api = FakeApi(fail_on=lambda kw: "wash trade detected" if kw.get("order_class") == "bracket" else None)
    b = mk_bridge(api)
    r = b.place_bracket_order("AAPL", "BUY", 5.0, 210.0, 195.0, limit_price=200.0)    # tam sayi -> bracket dali
    assert r["status"] == "success" and not any(c.get("order_class") for c in api.calls[1:]), api.calls
    assert any(k in r for k in ("fallback", "unprotected", "protected", "partial")), (
        f"yedek emir TP/SL'siz gitti ama sonuc dict'inde isaret yok: {sorted(r)} (alpaca_bridge.py:289-309)")


@scen("ORTA", "S37 bracket tam sayi lot: bacaklar GTC olmali (gece boyu sunucu tarafi stop)")
def s37():
    api = FakeApi(); b = mk_bridge(api)
    b.place_bracket_order("AAPL", "BUY", 5.0, 210.0, 195.0, limit_price=200.0)
    c = api.calls[0]
    assert c.get("order_class") == "bracket" and c["time_in_force"] == "gtc", (
        f"time_in_force={c['time_in_force']!r}: gun sonunda TP/SL bacaklari iptal olur, overnight pozisyon korumasiz (alpaca_bridge.py:178)")


@scen("DUSUK", "S38 bridge is_crypto: 'USD' alt dizgisi iceren hisse sembolu (USDU) gunluk (day) emir almali")
def s38():
    api = FakeApi(); b = mk_bridge(api)
    b.place_bracket_order("USDU", "BUY", 5.0, 30.0, 28.0, limit_price=29.0)
    assert api.calls[0]["time_in_force"] == "day", f"tif={api.calls[0]['time_in_force']} (alpaca_bridge.py:177 `'USD' in sym`)"


@scen("ORTA", "S39 PRE seans bridge: kesirli qty tam sayiya iner, <1 ise emir iptal; extended_hours=True limit")
def s39():
    api = FakeApi(); b = mk_bridge(api, ext=True)
    r = b.place_bracket_order("AAPL", "BUY", 0.6, 210.0, 195.0, limit_price=200.0)
    assert r["status"] == "error" and not api.calls, r
    r = b.place_bracket_order("AAPL", "BUY", 2.7, 210.0, 195.0, limit_price=200.0)
    assert api.calls[0]["qty"] == 2.0 and api.calls[0].get("extended_hours") is True, api.calls[0]


# ======================================================================
# F) GERCEK LiveTradeManager (sektor, GBTC, hayalet temizligi, SL gating, risk boyutu)
# ======================================================================
def fresh_ltm():
    LS.LiveTradeManager.available_cash = property(lambda s: 100000.0)
    l = LS.LiveTradeManager()
    l.market_prices = {}
    return l

def put_pos(l, sym, price=100.0, qty=1.0, opened=None, status="OPEN", market="NASDAQ"):
    p = LS.ActivePosition(id=f"POS-{sym}", symbol=sym, market=market, side="BUY", entry_price=price, current_price=price,
                          quantity=qty, nominal_value=price * qty, target_profit_price=price * 1.05,
                          stop_loss_price=price * 0.97, break_even_trigger_price=price * 1.02,
                          opened_at=opened or datetime.now(timezone.utc).isoformat(), status=status)
    l.positions[p.id] = p; return p


@scen("ORTA", "S40 sektor siniri (maks 2): yari iletken kumelenmesi -- haritada olmayan MU/AMAT/LRCX sinirsiz giriyor mu?")
def s40():
    settings.trading_mode = "SIMULATION"
    l = fresh_ltm(); CUR_BROKER["b"] = mk_broker()
    put_pos(l, "NVDA"); put_pos(l, "AMD")
    p3 = l.open_position("AVGO", capital=500, entry_price_override=100.0)
    assert p3 is None, "haritadaki 3. yari iletken (AVGO) engellenmeli"
    p4 = l.open_position("MU", capital=500, entry_price_override=100.0)
    p5 = l.open_position("AMAT", capital=500, entry_price_override=100.0)
    settings.trading_mode = "PAPER"
    assert not (p4 and p5), "NVDA+AMD acikken MU ve AMAT de acildi: SECTOR_MAP'te yok (live_stream.py:1076-1083) -> 4 yari iletken"


@scen("ORTA", "S41 GBTC (hisse) icin LTM.open_position Alpaca emrini kendisi gonderir (AAPL ile ayni yol)")
def s41():
    counts = {}
    for sym in ("AAPL", "GBTC"):
        settings.trading_mode = "PAPER"
        l = fresh_ltm(); CUR_BROKER["b"] = mk_broker()
        l.open_position(sym, capital=500, entry_price_override=50.0, qty_override=3.3)
        counts[sym] = CUR_BROKER["b"].place_bracket_order.call_count
    assert counts["AAPL"] == counts["GBTC"], f"emir sayilari {counts}: 'BTC' in sym (live_stream.py:1186,556) GBTC'yi kripto yoluna sokuyor"


@scen("KRITIK", "S42 LIVE: Alpaca senkronu [] dondurunce (429/401/devre kesici) yerel hisse pozisyonlari 'hayalet' diye KAPATILMAMALI")
def s42():
    # gercek istemci: hata durumunda None degil [] dondurur
    cl = ACR.AlpacaClient(); cl.api_key = "PKTEST"; cl.api_secret = "S"
    cl.circuit_breaker_until = time.time() + 600
    assert cl.sync_open_positions() is None, (
        f"devre kesici acikken sync_open_positions() -> {cl.sync_open_positions()!r} (None olmali; alpaca_client.py:173,192)")


@scen("KRITIK", "S43 ghost-cleanup: sync [] ise LIVE'da 60 sn'den eski NASDAQ pozisyonu + broker.close_position cagrisi")
def s43():
    l = fresh_ltm(); ha.is_leader = True
    settings.trading_mode = "LIVE"
    old = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    put_pos(l, "AAPL", opened=old)
    spread_stub.sync_open_positions = lambda: []            # gercek istemcinin 401/403/429/devre-kesici donusu
    CUR_BROKER["b"] = mk_broker(pending=[])
    try:
        l.sync_with_broker()
    finally:
        ha.is_leader = False; settings.trading_mode = "PAPER"
        spread_stub.sync_open_positions = lambda: []
    liquidated = CUR_BROKER["b"].close_position.called
    still = l.positions.get("POS-AAPL")
    assert still is not None and still.status == "OPEN" and not liquidated, (
        f"AAPL durum={getattr(still,'status',None)} broker_close_cagrildi={liquidated} (live_stream.py:330-346)")


@scen("ORTA", "S44 ghost-cleanup PAPER modda dokunmaz; bekleyen emir (pending) varsa dokunmaz")
def s44():
    l = fresh_ltm(); ha.is_leader = True
    old = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    put_pos(l, "AAPL", opened=old)
    settings.trading_mode = "PAPER"; CUR_BROKER["b"] = mk_broker(pending=[])
    try:
        l.sync_with_broker()
        assert l.positions["POS-AAPL"].status == "OPEN"
        settings.trading_mode = "LIVE"; CUR_BROKER["b"] = mk_broker(pending=["AAPL"])
        l.sync_with_broker()
        assert l.positions["POS-AAPL"].status == "OPEN"
    finally:
        ha.is_leader = False; settings.trading_mode = "PAPER"


def _eval_at(now, price):
    l = fresh_ltm(); CUR_BROKER["b"] = mk_broker()
    settings.trading_mode = "LIVE"
    put_pos(l, "AAPL", price=100.0)
    l.market_prices["AAPL"] = {"price": price, "change_pct": 0.0, "last_updated_ts": time.time(), "market": "NASDAQ"}
    v = MH.market_hours_validator
    v.is_market_open = lambda sym, n=None, for_exit=False: ORIG_IS_OPEN(sym, now, for_exit=for_exit)
    try:
        l._evaluate_open_positions()
    finally:
        settings.trading_mode = "PAPER"
    return l.positions["POS-AAPL"].status


@scen("KRITIK", "S45 yerel SL/flash-crash degerlendirmesi acilis cooldown ve kapanis kalkani penceresinde de calismali (cikis!)")
def s45():
    mid = _eval_at(et(2026, 10, 14, 12, 0), 90.0)
    assert mid != "OPEN", f"kontrol: ogle -%10 kapanmadi ({mid}) -- test ortami degerlendirmeyi calistirmiyor"
    late = _eval_at(et(2026, 10, 14, 15, 40), 90.0)
    early = _eval_at(et(2026, 10, 14, 9, 45), 90.0)
    assert late != "OPEN" and early != "OPEN", (
        f"-%10 dususte pozisyon 15:40 ET durum={late}, 09:45 ET durum={early} (live_stream.py:1656 is_market_open(for_exit=False) -> SL/TP/flash-crash atlanir)")


@scen("DUSUK", "S46 zaman-asimi/hacim-cekilmesi: opened_at (isoformat) ile strptime('%Y-%m-%d %H:%M:%S') uyumu")
def s46():
    l = fresh_ltm(); CUR_BROKER["b"] = mk_broker(); settings.trading_mode = "PAPER"
    p = l.open_position("AAPL", capital=500, entry_price_override=100.0, qty_override=2.0)
    assert p is not None
    try:
        datetime.strptime(p.opened_at, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise AssertionError(f"opened_at={p.opened_at!r} strptime ile cozulmuyor -> live_stream.py:1748/1916/2046 try/except pass ile SESSIZCE devre disi")


@scen("ORTA", "S47 router boyutlandirma: nihai SL (ATR x2 'kaucuk kalkan' dahil) ile gercek risk hedef %1 butce civarinda kalmali")
def s47():
    settings.trading_mode = "PAPER"
    l = fresh_ltm(); CUR_BROKER["b"] = mk_broker()
    wire("PAPER", now=et(2026, 10, 14, 11, 0), ltm=l)
    R.live_trade_manager = l
    r = R.process_order(sig("AAPL", "BUY", price=200.0, quantity=1.0, indicators={"atr_pct": 1.6}))
    assert r["status"] == "success", r
    pos = [p for p in l.positions.values() if p.symbol == "AAPL"][0]
    risk_usd = (pos.entry_price - pos.stop_loss_price) * pos.quantity
    risk_pct_budget = risk_usd / R._market_budget("NASDAQ") * 100.0
    assert risk_pct_budget <= 1.25, (f"gercek risk %{risk_pct_budget:.2f} butce (hedef %1): sl_mesafe=%{(pos.entry_price-pos.stop_loss_price)/pos.entry_price*100:.2f}, "
                                      f"qty={pos.quantity}, nominal=${pos.nominal_value:.0f} (order_router:664-673 vs live_stream:1120-1127)")


@scen("ORTA", "S48 zararda butce kuculur: stock_budget_usd tabani yari butcede kalir (hisse/kripto ayri)")
def s48():
    l = wire("PAPER")
    l.trade_history = [{"market": "NASDAQ", "net_pnl": -6000.0}, {"market": "CRYPTO", "net_pnl": -500.0}]
    assert R._market_budget("NASDAQ") == settings.stock_budget_usd * 0.5
    assert R._market_budget("CRYPTO") == max(settings.crypto_paper_budget - 500.0, settings.crypto_paper_budget * 0.5)


@scen("DUSUK", "S49 live_stream modul duzeyi ZoneInfo('Europe/Istanbul') tzdata yoksa import'u cokertmemeli")
def s49():
    src = open(os.path.join(ROOT, "services/market_feed/live_stream.py"), encoding="utf-8").read()
    tree = ast.parse(src)
    unguarded = [n.lineno for n in tree.body if isinstance(n, ast.Assign)
                 and "ZoneInfo(" in ast.get_source_segment(src, n)]
    assert not unguarded, f"modul duzeyi korumasiz ZoneInfo(...) satir {unguarded}; market_hours.py ise try/except ile yedekli"


@scen("ORTA", "S50 FREQTRADE cooldown: SELL sonrasi 10 dk icinde hisse BUY reddi (kar ile kapanista da) -- politika dogrulamasi")
def s50():
    ltm = wire("PAPER")
    ltm.positions["P0"] = NS(id="P0", symbol="AAPL", market="NASDAQ", status="OPEN")
    assert R.process_order(sig("AAPL", "SELL"))["closed"] is True
    r = R.process_order(sig("AAPL", "BUY", quantity=1.0))
    assert r["status"] == "rejected" and "FREQTRADE" in str(r), r


# ----------------------------------------------------------------------
if __name__ == "__main__":
    only = sys.argv[1:]
    for name, run in ALL:
        if only and name not in only: continue
        run()
    ok = sum(1 for r in RESULTS if r[0] == "OK")
    for st, sev, title, det in RESULTS:
        print(f"[{st:5}] ({sev}) {title}")
        if det and st != "OK":
            print("        -> " + det.replace("\n", "\n           "))
    print(f"\nTOPLAM {len(RESULTS)} senaryo | OK={ok} | BULGU={sum(1 for r in RESULTS if r[0]=='BULGU')} | HATA={sum(1 for r in RESULTS if r[0]=='HATA')}")
