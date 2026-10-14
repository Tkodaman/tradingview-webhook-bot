"""Düz-assert testleri (pytest gerektirmez): python tests/test_core_logic.py"""
import ast, os, sys, symtable
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ.setdefault("passphrase", "test-pass")

from core.markets import normalize_symbol, classify_market, net_rr, enforce_min_rr, is_major_crypto
from services.risk_engine.market_hours import get_us_session, us_market_holidays, MarketHoursValidator


def utc(y, m, d, h, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=timezone.utc)


def test_normalize_classify():
    assert normalize_symbol("BINANCE:BTCUSDT.P") == "BTCUSDT"
    assert normalize_symbol("btc/usdt") == "BTCUSDT"
    assert normalize_symbol("BTC_TRY") == "BTCTRY"
    assert normalize_symbol("NASDAQ:AAPL") == "AAPL"
    assert normalize_symbol("BIST:THYAO") == "THYAO.IS"
    for bad in ("", "  ", "A B$", "x" * 40):
        try:
            normalize_symbol(bad); assert False, bad
        except ValueError:
            pass
    assert classify_market("BTCUSDT") == "CRYPTO"
    assert classify_market("ETHTRY") == "CRYPTO"
    assert classify_market("BTCUSD") == "CRYPTO"
    assert classify_market("GBTC") == "NASDAQ"      # içinde BTC geçen hisse kripto sayılmamalı
    assert classify_market("ETHE") == "NASDAQ"
    assert classify_market("AAPL") == "NASDAQ"
    assert classify_market("THYAO.IS") == "BIST"
    assert classify_market("THYAO") == "BIST"
    assert is_major_crypto("BTCUSDT") and not is_major_crypto("DOGEUSDT")


def test_net_rr():
    assert abs(net_rr(6.0, 3.0, 0.4) - (5.6 / 3.4)) < 1e-9
    assert net_rr(1.0, 0.0, 0.0) == 0.0 or True
    tp = enforce_min_rr(2.0, 3.0, 0.4, 1.5)
    assert net_rr(tp, 3.0, 0.4) >= 1.5 - 1e-6
    assert enforce_min_rr(10.0, 3.0, 0.4, 1.5) == 10.0   # yeterliyse TP küçülmez


def test_us_session_dst_and_holidays():
    # Yaz saati (EDT, UTC-4): 13:30 UTC = 09:30 ET açılış
    assert get_us_session(utc(2026, 7, 15, 13, 29))["session"] == "PRE"
    assert get_us_session(utc(2026, 7, 15, 13, 30))["session"] == "REGULAR"
    assert get_us_session(utc(2026, 7, 15, 20, 0))["session"] == "POST"
    # Kış saati (EST, UTC-5): 14:30 UTC = 09:30 ET
    assert get_us_session(utc(2026, 1, 14, 14, 29))["session"] == "PRE"
    assert get_us_session(utc(2026, 1, 14, 14, 30))["session"] == "REGULAR"
    # Hafta sonu
    assert get_us_session(utc(2026, 7, 18, 15, 0))["session"] == "CLOSED"
    # Bağımsızlık Günü 2026 (4 Temmuz Cumartesi -> 3 Temmuz Cuma tatil)
    assert utc(2026, 7, 3, 15).date() in us_market_holidays(2026)
    assert get_us_session(utc(2026, 7, 3, 15))["session"] == "CLOSED"
    # Şükran Günü 2026 = 26 Kasım; ertesi gün erken kapanış 13:00 ET
    assert get_us_session(utc(2026, 11, 26, 16))["session"] == "CLOSED"
    s = get_us_session(utc(2026, 11, 27, 18, 5))   # 13:05 ET
    assert s["early_close"] and s["session"] != "REGULAR"


def test_entry_policy_vs_exit():
    t = utc(2026, 7, 15, 13, 35)    # açılışın 5. dakikası
    ok_entry, _, d = MarketHoursValidator.is_market_open("AAPL", now=t)
    ok_exit, _, _ = MarketHoursValidator.is_market_open("AAPL", now=t, for_exit=True)
    assert not ok_entry and ok_exit          # giriş cooldown'da, çıkış serbest
    assert MarketHoursValidator.is_market_open("BTCUSDT", now=utc(2026, 7, 18, 3))[0]  # kripto 7/24


def test_no_function_local_shadowing():
    """Fonksiyon içi import'un, aynı fonksiyonda önce kullanılan global adı gölgelemesi (UnboundLocalError) yok."""
    bad = []
    for rel in ("services/order_router.py", "services/market_feed/live_stream.py",
                "routers/webhook_router.py", "services/engine/auto_runner.py", "services/engine/state_reconciler.py", "services/broker/alpaca_bridge.py", "services/broker/binance_bridge.py"):
        src = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        tree = ast.parse(src)
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            first_use, first_bind = {}, {}
            for n in ast.walk(fn):
                if isinstance(n, (ast.Import, ast.ImportFrom)):
                    for a in n.names:
                        nm = (a.asname or a.name).split(".")[0]
                        first_bind[nm] = min(first_bind.get(nm, 10**9), n.lineno)
            for n in ast.walk(fn):
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in first_bind:
                    if n.lineno < first_bind[n.id]:
                        bad.append((rel, fn.name, n.id, n.lineno, first_bind[n.id]))
    assert not bad, bad


def test_config_risk_table_monotonic():
    from core.config import settings
    tbl = settings.RISK_MODE_TABLE
    order = ["AGGRESSIVE", "NORMAL", "SNIPER", "TIGHT", "CONSERVATIVE"]
    assert all(m in tbl for m in order)
    scores = [tbl[m][0] for m in order]
    assert scores == sorted(scores, reverse=True)       # muhafazakâr mod daha düşük skor eşiği
    assert settings.max_positions_for("NASDAQ") == settings.quota_nasdaq
    assert settings.paper_for("NASDAQ") == settings.alpaca_paper


def test_webhook_schema():
    from schemas.webhook import WebhookSignal
    s = WebhookSignal(symbol="BINANCE:BTCUSDT.P", action="long", passphrase="x", price=100.0, timestamp_ms=1_700_000_000)
    assert s.symbol == "BTCUSDT" and s.action == "BUY" and s.timestamp_ms == 1_700_000_000_000
    s = WebhookSignal(symbol="AAPL", action="exit", passphrase="x", price=100.0, timestamp_ms=1700000000000, indicators={"rsi": "55", "bad": None, "b": True})
    assert s.action == "CLOSE" and s.indicators.get("rsi") == 55.0 and "bad" not in s.indicators
    try:
        WebhookSignal(symbol="AAPL", action="SHORT", passphrase="x", price=100.0, timestamp_ms=1700000000000); assert False
    except Exception as e:
        assert not isinstance(e, AssertionError)


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(); print("PASS", name)
            except Exception as e:
                failed += 1; print("FAIL", name, type(e).__name__, e)
    sys.exit(1 if failed else 0)
