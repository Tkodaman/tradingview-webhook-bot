"""
Kripto Risk Komitesi - ADVERSARIAL senaryolar (Binance TR, USDT sinyal -> _TRY emir).

Calistirma:
  cd /home/claude/work && PYTHONPATH=<stubs> python3 tests/scen_crypto.py

Notlar:
 - Proje dosyalarina dokunmaz. Calisma dizini gecici klasore alinir (data/, *.json yazimlari oraya gider).
 - Gercek live_stream.LiveTradeManager + gercek order_router kullanilir; yalniz agir/eksik bagimliliklar sahtelenir.
 - Her senaryo (ok, ayrinti) dondurur. ok=False -> BULGU (beklenen davranis saglanmadi).
"""
import os, sys, types, time, math, threading, tempfile, logging, datetime as _dt
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="scen_crypto_")
os.chdir(TMP)                                  # goreli yazimlar (data/, *.json) gecici klasore
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass"); os.environ.setdefault("passphrase", "test-pass")


def fake(name, **attrs):
    m = types.ModuleType(name); m.__dict__.update(attrs); sys.modules[name] = m; return m


# ----------------------------------------------------------------------------- sahte bagimliliklar
logging.disable(logging.CRITICAL)
fake("core.logger", logger=logging.getLogger("scen"))


class _DB:
    def get_store(self, k): return None
    def set_store(self, k, v): pass
    def get_all_trade_history(self): return []
    def insert_trade_history(self, t): pass
    def delete_all(self): pass


fake("core.database", db_manager=_DB())
fake("services.data_ingestion.tradingview_live_client",
     tradingview_live_client=NS(fetch_live_market_data=lambda: {}))
fake("services.engine.advanced_analytics",
     advanced_analytics_engine=NS(check_macro_correction_risk=lambda p: {}))
fake("services.engine.ha_manager", ha_manager=NS(is_leader=True))
EXP = NS(trade_history=[], record_completed_trade=lambda **k: None,
         evaluate_signal_against_memory=lambda **k: {"is_safe": True, "confidence_modifier": 0.0, "qty_multiplier": 1.0})
fake("services.engine.experience_memory_engine", experience_memory_engine=EXP)
fake("services.broker.alpaca_client", alpaca_client=NS(sync_open_positions=lambda: [],
                                                      get_bid_ask_spread=lambda s: None))


class FB:
    """Sahte Binance TR broker."""
    def __init__(self):
        self.calls = []; self.positions = []; self.delay = 0.0; self.prices = {}
        self.close_res = {"status": "success", "order_id": "C1"}
        self.bracket_res = {"status": "success", "order_id": "B1"}
        self.client = object(); self._l = threading.Lock()
    def n(self, kind): return sum(1 for c in self.calls if c[0] == kind)
    def get_open_positions(self): return list(self.positions)
    def close_position(self, sym):
        with self._l: self.calls.append(("close", sym))
        return dict(self.close_res)
    def place_bracket_order(self, sym, side, qty, tp, sl, limit_price=None):
        with self._l: self.calls.append(("bracket", sym, qty, tp, sl, limit_price))
        if self.delay: time.sleep(self.delay)
        return dict(self.bracket_res)
    def place_market_order(self, sym, side, qty, limit_price=None):
        self.calls.append(("market", sym, side, qty)); return {"status": "success", "order_id": "M1"}
    def update_bracket_orders(self, sym, take_profit_price=None, stop_loss_price=None):
        self.calls.append(("update", sym, stop_loss_price)); return {"status": "success"}
    def get_realtime_prices(self, syms): return dict(self.prices)
    def get_cash_balance(self): return 1e9
    def get_account_balance(self): return 1e9


STATE = NS(broker=FB())
fake("services.broker.factory", get_broker=lambda name="ALPACA", paper=None: STATE.broker)
fake("services.analyzer.agent", analyzer_agent=MagicMock())
fake("services.agent_consensus.council", council_engine=MagicMock())

from core.config import settings                         # noqa: E402
from schemas.webhook import WebhookSignal                # noqa: E402
import services.market_feed.live_stream as LS            # noqa: E402  (GERCEK)
import services.order_router as R                        # noqa: E402  (GERCEK)
from services.risk_engine.consecutive_loss_breaker import consecutive_loss_breaker as BRK  # noqa: E402
from services.risk_engine.asset_intelligence import asset_intelligence_engine as AIE      # noqa: E402
import services.broker.binance_bridge as BB              # noqa: E402

LTM = LS.live_trade_manager
R.random = NS(uniform=lambda a, b: 0.0)                  # TWAP rastgele bekleme suresini sifirla

# ----------------------------------------------------------------------------- zaman yamasi (TSI = UTC+3)
class FixedDT(_dt.datetime):
    _fixed = None
    @classmethod
    def now(cls, tz=None):
        b = cls._fixed
        return b if tz is None else b.astimezone(tz)


def at_trt(h, m=0):
    utc = _dt.datetime(2026, 10, 14, 0, 0, tzinfo=_dt.timezone.utc) + _dt.timedelta(hours=h - 3, minutes=m)
    FixedDT._fixed = utc; R.datetime = FixedDT


def sig(symbol, action="BUY", price=100.0, indicators=None, **kw):
    return WebhookSignal(symbol=symbol, action=action, passphrase="x", price=price,
                         timestamp_ms=int(time.time() * 1000), indicators=indicators or {}, **kw)


def reset(hour=12):
    settings.trading_mode = "PAPER"; settings.crypto_paper_budget = 2000.0
    settings.apply_risk_mode("NORMAL")
    LTM.positions.clear(); LTM.trade_history.clear(); LTM.cooldown_list.clear(); LTM.shadow_positions.clear()
    LTM.market_prices = {}; LTM.is_macro_standby = False; LTM.realized_pnl = 0.0
    R._freqtrade_cooldowns.clear()
    BRK.consecutive_losses = BRK.daily_losses = 0; BRK.pause_until = 0.0; BRK.pause_reason = ""
    BRK.symbol_losses = {}; BRK.symbol_blocks = {}
    BRK.last_reset_date = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")
    EXP.trade_history = []
    STATE.broker = FB()
    R.council_engine.convene = lambda s: {"approved": True, "mode": "DIRECTIONAL", "score": 80.0, "reason": ""}
    R.analyzer_agent.analyze_and_evaluate = lambda s: {
        "risk_assessment": {"passed_hard_rules": True, "adjusted_quantity": float(s.quantity or 1), "rejection_reasons": []},
        "skills_audit": {"overall_skill_score": 70}}
    at_trt(hour)


def reason(r): return str(r.get("reason", "")) + " " + str(r.get("message", ""))
def rejected(r, key=None): return r.get("status") == "rejected" and (key is None or key in reason(r))
def the_pos(sym=None):
    ps = [p for p in LTM.positions.values() if sym is None or p.symbol == sym]
    return ps[0] if ps else None
def set_price(sym, p, **extra):
    LTM.market_prices[sym] = {"price": p, "last_updated_ts": time.time(), "market": "CRYPTO", **extra}
def net_rr_of(pos, cost=0.40):
    tp = (pos.target_profit_price / pos.entry_price - 1) * 100; sl = (1 - pos.stop_loss_price / pos.entry_price) * 100
    return (tp - cost) / (sl + cost), tp, sl


SC = []
def scen(sid, title, sev):
    def deco(f): SC.append((sid, title, sev, f)); return f
    return deco


# ============================================================================ 1-4 ZAMAN KILIDI / KALKAN
@scen("S01", "Gece kilidi TSI 02-05: altcoin sinirlari (01:59 serbest, 02:00/04:59 kilit, 05:00 serbest)", "-")
def s01():
    res = {}
    for (h, m), exp in [((1, 59), False), ((2, 0), True), ((4, 59), True), ((5, 0), False)]:
        reset(); at_trt(h, m)
        r = R.process_order(sig("DOGEUSDT", price=0.2, indicators={"volume_ratio": 2.0, "atr_pct": 2.0}))
        res[f"{h:02d}:{m:02d}"] = (rejected(r, "NOCTURNAL"), exp)
    bad = {k: v for k, v in res.items() if v[0] != v[1]}
    return (not bad, f"sinir ihlali: {bad}" if bad else "tum sinirlar dogru")


@scen("S02", "Gece majorleri: BTC/ETH hacim<1.2 -> red; eksik hacim -> red; hacim 1.5 -> gece kilidi gecer", "-")
def s02():
    out = []
    reset(); at_trt(3); r = R.process_order(sig("BTCUSDT", price=100000, indicators={"volume_ratio": 1.0})); out.append(rejected(r, "NOCTURNAL_LOW_VOLUME"))
    reset(); at_trt(3); r = R.process_order(sig("ETHUSDT", price=3000)); out.append(rejected(r, "NOCTURNAL_LOW_VOLUME"))
    reset(); at_trt(3); r = R.process_order(sig("ETHUSDT", price=3000, indicators={"volume_ratio": 1.5, "atr_pct": 2.0})); out.append("NOCTURNAL" not in reason(r))
    return (all(out), f"{out}")


@scen("S03", "Gece kilidi: majör olup NIGHT_LOCK_MAJORS'da olmayan BTCUSD (is_major_crypto=True) hacim 2.0 ile", "DUSUK")
def s03():
    reset(); at_trt(3)
    r = R.process_order(sig("BTCUSD", price=100000, indicators={"volume_ratio": 2.0, "atr_pct": 2.0}))
    ok = not rejected(r, "NOCTURNAL_FLASH")
    return (ok, f"is_major_crypto('BTCUSD')={R.is_major_crypto('BTCUSD')} ama gece listesinde yok -> {r.get('reason')}")


@scen("S04", "Sabah kalkani 05-09: hacim 0.7 red, 0.8 gec, 09:00'da kalkan yok; eksik hacim gecer", "-")
def s04():
    out = []
    reset(); at_trt(6); out.append(rejected(R.process_order(sig("SOLUSDT", price=150, indicators={"volume_ratio": 0.7})), "ASIAN"))
    reset(); at_trt(6); out.append(not rejected(R.process_order(sig("SOLUSDT", price=150, indicators={"volume_ratio": 0.8})), "ASIAN"))
    reset(); at_trt(9); out.append(not rejected(R.process_order(sig("SOLUSDT", price=150, indicators={"volume_ratio": 0.3})), "ASIAN"))
    return (all(out), f"{out}")


# ============================================================================ 5-8 TAVAN / BUTCE
@scen("S05", "Majör tavan $250 / alt tavan $135 / oynak alt $100 (nominal, %1 slip+4hane yuvarlama toleransi)", "-")
def s05():
    out = {}
    for sym, price, atr, cap in [("BTCUSDT", 100000, 2.0, 250), ("SUIUSDT", 2.0, 2.0, 135), ("PEPEUSDT", 0.00001, 5.0, 100)]:
        reset(); r = R.process_order(sig(sym, price=price, indicators={"atr_pct": atr}))
        p = the_pos(sym); out[sym] = (round(p.nominal_value, 2) if p else r.get("reason"), cap)
    bad = {k: v for k, v in out.items() if not isinstance(v[0], float) or v[0] > v[1] * 1.03}
    return (not bad, f"{out}")


@scen("S06", "Butce sifir / negatif / bos: giris reddedilmeli, cokmemeli", "-")
def s06():
    out = []
    for b in (0.0, -1000.0, 5.0):
        reset(); settings.crypto_paper_budget = b
        r = R.process_order(sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0}))
        out.append((b, r.get("reason"), the_pos() is None))
    return (all(o[2] for o in out), f"{out}")


@scen("S07", "Portfoy kotasi: 4 kripto dolu -> 5. red (CORRELATION_LIMIT); kotada coin cikinca yeniden acilir", "-")
def s07():
    reset(); syms = [("BTCUSDT", 100000), ("ETHUSDT", 3000), ("ADAUSDT", 0.5), ("LINKUSDT", 15)]
    for s, p in syms: R.process_order(sig(s, price=p, indicators={"atr_pct": 2.0}))
    n = len(LTM.positions)
    r5 = R.process_order(sig("DOTUSDT", price=5, indicators={"atr_pct": 2.0}))
    return (n == 4 and rejected(r5, "CORRELATION_LIMIT"), f"acik={n}, 5.={r5.get('reason')}")


# ============================================================================ 9-12 CIFT SINYAL / FLOOD / YARIS
@scen("S08", "Cift sinyal (ardisik): ikinci BUY ayni sembol -> DUPLICATE_POSITION, tek broker emri", "-")
def s08():
    reset(); R.process_order(sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0}))
    r = R.process_order(sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0}))
    return (rejected(r, "DUPLICATE") and STATE.broker.n("bracket") == 1, f"{r.get('reason')} bracket={STATE.broker.n('bracket')}")


@scen("S09", "Flood: 300 BUY ayni sembol -> 1 pozisyon, 1 broker emri", "-")
def s09():
    reset(); t0 = time.time()
    for _ in range(300): R.process_order(sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0}))
    nfiles = len(os.listdir("data/reasoning_logs")) if os.path.isdir("data/reasoning_logs") else 0
    return (len(LTM.positions) == 1 and STATE.broker.n("bracket") == 1,
            f"poz={len(LTM.positions)} bracket={STATE.broker.n('bracket')} log={nfiles} sure={time.time()-t0:.1f}s")


@scen("S10", "Es zamanli cift sinyal (8 thread, council/broker gecikmeli): tek emir beklenir", "ORTA")
def s10():
    reset(); STATE.broker.delay = 0.05
    orig = R.council_engine.convene
    R.council_engine.convene = lambda s: (time.sleep(0.1), orig(s))[1]
    bar = threading.Barrier(8); res = []
    def w():
        bar.wait(); res.append(R.process_order(sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0})))
    ts = [threading.Thread(target=w) for _ in range(8)]
    [t.start() for t in ts]; [t.join() for t in ts]
    nb = STATE.broker.n("bracket"); npos = len([p for p in LTM.positions.values() if p.symbol == "BTCUSDT"])
    return (nb == 1 and npos == 1, f"broker emri={nb}, yerel BTCUSDT pozisyon={npos} (beklenen 1/1)")


@scen("S11", "Cikis sirasinda giris yarisi: BUY broker cagrisinda (PENDING_BROKER) iken SELL gelirse", "KRITIK")
def s11():
    reset(); STATE.broker.delay = 0.6; STATE.broker.close_res = {"status": "ignored", "message": "Satilacak bakiye yok."}
    box = {}
    t = threading.Thread(target=lambda: box.setdefault("buy", R.process_order(sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0}))))
    t.start(); time.sleep(0.25)
    st_mid = the_pos("BTCUSDT").status if the_pos("BTCUSDT") else None
    sell = R.process_order(sig("BTCUSDT", "SELL", price=100000))
    t.join()
    p = the_pos("BTCUSDT")
    ok = (p is None)
    return (ok, f"SELL anindaki durum={st_mid}, SELL.closed={sell.get('closed')}, nihai pozisyon={'ACIK '+p.status if p else 'yok'} (SELL kaybolmamali)")


@scen("S12", "Cikis flood'u: yerelde pozisyon yokken 30 SELL -> broker.close_position kac kez cagrildi", "ORTA")
def s12():
    reset(); STATE.broker.close_res = {"status": "ignored"}
    for _ in range(30): R.process_order(sig("BTCUSDT", "SELL", price=100000))
    n = STATE.broker.n("close")
    # ve broker'da kullanicinin manuel bakiyesi varsa:
    reset(); STATE.broker.close_res = {"status": "success", "order_id": "X"}
    r = R.process_order(sig("BTCUSDT", "SELL", price=100000))
    return (n <= 1 and not r.get("closed"), f"30 SELL -> broker kapatma cagrisi={n}; bot'un pozisyonu yokken SELL -> closed={r.get('closed')} ({r.get('message')[:60]})")


@scen("S13", "Cooldown: SELL sonrasi 10dk BUY red; alias (BTCTRY) ve loss-breaker sembol blogu atlatilir mi", "ORTA")
def s13():
    reset(); R.process_order(sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0}))
    R.process_order(sig("BTCUSDT", "SELL", price=100000))
    a = R.process_order(sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0}))
    b = R.process_order(sig("BTCTRY", price=4_000_000, indicators={"atr_pct": 2.0}))
    return (rejected(a, "COOLDOWN") and rejected(b, "COOLDOWN"), f"BTCUSDT: {a.get('reason')} | BTCTRY (ayni varlik): {b.get('status')}")


@scen("S14", "Ayni varlik alias'i: BTCUSDT acikken BTCTRY BUY -> DUPLICATE beklenir (ikisi de BTC_TRY'ye gider)", "ORTA")
def s14():
    reset(); R.process_order(sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0}))
    r = R.process_order(sig("BTCTRY", price=4_000_000, indicators={"atr_pct": 2.0}))
    fs = BB.BinanceBroker.__new__(BB.BinanceBroker)
    pair = (fs._format_symbol("BTCUSDT"), fs._format_symbol("BTCTRY"))
    return (rejected(r, "DUPLICATE"), f"pairler={pair}, 2. sinyal={r.get('status')}, acik pozisyon={sorted(p.symbol for p in LTM.positions.values())}")


# ============================================================================ 15-18 OLCEK / FIYAT
@scen("S15", "FOMO kalkani USDT/TRY: canli fiyat TRY olcegi (x40) gelince +%5 pompa gecer mi (ayni olcekte reddedilir)", "ORTA")
def s15():
    reset()
    bb = BB.BinanceBroker.__new__(BB.BinanceBroker); bb.is_paper = False
    bb.client = NS(get_symbol_ticker=lambda symbol: {"price": "4200000.0"}); bb.public_client = bb.client
    real_prices = bb.get_realtime_prices(["BTCUSDT"])
    STATE.broker.prices = real_prices
    r_try = R.process_order(sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0}))
    reset(); STATE.broker.prices = {"BTCUSDT": {"price": 105000.0}}
    r_same = R.process_order(sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0}))
    # TRY paritesi 40x -> +%5 pompa icin 4_200_000 (sinyal 100000*40=4_000_000 -> +5%)
    return (rejected(r_try, "FOMO"),
            f"bridge fiyat anahtarlari={list(real_prices)} fiyat={real_prices['BTCUSDT']['price']} | TRY olcekli +%5 -> {r_try.get('status')}/{r_try.get('reason')} | ayni olcek +%5 -> {r_same.get('reason')}")


@scen("S16", "TRY sinyal (BTCTRY 4.000.000): butce USD sayiliyor -> beklenen qty ~0.0025 BTC", "ORTA")
def s16():
    reset(); r = R.process_order(sig("BTCTRY", price=4_000_000, indicators={"atr_pct": 2.0}))
    p = the_pos("BTCTRY")
    if not p: return (False, f"pozisyon yok: {r.get('reason')}")
    return (abs(p.quantity - 0.0025) / 0.0025 < 0.2, f"qty={p.quantity} (beklenen ~0.0025 = $250/$100k), nominal={p.nominal_value} (gercek maliyet ~{p.quantity*4e6/40:.0f} USD)")


@scen("S17", "Cok kucuk fiyat (1e-8 / 1e-6 / 1e-5): TP/SL seviyeleri giris fiyatindan ayrisabiliyor mu", "ORTA")
def s17():
    out = {}
    for pr in (1e-8, 1e-6, 1e-5):
        reset(); R.process_order(sig("SHIBUSDT", price=pr, indicators={"atr_pct": 3.0}))
        p = the_pos("SHIBUSDT")
        if not p: out[pr] = "pozisyon yok"; continue
        out[pr] = (p.entry_price, p.target_profit_price, p.stop_loss_price)
    p8 = out[1e-8]
    bad = isinstance(p8, tuple) and (p8[2] >= p8[0] or p8[1] <= p8[0])
    p5 = out[1e-5]
    bad5 = isinstance(p5, tuple) and abs((p5[2] / p5[0] - 1) * 100 + 4.2) > 0.6
    return (not (bad or bad5), f"(entry,tp,sl): {out}")


@scen("S18", "Cok buyuk fiyat / qty yuvarlama: BTC 400.000 USDT, butce $12 -> qty 4 hane", "DUSUK")
def s18():
    reset(); settings.crypto_paper_budget = 40.0   # dar butce -> kucuk tahsis
    r = R.process_order(sig("BTCUSDT", price=400000, indicators={"atr_pct": 2.0}))
    p = the_pos("BTCUSDT")
    if not p: return (True, f"red: {r.get('reason')} (qty0 pozisyon acilmadi)")
    return (p.quantity > 0 and abs(p.nominal_value - 10) / 10 < 1.0, f"qty={p.quantity} nominal={p.nominal_value}")


@scen("S19", "qty=0 sinyal (model_construct) reddedilir; price=inf (sema gt=0 gecirir) pozisyon/emir uretmemeli", "ORTA")
def s19():
    reset()
    s0 = WebhookSignal.model_construct(**{**sig("BTCUSDT", price=100000).model_dump(), "quantity": 0.0})
    r0 = R.process_order(s0)
    reset(); r1 = R.process_order(sig("BTCUSDT", price=float("inf"), indicators={"atr_pct": 2.0}))
    p = the_pos("BTCUSDT"); calls = [c for c in STATE.broker.calls if c[0] == "bracket"]
    return (rejected(r0, None) and p is None,
            f"qty0={r0.get('reason')}; price=inf -> {r1.get('status')}, poz(qty,nominal)={(p.quantity, p.nominal_value) if p else None}, broker emri={calls}")


@scen("S20", "NaN gosterge: gece majörü volume_ratio=NaN gece kilidini gecmemeli", "ORTA")
def s20():
    reset(); at_trt(3)
    s = sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0}); s.indicators["volume_ratio"] = float("nan")
    r = R.process_order(s)
    return (rejected(r, "NOCTURNAL_LOW_VOLUME"), f"NaN hacimle gece majörü -> {r.get('status')}/{r.get('reason')}")


@scen("S21", "NaN atr_pct: oynak alt tavani $100 yerine $135'e kayar mi", "DUSUK")
def s21():
    reset(); s = sig("SUIUSDT", price=2.0, indicators={"atr_pct": 5.0}); s.indicators["atr_pct"] = float("nan"); s.indicators["volatility"] = 5.0
    R.process_order(s)
    p = the_pos("SUIUSDT")
    return (bool(p) and p.nominal_value <= 101, f"volatility=5.0 ama atr_pct=NaN -> nominal={p.nominal_value if p else None} (beklenen <=100)")


@scen("S22", "hard_rules NaN fail-open: raw_risk=NaN, volatility=NaN, volume_ratio=NaN", "ORTA")
def s22():
    from services.risk_engine.hard_rules import HardRuleEngine
    reset(); s = sig("BTCUSDT", price=100000, indicators={"volume_ratio": 1.0}); s.indicators["volume_ratio"] = float("nan")
    passed, why, rules, q = HardRuleEngine.evaluate_hard_rules(s, float("nan"), {"volatility": float("nan"), "volume_ratio": float("nan")}, {})
    return (not passed or q < s.quantity, f"passed={passed} qty={q} kurallar={rules}")


@scen("S23", "hard_rules qty yuvarlama: TV qty=0.00004 (BTC lot) -> adjusted_quantity 0.0 -> router olcek 0.1", "DUSUK")
def s23():
    from services.risk_engine.hard_rules import HardRuleEngine
    reset(); s = sig("BTCUSDT", price=100000, quantity=0.00004)
    passed, why, rules, q = HardRuleEngine.evaluate_hard_rules(s, 10.0, {"volatility": 1.0, "volume_ratio": 2.0}, {})
    scale = max(0.1, min((q / s.quantity) if s.quantity else 1.0, 1.25))
    return (scale > 0.9, f"dusuk risk, tam boyut beklenir; adjusted={q}, router risk_scale={scale}")


# ============================================================================ 24-27 TP/SL / R:R / MALIYET
@scen("S24", "Maliyet: TV TP<=maliyet (%0.3 / %0.4) -> NEGATIVE_EDGE; TP=%2,SL=%1.8 net RR<1 -> red", "-")
def s24():
    out = []
    for tp, sl in ((100300, 98000), (100400, 98000), (102000, 98200)):
        reset(); r = R.process_order(sig("BTCUSDT", price=100000, take_profit=tp, stop_loss=sl, indicators={"atr_pct": 2.0}))
        out.append(rejected(r, "NEGATIVE_EDGE"))
    return (all(out), f"{out}")


@scen("S25", "Gercek net R:R majörde crypto_min_rr(1.5)'e uyuyor mu (router dogrulamasi vs LTM nihai SL/TP)", "ORTA")
def s25():
    out = {}
    for sym, price in (("BTCUSDT", 100000), ("NEARUSDT", 2.5), ("DOGEUSDT", 0.2)):
        reset(); R.process_order(sig(sym, price=price, indicators={"atr_pct": 2.0}))
        p = the_pos(sym)
        if p: rr, tp, sl = net_rr_of(p); out[sym] = (round(rr, 2), round(tp, 2), round(sl, 2))
    bad = {k: v for k, v in out.items() if v[0] < settings.crypto_min_rr}
    return (not bad, f"(netRR,TP%,SL%) {out}  min_rr={settings.crypto_min_rr}")


@scen("S26", "Basa-bas stop net zarar: BE kilidi (giris+%0.2) tetiklenince komisyon sonrasi PnL<0 ve kayip sayaci", "DUSUK")
def s26():
    reset(); R.process_order(sig("NEARUSDT", price=2.5, indicators={"atr_pct": 2.0}))
    p = the_pos("NEARUSDT")
    sl_be = round(p.entry_price * 1.002, 8)
    set_price("NEARUSDT", sl_be)
    log = LTM.close_position(p.id, "CLOSED_SL")
    return (log["net_pnl"] >= 0, f"BE fiyatinda kapanis net_pnl={log['net_pnl']} komisyon={log['alpaca_commission']} breaker.consecutive={BRK.consecutive_losses}")


# ============================================================================ 28-30 NEAR +%2 KURALI
@scen("S27", "NEAR +%2 kurali: +%1.9'da BE aktif OLMAMALI, SL giris alti kalmali; +%2.1'de aktif", "-")
def s27():
    reset(); R.process_order(sig("NEARUSDT", price=2.50, indicators={"atr_pct": 1.0}))
    p = the_pos("NEARUSDT"); e = p.entry_price; sl0 = p.stop_loss_price
    set_price("NEARUSDT", e * 1.019); LTM._evaluate_open_positions()
    early = (p.break_even_activated, p.stop_loss_price >= e)
    set_price("NEARUSDT", e * 1.0215); LTM._evaluate_open_positions()
    return (early == (False, False) and p.break_even_activated, f"+1.9%: be={early[0]} sl>=entry={early[1]} | +2.15%: be={p.break_even_activated} sl={p.stop_loss_price} (entry {e}, sl0 {sl0})")


@scen("S28", "NEAR +%2: fiyat 1.00-9.99 araliginda BE tetik fiyati hic +%2'nin altina dusmemeli (2 hane yuvarlama)", "ORTA")
def s28():
    worst = (9e9, None)
    for i in range(100, 1000):
        e = i / 100
        pr = AIE.get_asset_profile("NEARUSDT", "CRYPTO", e, 0.0)
        pct = (pr.be_trigger_price / e - 1) * 100
        if pct < worst[0]: worst = (pct, e)
    # gercek akis ornegi
    reset(); R.process_order(sig("NEARUSDT", price=2.51, indicators={"atr_pct": 1.0}))
    p = the_pos("NEARUSDT"); e = p.entry_price
    set_price("NEARUSDT", p.break_even_trigger_price); LTM._evaluate_open_positions()
    tp = (p.break_even_trigger_price / e - 1) * 100
    return (worst[0] >= 2.0 and not (p.break_even_activated and tp < 2.0),
            f"min BE tetik=+%{worst[0]:.3f} (giris {worst[1]}); akis: giris {e} tetik {p.break_even_trigger_price} (+%{tp:.3f}) be_aktif={p.break_even_activated}")


@scen("S29", "Kripto +%2 tabani: dusuk fiyatli coin (1e-5) profilinde BE tetikleyici giris fiyatina esit olmamali", "ORTA")
def s29():
    bad = []
    for e in (1e-5, 2.3e-5, 1e-4, 3e-4):
        pr = AIE.get_asset_profile("PEPEUSDT", "CRYPTO", e, 0.0)
        pct = (pr.be_trigger_price / e - 1) * 100 if pr.be_trigger_price else None
        bad.append((e, pr.be_trigger_price, None if pct is None else round(pct, 2), pr.stop_loss_price, pr.safe_be_stop_price))
    ok = all(b[2] is not None and b[2] >= 1.9 for b in bad)
    return (ok, f"(giris, be_tetik, %, sl_fiyat, safe_be): {bad}")


# ============================================================================ 31-33 SENKRON / KAPANIS
@scen("S30", "Yeniden baslatma senkronu: yerel BTCUSDT + broker BTC_TRY -> ikinci (TRY olcekli) pozisyon uretilmemeli", "KRITIK")
def s30():
    reset(); R.process_order(sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0}))
    STATE.broker.positions = [{"symbol": "BTC_TRY", "qty": 0.0025, "free_qty": 0.0025, "locked_qty": 0.0,
                               "current_price": 4_000_000.0, "asset_class": "crypto", "broker": "BinanceTR"}]
    LTM.sync_with_broker()
    n = len([p for p in LTM.positions.values() if p.market == "CRYPTO"])
    zom = [p for p in LTM.positions.values() if p.symbol == "BTC_TRY"]
    r = R.process_order(sig("ETHUSDT", price=3000, indicators={"atr_pct": 2.0}))
    return (n == 1, f"kripto poz={n}; zombi nominal={zom[0].nominal_value if zom else None} (USD sayiliyor) ; sonraki ETH BUY -> {r.get('reason')}")


@scen("S31", "Broker kapatma hatasi: close_position {'status':'error'} iken yerel pozisyon KAPANMAMALI", "KRITIK")
def s31():
    reset(); R.process_order(sig("ETHUSDT", price=3000, indicators={"atr_pct": 2.0}))
    p = the_pos("ETHUSDT"); STATE.broker.close_res = {"status": "error", "message": "timeout"}
    set_price("ETHUSDT", 3000.0)
    out = LTM.close_position(p.id, "CLOSED_SL")
    return (out is None and p.status == "OPEN", f"close donusu={'trade_log' if out else None}, yerel durum={p.status} (borsada coin duruyor)")


@scen("S32", "Bridge BTC kapatma: base_asset 'BTC' cikmali (replace('BTC','') bug'i); gercekci bakiye: yalniz dogru varlik adinda bakiye var", "KRITIK")
def s32():
    seen = []; bal = {"BTC": "0.0025", "ETH": "0.1", "WBTC": "0.01"}
    c = BB.BinanceTRClient("k", "s")
    c.get_open_orders = lambda symbol: []
    c.get_asset_balance = lambda asset: (seen.append(asset), {"asset": asset, "free": bal.get(asset, "0"), "locked": "0"})[1]
    c.get_symbol_info = lambda s: {"filters": [{"filterType": "LOT_SIZE", "stepSize": "0.00001"}]}
    c.create_order = lambda **k: {"orderId": 7}
    bb = BB.BinanceBroker.__new__(BB.BinanceBroker); bb.client = c; bb.public_client = c; bb.is_paper = False
    res = {}
    for s in ("BTCUSDT", "ETHUSDT", "WBTCUSDT"):
        seen.clear(); r = bb.close_position(s); res[s] = (list(seen), r.get("status"))
    return (res["BTCUSDT"][1] == "success", f"(sorgulanan varlik, sonuc): {res}")


@scen("S33", "Bridge: TR istemcisinde create_oco_order yok -> donanimsal stop hic kurulmuyor ve yanit bunu bildirmiyor", "ORTA")
def s33():
    BB.Client = NS(SIDE_BUY="BUY", SIDE_SELL="SELL", ORDER_TYPE_MARKET="MARKET")
    c = BB.BinanceTRClient("k", "s")
    c.get_symbol_info = lambda s: {"filters": [{"filterType": "LOT_SIZE", "stepSize": "0.00001"}, {"filterType": "PRICE_FILTER", "tickSize": "0.01"}]}
    c.create_order = lambda **k: {"orderId": 1, "status": "FILLED"}
    c.get_symbol_ticker = lambda symbol: {"price": "4000000.0"}
    bb = BB.BinanceBroker.__new__(BB.BinanceBroker); bb.client = c; bb.public_client = c; bb.is_paper = False
    r = bb.place_bracket_order("BTCUSDT", "BUY", 0.0025, 106500.0, 95000.0, limit_price=100000.0)
    # update yolu: acik emir yok -> varlik adi 'BTC_TRY' ile bakiye sorgulanir
    seen = []; c.get_open_orders = lambda symbol: []
    c.get_asset_balance = lambda asset: (seen.append(asset), {"free": "0.0025"})[1]
    u = bb.update_bracket_orders("BTCUSDT", take_profit_price=1.0, stop_loss_price=1.0)
    return (hasattr(c, "create_oco_order") and "oco" in str(r).lower(),
            f"has_oco={hasattr(c,'create_oco_order')} bracket={r.get('status')} (korumali/korumasiz isareti yok); update -> {u.get('status')}:{str(u.get('message'))[:50]} bakiye_asset={seen}")


@scen("S34", "Bridge: OCO reddi (istisna) sessiz -> router basari gorur", "ORTA")
def s34():
    BB.Client = NS(SIDE_BUY="BUY", SIDE_SELL="SELL", ORDER_TYPE_MARKET="MARKET")
    class C:
        def get_symbol_info(s, sym): return {"filters": [{"filterType": "LOT_SIZE", "stepSize": "0.00001"}, {"filterType": "PRICE_FILTER", "tickSize": "0.01"}]}
        def create_order(s, **k): return {"orderId": 1, "status": "FILLED"}
        def get_symbol_ticker(s, symbol): return {"price": "4000000.0"}
        def create_oco_order(s, **k): raise RuntimeError("OCO rejected: PRICE_FILTER")
    bb = BB.BinanceBroker.__new__(BB.BinanceBroker); bb.client = C(); bb.public_client = bb.client; bb.is_paper = False
    r = bb.place_bracket_order("BTCUSDT", "BUY", 0.0025, 106500.0, 95000.0, limit_price=100000.0)
    return ("protected" in r or "oco" in str(r).lower()), f"OCO reddi sonrasi donus={ {k: v for k, v in r.items() if k != 'details'} }"


@scen("S35", "Kismi dolum: broker PARTIALLY_FILLED (%40) -> yerel qty gerceklesene indirilmeli", "ORTA")
def s35():
    reset(); STATE.broker.bracket_res = {"status": "success", "order_id": "B1", "details": {"status": "PARTIALLY_FILLED", "executedQty": "0.001"}}
    R.process_order(sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0}))
    p = the_pos("BTCUSDT")
    return (bool(p) and p.quantity <= 0.0011, f"yerel qty={p.quantity if p else None}, broker gerceklesen=0.001")


@scen("S36", "Bridge float modulo: qty - (qty % step) tam katlarda bir adim kaybediyor mu", "DUSUK")
def s36():
    bad = []
    for q, st in ((0.3, 0.1), (0.0003, 0.00001), (0.0007, 0.00001), (0.0025, 0.00001), (1.1, 0.1), (0.003, 0.001)):
        prec = int(round(-math.log(st, 10), 0)); f = round(q - (q % st), prec)
        if abs(f - q) > st / 2: bad.append((q, st, f))
    return (not bad, f"adim kaybi: {bad}")


# ============================================================================ 37-40 KESICILER / OLU KOD
@scen("S37", "Ardisik zarar kesici: 3 zarar -> 15dk global duraklama (BUY red, SELL serbest); 2 zarar/sembol -> blok", "-")
def s37():
    reset()
    for _ in range(3): BRK.record_trade_result("SOLUSDT", -1.0)
    a = R.process_order(sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0}))
    x = R.process_order(sig("BTCUSDT", "SELL", price=100000))
    reset()
    BRK.record_trade_result("DOGEUSDT", -1.0); BRK.record_trade_result("DOGEUSDT", -1.0)
    b = R.process_order(sig("DOGEUSDT", price=0.2, indicators={"atr_pct": 2.0}))
    c = R.process_order(sig("DOGETRY", price=8.0, indicators={"atr_pct": 2.0}))
    return (rejected(a, "LOSS_BREAKER") and x.get("status") == "success" and rejected(b, "LOSS_BREAKER") and rejected(c, "LOSS_BREAKER"),
            f"global={a.get('reason','')[:30]} exit={x.get('status')} sembol={b.get('reason','')[:30]} alias(DOGETRY)={c.get('status')}")


@scen("S38", "Gunluk 5 zarar -> 2 saat duraklama + SNIPER; kapanista otomatik geri donus yok", "DUSUK")
def s38():
    reset()
    for i in range(5): BRK.record_trade_result(f"C{i}USDT", -1.0)
    paused, why = BRK.is_trading_paused()
    return (paused and settings.current_risk_mode == "SNIPER", f"paused={paused} mod={settings.current_risk_mode} pause_kalan={int((BRK.pause_until-time.time())/60)}dk")


@scen("S39", "Zaman-stop / hacim-cekilmesi: opened_at ISO oldugu icin strptime patlar -> 7 saat yatay pozisyon", "DUSUK")
def s39():
    reset(); R.process_order(sig("SOLUSDT", price=150, indicators={"atr_pct": 2.0}))
    p = the_pos("SOLUSDT")
    p.opened_at = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=7)).isoformat()
    set_price("SOLUSDT", p.entry_price); LTM._evaluate_open_positions()
    try:
        _dt.datetime.strptime(p.opened_at, "%Y-%m-%d %H:%M:%S"); fmt = "ok"
    except ValueError as e: fmt = "ValueError"
    return (False if p.status == "OPEN" and fmt == "ValueError" else True,
            f"mod=PAPER(kripto gercek emir), 7sa yatay -> durum={p.status}; opened_at strptime={fmt} => kod OLU (duzeltilirse PAPER modda gercek kripto zaman-stop ile kesilir)")


@scen("S40", "Kismi kar: qty=0.0001 BTC (~$10) TP vurunca kismi alinmadan TP +%50'ye tasinir mi", "DUSUK")
def s40():
    reset(); R.process_order(sig("BTCUSDT", price=100000, indicators={"atr_pct": 2.0}))
    p = the_pos("BTCUSDT"); p.quantity = 0.0001; p.nominal_value = 10.0
    set_price("BTCUSDT", p.target_profit_price * 1.001); LTM._evaluate_open_positions()
    moved = p.target_profit_price > p.entry_price * 1.4
    return (not (moved and not p.partial_profit_taken), f"partial_alindi={p.partial_profit_taken} hedef_tasindi_+50%={moved} kilit_takili={getattr(p,'_is_partial_locked',None)}")


@scen("S41", "Dinamik ATR TP/SL: uc/NaN/negatif/sifir girdilerde SL in [1.8,2.5], TP>=1.5*SL", "-")
def s41():
    from services.risk_engine.dynamic_sl_tp import calculate_atr_based_tp_sl as f
    bad = []
    for atr in (0.0, -3.0, float("nan"), 0.01, 2.5, 50.0, 1e9):
        for reg in ("SIDEWAYS", "BEAR"):
            tp, sl = f(entry_price=100.0, atr_pct=atr, is_crypto=True, risk_mode="NORMAL", regime=reg, symbol="X")
            if not (1.8 <= sl <= 2.5) or tp < sl * 1.3 or math.isnan(tp): bad.append((atr, reg, tp, sl))
    return (not bad, f"ihlal: {bad}")


@scen("S42", "Pahali parite (BTCTRY 9.000.000): qty round(,4) -> 0 olur; sifir miktarli pozisyon + broker'a farkli miktar", "DUSUK")
def s42():
    reset(); R.process_order(sig("BTCTRY", price=9_000_000, indicators={"atr_pct": 2.0}))
    p = the_pos("BTCTRY"); calls = [c for c in STATE.broker.calls if c[0] == "bracket"]
    return (bool(p) is False or p.quantity > 0, f"yerel qty={p.quantity if p else None} nominal={p.nominal_value if p else None} broker qty={calls[0][2] if calls else None}")


def main():
    nb = 0
    for sid, title, sev, fn in SC:
        try:
            ok, detail = fn()
            tag = "PASS " if ok else "BULGU"
            if not ok: nb += 1
        except Exception as e:
            import traceback
            ok, detail, tag = False, f"{type(e).__name__}: {e} | {traceback.format_exc().splitlines()[-3].strip()}", "COKTU"
            nb += 1
        print(f"[{tag}] {sid} ({sev}) {title}\n        -> {detail}")
    print(f"\nTOPLAM {len(SC)} senaryo, {nb} bulgu/cokme")
    return 1 if nb else 0


if __name__ == "__main__":
    sys.exit(main())
