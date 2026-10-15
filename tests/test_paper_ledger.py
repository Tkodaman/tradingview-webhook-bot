"""PAPER kripto defteri: kota/bütçe yalnız kâğıt pozisyonlarını sayar; gerçek Binance bakiyesi kâğıt bütçeyi tüketmez.
python tests/test_paper_ledger.py"""
import os, sys
from types import SimpleNamespace as NS
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.config import settings

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


real_cr = NS(market="CRYPTO", is_paper=False, symbol="NEARTRY")
paper_cr = NS(market="CRYPTO", is_paper=True, symbol="BTCUSDT")
stock = NS(market="NASDAQ", is_paper=False, symbol="AAPL")

saved = settings.trading_mode
try:
    settings.trading_mode = "PAPER"
    ok("PAPER: gerçek kripto kâğıt defterinde SAYILMAZ", not settings.in_ledger(real_cr))
    ok("PAPER: kâğıt kripto sayılır", settings.in_ledger(paper_cr))
    ok("PAPER: hisse her zaman sayılır", settings.in_ledger(stock))

    settings.trading_mode = "LIVE"
    ok("LIVE: gerçek kripto sayılır", settings.in_ledger(real_cr))
    ok("LIVE: kâğıt kripto (eski kayıt) sayılmaz", not settings.in_ledger(paper_cr))
finally:
    settings.trading_mode = saved

print(f"\nTAMAM: {n} kontrol geçti")
