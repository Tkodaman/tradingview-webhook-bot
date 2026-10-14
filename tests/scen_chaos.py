"""Kaos komitesi senaryoları (yalnızca okur; proje dosyalarını değiştirmez). Çalıştırma: python3 tests/scen_chaos.py
Her senaryo BULGU(=hata var) / OK basar; çıkış kodu her zaman 0."""
import os, sys, types, time, json, asyncio, tempfile, logging, ast, re
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass"); os.environ.setdefault("passphrase", "test-pass")

def fake(name, **attrs):
    m = types.ModuleType(name); m.__dict__.update(attrs); sys.modules[name] = m; return m

RES = []
def report(name, finding, detail=""):
    RES.append((name, finding)); print(f"[{'BULGU' if finding else 'OK   '}] {name} {detail}")

fake("core.logger", logger=logging.getLogger("chaos"))

# ---------- A: import çözülebilirliği (statik) ----------
def exists(m):
    p = os.path.join(ROOT, *m.split("."))
    return os.path.isfile(p + ".py") or os.path.isdir(p)
missing_top = {}
for d, _, fs in os.walk(ROOT):
    if "__pycache__" in d or os.sep + "tests" in d: continue
    for f in fs:
        if not f.endswith(".py"): continue
        path = os.path.join(d, f)
        tree = ast.parse(open(path, encoding="utf-8").read())
        for n in tree.body:  # yalnızca modül düzeyi, korumasız
            if isinstance(n, ast.ImportFrom) and n.level == 0 and n.module and \
               n.module.split(".")[0] in ("core", "services", "routers", "schemas", "utils") and not exists(n.module):
                missing_top.setdefault(n.module, []).append(os.path.relpath(path, ROOT))
report("A1 modül-düzeyi çözülemeyen import", bool(missing_top), f"({len(missing_top)} modül) " + ", ".join(sorted(missing_top)[:6]) + " ...")

# ---------- B: şema garip girdiler ----------
from schemas.webhook import WebhookSignal
from pydantic import ValidationError
def tryv(**kw):
    base = dict(symbol="AAPL", action="BUY", price=10.0, timestamp_ms=int(time.time()*1000))
    base.update(kw)
    try: return WebhookSignal(**base), None
    except ValidationError as e: return None, "422"
    except Exception as e: return None, f"500:{type(e).__name__}"
for label, kw in [("timestamp=inf", dict(timestamp_ms=float("inf"))), ("timestamp=nan", dict(timestamp_ms=float("nan"))),
                  ("timestamp='inf'", dict(timestamp_ms="inf")), ("timestamp=1e30", dict(timestamp_ms=1e30))]:
    s, err = tryv(**kw)
    report(f"B1 {label} -> 422 beklenir (500 olmamalı)", bool(err and err.startswith("500")), f"sonuç={err or 'kabul'}")
for label, kw in [("price=inf", dict(price=float("inf"))), ("quantity=inf", dict(quantity=float("inf"))),
                  ("price=nan", dict(price=float("nan"))), ("quantity=nan", dict(quantity=float("nan")))]:
    s, err = tryv(**kw)
    report(f"B2 {label} reddedilmeli", s is not None, f"sonuç={err or 'KABUL EDİLDİ'}")
s, err = tryv(action="CLOSE", price=0)
report("B3 CLOSE + price=0 (çıkış 422 ile kaybolur)", err == "422", f"sonuç={err}")
s, err = tryv(stop_loss=999.0, take_profit=1.0)
report("B4 BUY: SL>fiyat, TP<fiyat doğrulanmıyor", s is not None, "")
s, err = tryv(symbol="BTC"); report("B5 sembol 'BTC' normalleşir", False, f"-> {s.symbol if s else err}")

# ---------- C: webhook_router akışı (sahte fastapi) ----------
class HTTPException(Exception):
    def __init__(self, status_code, detail=""): self.status_code, self.detail = status_code, detail
class JSONResponse:
    def __init__(self, status_code=200, content=None): self.status_code, self.content = status_code, content
class APIRouter:
    def get(self, *a, **k): return lambda f: f
    def post(self, *a, **k): return lambda f: f
fake("fastapi", APIRouter=APIRouter, Depends=lambda x=None: x, Request=object, HTTPException=HTTPException,
     status=NS(HTTP_406_NOT_ACCEPTABLE=406, HTTP_429_TOO_MANY_REQUESTS=429, HTTP_202_ACCEPTED=202))
fake("fastapi.responses", JSONResponse=JSONResponse)
calls = []
fake("services.order_router", process_order=lambda s: (calls.append(s.symbol), {"status": "success"})[1])
aclient = NS(get_bid_ask_spread=lambda s: None)
fake("services.broker.alpaca_client", alpaca_client=aclient)
ltm = NS(is_paused=False, pause_reason="", positions={})
fake("services.market_feed.live_stream", live_trade_manager=ltm)
import core.config as cfg
cfg.settings.passphrase = "p"; cfg.settings.webhook_security_token = ""
import routers.webhook_router as W
req = NS(client=NS(host="127.0.0.1"), headers={})
def call(sig):
    try: return asyncio.run(W.webhook_receiver(sig, req))
    except HTTPException as e: return {"http": e.status_code}
def mk(symbol, action, **kw):
    return WebhookSignal(symbol=symbol, action=action, passphrase="p", price=10.0, timestamp_ms=int(time.time()*1000), **kw)
W.processed_signals.clear(); calls.clear()
r = call(mk("THYAO.IS", "BUY"))
report("C1 BIST BUY spread kapısında WAIT'e takılır (process_order'daki BIST simülasyon yolu erişilemez)",
       isinstance(r, JSONResponse) and r.status_code == 202 and "THYAO.IS" not in calls, f"yanıt={getattr(r,'content',r)}")
W.processed_signals.clear(); calls.clear()
r = call(mk("AAPL", "BUY")); report("C2 hisse BUY quote yok -> WAIT (tasarım gereği)", False, "")
# flood: aynı sinyalin 3 tekrar teslimi (TradingView/proxy retry) sembolü 5 dk kilitler mi?
W.processed_signals.clear(); W.signal_flood_tracker.clear(); calls.clear()
aclient.get_bid_ask_spread = lambda s: 0.01
ts = int(time.time()*1000)
outs = [call(WebhookSignal(symbol="AAPL", action="BUY", passphrase="p", price=10.0, timestamp_ms=ts)) for _ in range(3)]
nxt = call(WebhookSignal(symbol="AAPL", action="BUY", passphrase="p", price=10.0, timestamp_ms=ts + 5000))
report("C3 aynı sinyalin 3 kopyası (idempotency'den ÖNCE sayılır) sonraki meşru girişi 429 ile kilitler",
       isinstance(nxt, JSONResponse) and nxt.status_code == 429, f"4. (yeni) giriş={getattr(nxt,'status_code',nxt)}")
# exit paused/flood altında geçmeli
ltm.is_paused = True; W.processed_signals.clear()
r = call(mk("AAPL", "CLOSE")); report("C4 koruma modunda CLOSE geçer", r != {"status": "success"}, f"{r}")
ltm.is_paused = False
# spread kapısı event loop'u bloklar mı? (statik)
src = open(os.path.join(ROOT, "routers", "webhook_router.py"), encoding="utf-8").read()
report("C5 alpaca_client.get_bid_ask_spread (senkron requests) async handler içinde doğrudan çağrılıyor",
       bool(re.search(r"spread_pct\s*=\s*alpaca_client\.get_bid_ask_spread", src)) and "to_thread(alpaca_client" not in src)

# ---------- D: paper/live & sınıflandırma çelişkileri ----------
from core.markets import classify_market
def live_stream_open_position_market(sym):  # live_stream.py ~996-1002 mantığının kopyası (market_prices boş)
    sym = sym.upper()
    if sym.endswith("USD") and sym != "USD": sym += "T"
    market = "NASDAQ"
    if sym.endswith("USDT") or sym.endswith("USD"): market = "CRYPTO"
    return market
for s in ("BTCTRY", "ETHTRY", "THYAO.IS", "GBTC", "BTC", "ETHUSD"):
    a, b = classify_market(s), live_stream_open_position_market(s)
    report(f"D1 sınıf tutarlılığı {s}: markets={a} / open_position={b}", a != b and s != "THYAO.IS")
ls_src = open(os.path.join(ROOT, "services", "market_feed", "live_stream.py"), encoding="utf-8").read()
report("D2 live_stream 'BTC' in sym kripto sezgisi (GBTC -> kripto bütçesi/yol)", '"BTC" in sym_upper' in ls_src or '"BTC" in sym.upper()' in ls_src)
ar_src = open(os.path.join(ROOT, "services", "engine", "auto_runner.py"), encoding="utf-8").read()
report("D3 auto_runner sabit 8000.0 bütçe (settings.stock_budget_usd ile çelişir)", "active_budget_limit = 8000.0" in ar_src)
report("D4 auto_runner NASDAQ kotası sabit 12/14 (settings.quota_nasdaq=4)", "else 12" in ar_src and "current_max = 14" in ar_src)
report("D5 auto_runner 'global_max_pos = 10' / crypto_max_positions=6 vs quota_crypto=4",
       "global_max_pos    = 10" in ar_src and 'getattr(settings, "crypto_max_positions", 6)' in ar_src)
report("D6 time-stop yalnızca trading_mode=='PAPER' (crypto_live_override ile gerçek kripto da kesilir; SIMULATION'da hiç)",
       'settings.trading_mode == "PAPER" or pos.status == "SHADOW_OPEN"' in ls_src)
fake("dotenv", load_dotenv=lambda *a, **k: None)
cfg.settings.trading_mode = "live"   # .env'de küçük harf
report("D7 trading_mode='live': is_paper=False ama order_router 'not in (LIVE,PAPER)' -> hata (pozisyon açıldıktan sonra)",
       (not cfg.settings.is_paper) and (cfg.settings.trading_mode not in ("LIVE", "PAPER")),
       f"is_paper={cfg.settings.is_paper}")
cfg.settings.trading_mode = "PAPER"
rec = open(os.path.join(ROOT, "services", "engine", "state_reconciler.py"), encoding="utf-8").read()
report("D8 state_reconciler tüm yerel OPEN pozisyonları (kripto/BIST dahil) yalnızca Alpaca ile karşılaştırır -> kalıcı sahte DESYNC/pause",
       "if pos.status == \"OPEN\"" in rec and "market" not in rec.split("local_open_positions = set()")[1].split("desync_reasons")[0])

# ---------- E: state dosyaları ----------
def in_tmp(fn):
    old = os.getcwd(); d = tempfile.mkdtemp(); os.chdir(d)
    try: return fn(d)
    finally: os.chdir(old)
def breaker_case(content):
    def f(d):
        if content is not None: open("consecutive_loss_state.json", "w").write(content)
        for m in [k for k in sys.modules if k.endswith("consecutive_loss_breaker")]: del sys.modules[m]
        import importlib
        mod = importlib.import_module("services.risk_engine.consecutive_loss_breaker")
        try:
            b = mod.ConsecutiveLossBreaker(); r = b.is_trading_paused("AAPL"); b.record_trade_result("AAPL", -1.0); return "ok"
        except Exception as e: return f"{type(e).__name__}"
    return in_tmp(f)
for label, c in [("eksik", None), ("bozuk json", "{oops"), ("boş", ""), ("tip hatalı pause_until", '{"pause_until":"x","last_reset_date":"2999-01-01"}'),
                 ("liste", "[]"), ("symbol_blocks=liste", '{"symbol_blocks":[1],"last_reset_date":"2999-01-01"}')]:
    r = breaker_case(c); report(f"E1 loss-breaker state {label}", r != "ok", f"-> {r}")
def cfg_case(content):
    def f(d):
        open("trading_mode_state.json", "w").write(content)
        s = cfg.Settings(); s.trading_mode = "PAPER"; s.load_persisted_trading_mode(); return s.trading_mode
    return in_tmp(f)
report("E2 trading_mode_state.json bozuk -> .env/varsayılan (sessiz)", cfg_case("{x") != "PAPER", f"-> {cfg_case('{x')}")
report("E3 state dosyası LIVE -> .env'i ezer (beklenen tasarım)", False, f"-> {cfg_case('{\"trading_mode\":\"LIVE\"}')}")
# database.get_store hata -> {} -> load_state boş başlar -> save_state üzerine yazar
def db_case(d):
    import importlib, sqlite3
    for m in [k for k in sys.modules if k == "core.database"]: del sys.modules[m]
    try:
        db = importlib.import_module("core.database").DatabaseManager()
    except Exception as e: return f"import-hata:{type(e).__name__}"
    c = sqlite3.connect("bot_database.db", isolation_level=None)
    c.execute("INSERT OR REPLACE INTO store(key,value) VALUES('wallet_state','{bozuk')")
    db._store_cache.clear()
    return db.get_store("wallet_state")
r = in_tmp(db_case)
report("E4 database.get_store bozuk kayıt/okuma hatasında {} döner (eksik kayıttan ayırt edilemez) -> positions boş başlar, sonraki save_state üzerine yazar",
       r == {}, f"-> {r!r}")
ls_load = ls_src.split("def load_state")[1].split("def save_auto_trade_flag")[0]
report("E5 load_state: tek bozuk pozisyon dict'i (ActivePosition(**p)) döngüyü keser, kalan pozisyonlar yüklenmez",
       "for pid, pdict in pos_data.items()" in ls_load and "try" not in ls_load.split("for pid, pdict")[1].split("self.trade_history")[0])

# ---------- F: thread güvenliği ----------
class MutDict(dict):
    def values(self):
        for i, v in enumerate(list(super().values())):
            if i == 0: self["NEW"] = NS(status="OPEN", market="NASDAQ", symbol="ZZ")  # başka thread araya girdi
            yield v
import dis
rsrc = open(os.path.join(ROOT, "services", "order_router.py"), encoding="utf-8").read()
report("F1 live_trade_manager / order_router'da Lock yok; process_order 3 yerden (webhook, queue worker, auto_runner) to_thread ile eşzamanlı",
       "Lock(" not in rsrc and "Lock(" not in ls_src)
report("F2 kota kontrolü try/except Exception ile fail-open (RuntimeError 'dict changed size' -> kota atlanır, giriş devam)",
       "except Exception as quota_err:" in rsrc and "return" not in rsrc.split("except Exception as quota_err:")[1].split("\n")[1])
report("F3 save_state/dict comprehension .items() ve for .items() (live_stream ~1405) list() kopyası olmadan", "for pid, p in self.positions.items():" in ls_src)
report("F4 except: pass ile yutulan kritik: consecutive_loss_breaker.record_trade_result (live_stream close_position)",
       re.search(r"record_trade_result\(pos\.symbol, net_pnl\)\n\s*except Exception as clb_e:\n\s*pass", ls_src) is not None)
report("F5 RiskEngine (hopium/derin zarar kes) import hatası sessiz: services.engine.ml_wick_detector yok",
       not exists("services.engine.ml_wick_detector") and "except Exception as e:\n                    pass" in ls_src)
db_src = open(os.path.join(ROOT, "core", "database.py"), encoding="utf-8").read()
report("F6 database.set_store hatayı sessizce yutar (wallet_state kaydı başarısız olsa bile haber yok)",
       re.search(r"conn\.commit\(\)\n\s*except Exception:\n\s*pass", db_src) is not None)

print("\nÖZET: BULGU =", sum(1 for _, f in RES if f), "/", len(RES))
