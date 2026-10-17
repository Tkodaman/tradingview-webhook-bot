"""TradingView istemcisi dayanıklılık testi (düz assert): python tests/test_tv_client_resilience.py"""
import concurrent.futures as cf
import os, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"

from services.data_ingestion.tradingview_live_client import _settle


def test_one_failing_market_does_not_drop_the_others():
    def boom():
        raise ValueError("Expecting value: line 1 column 1 (char 0)")

    def slow():
        time.sleep(0.4)
        return "geç"

    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        f_bad, f_ok, f_slow = ex.submit(boom), ex.submit(lambda: "tamam"), ex.submit(slow)
        us = _settle(f_bad, "US")
        tr = _settle(f_ok, "BIST")
        cr = _settle(f_slow, "CRYPTO", timeout=0.05)          # zaman aşımı: None, ama istisna dışarı sızmaz
    assert us is None and tr == "tamam" and cr is None


if __name__ == "__main__":
    test_one_failing_market_does_not_drop_the_others(); print("ok")
