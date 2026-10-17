"""Gölge giriş seans kapısı testleri (düz assert): python tests/test_shadow_session_gate.py"""
import os, sys, types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"

from services.market_feed import live_stream as LS


def _try(symbol, session, market="NASDAQ"):
    logs = []
    real_v, real_l = LS.market_hours_validator, LS.logger
    LS.market_hours_validator = types.SimpleNamespace(
        is_market_open=lambda s, **kw: (True, "", {"session": session}), get_market_type=lambda s: market)
    LS.logger = types.SimpleNamespace(info=lambda m: logs.append(m), warning=lambda m: logs.append(m), error=lambda m: logs.append(m))
    try:
        # fiyat verilmez ve tick yok: kapıyı geçse bile pozisyon AÇILMAZ (durum dosyası kirlenmez)
        res = LS.live_trade_manager.open_shadow_position(symbol, entry_price_override=0.0, market=market)
    finally:
        LS.market_hours_validator, LS.logger = real_v, real_l
    return res, logs


def test_nasdaq_pre_and_post_market_rejected_for_shadow():
    for sess in ("PRE_MARKET", "POST_MARKET"):
        res, logs = _try("NVDA", sess)
        assert res is None and any("ön/sonra seansında" in m for m in logs), (sess, logs)


def test_regular_session_and_crypto_pass_the_session_gate():
    res, logs = _try("NVDA", "REGULAR")
    assert not any("ön/sonra seansında" in m for m in logs), logs
    res, logs = _try("BTCUSDT", "REGULAR", market="CRYPTO")
    assert not any("ön/sonra seansında" in m for m in logs), logs


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
