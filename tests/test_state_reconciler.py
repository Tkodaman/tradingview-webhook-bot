import sys
import types
from types import SimpleNamespace as NS

import pytest


@pytest.fixture(autouse=True)
def _drop_module():
    yield
    sys.modules.pop("services.engine.state_reconciler", None)   # sahte bağımlılıklarla yüklenen kopya sonraki testlere sızmasın


def _load(monkeypatch, raw, local):
    fake_factory = types.ModuleType("services.broker.factory")
    fake_factory.get_broker = lambda *_: None
    monkeypatch.setitem(sys.modules, "services.broker.factory", fake_factory)
    ltm = NS(positions=local, is_paused=False, pause_reason="", auto_resume_reconciler=True)
    fake_ls = types.ModuleType("services.market_feed.live_stream")
    fake_ls.live_trade_manager = ltm
    monkeypatch.setitem(sys.modules, "services.market_feed.live_stream", fake_ls)
    sys.modules.pop("services.engine.state_reconciler", None)
    import services.engine.state_reconciler as sr
    monkeypatch.setattr(sr.settings, "trading_mode", "PAPER", raising=False)
    broker = NS(api=object(), get_open_positions=lambda: raw, get_account_balance=lambda: 5000.0)
    r = sr.StateReconciler()
    r.broker = broker
    return sr, r, ltm


def _pos(sym, market="NASDAQ"):
    return NS(status="OPEN", market=market, id=f"x_{sym}", symbol=sym)


def test_alpaca_crypto_does_not_pause(monkeypatch):
    raw = [{"symbol": "BCHUSD", "asset_class": "crypto"}, {"symbol": "LTCUSD", "asset_class": "crypto"}]
    _, r, ltm = _load(monkeypatch, raw, {})
    r.reconcile()
    assert ltm.is_paused is False


def test_missing_stock_still_pauses(monkeypatch):
    _, r, ltm = _load(monkeypatch, [{"symbol": "AAPL", "asset_class": "us_equity"}], {})
    r.reconcile()
    assert ltm.is_paused is True and "AAPL" in ltm.pause_reason


def test_matching_stock_resumes(monkeypatch):
    _, r, ltm = _load(monkeypatch, [{"symbol": "AAPL", "asset_class": "us_equity"}, {"symbol": "BTCUSD", "asset_class": "crypto"}],
                      {"a": _pos("AAPL")})
    ltm.is_paused = True
    r.reconcile()
    assert ltm.is_paused is False


def test_crypto_fallback_without_asset_class(monkeypatch):
    sr, _, _ = _load(monkeypatch, [], {})
    assert sr._is_crypto_position({"symbol": "BTC/USD"})
    assert sr._is_crypto_position({"symbol": "RENDERUSD"})
    assert not sr._is_crypto_position({"symbol": "AAPL"})
