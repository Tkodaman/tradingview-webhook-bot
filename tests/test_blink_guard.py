from types import SimpleNamespace as NS
from services.engine.blink_guard import blink_adopt_blocked


def _mgr(hist=None, recent=False):
    return NS(trade_history=hist or [], _recently_closed=lambda s: recent)


def test_crypto_never_adopted():
    assert blink_adopt_blocked({"asset_class": "crypto"}, "alpaca_BCHUSD", "BCHUSD", _mgr())


def test_closed_pos_id_not_resurrected():
    m = _mgr([{"pos_id": "alpaca_AAPL", "reason": "CLOSED_SL"}])
    assert blink_adopt_blocked({"asset_class": "us_equity"}, "alpaca_AAPL", "AAPL", m)


def test_partial_close_does_not_block():
    m = _mgr([{"pos_id": "alpaca_AAPL", "reason": "PARTIAL_TP"}])
    assert not blink_adopt_blocked({"asset_class": "us_equity"}, "alpaca_AAPL", "AAPL", m)


def test_recently_closed_blocks():
    assert blink_adopt_blocked({"asset_class": "us_equity"}, "alpaca_MSFT", "MSFT", _mgr(recent=True))


def test_fresh_stock_adopted():
    assert not blink_adopt_blocked({"asset_class": "us_equity"}, "alpaca_NVDA", "NVDA", _mgr())


def test_recently_closed_error_is_safe():
    def boom(s):
        raise RuntimeError("x")
    m = NS(trade_history=[], _recently_closed=boom)
    assert not blink_adopt_blocked({"asset_class": "us_equity"}, "alpaca_NVDA", "NVDA", m)
