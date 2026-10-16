"""Tek kaynak gece kilidi = eski iki kuralın birleşimi (davranış korunur) + log kısıcı (python tests/test_session_guards.py)"""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
os.environ["USE_POSTGRES"] = "false"

from services.risk_engine import session_guards as G
from core.markets import classify_market

n = 0


def ok(name, cond, extra=""):
    global n
    assert cond, f"FAIL: {name} {extra}"
    n += 1
    print("  ✓", name)


OLD_ROUTER_MAJORS = {"BTCUSDT", "ETHUSDT", "BTC", "ETH", "BTCTRY", "ETHTRY"}


def old_router(sym, is_crypto, vol, h):          # order_router eski kuralı (birebir kopya)
    if is_crypto and 2 <= h < 5:
        if sym not in OLD_ROUTER_MAJORS:
            return "NOCTURNAL_FLASH_CRASH_GUARD: 02:00-05:00 TRT Altcoin Gece Kilidi Aktif"
        if vol < 1.2:
            return "NOCTURNAL_LOW_VOLUME_TRAP"
    return None


def old_auto(sym, is_crypto, h):                 # auto_runner eski kuralı (birebir kopya)
    return (2 <= h < 5) and is_crypto and sym not in ["BTCUSDT", "ETHUSDT", "BTC", "ETH"]


syms = ["BTCUSDT", "ETHUSDT", "BTC", "ETH", "BTCTRY", "ETHTRY", "BTC_TRY", "SOLUSDT", "OP_TRY", "AAPL"]
mismatch = []
for h in range(24):
    for s in syms:
        for crypto in (classify_market(s) == "CRYPTO",):        # order_router piyasayı sembolden sınıflandırır (gerçek akış)
            for vol in (0.0, 0.5, 1.19, 1.2, 3.0):
                auto_crypto = s.endswith("USDT") or s in ["BTC", "ETH", "SOL", "BNB"]   # auto_runner'ın kendi tanımı
                router = old_router(s, crypto, vol, h)
                new_router = G.nocturnal_block(s, crypto, vol, h)
                # otomatik akış: auto_runner -> order_router; etkin karar = iki kontrolün birleşimi
                blocked_old = bool(router) or old_auto(s, auto_crypto, h)
                blocked_new = bool(new_router) or bool(G.nocturnal_block(s, auto_crypto, vol, h))
                if blocked_new != blocked_old or bool(new_router) != bool(router) or (router and new_router[0] != router):
                    mismatch.append((h, s, crypto, vol, new_router, router))
ok("ızgarada (24 saat x 10 sembol x 5 hacim, gerçek piyasa sınıflandırması) eski birleşimle BİREBİR aynı karar", not mismatch, mismatch[:5])
ok("ret kodları order_router'ın eski metinleri", G.nocturnal_block("SOLUSDT", True, 3, 3)[0].startswith("NOCTURNAL_FLASH_CRASH_GUARD"))
ok("gündüz engel yok", G.nocturnal_block("SOLUSDT", True, 0.1, 12) is None)

ok("kısıcı: ilk log yazılır", G.should_log("T", "X", 900, now=1000.0))
ok("kısıcı: 15 dk içinde tekrar yazılmaz", not G.should_log("T", "X", 900, now=1500.0))
ok("kısıcı: başka sembol bağımsız", G.should_log("T", "Y", 900, now=1500.0))
ok("kısıcı: süre dolunca yeniden yazılır", G.should_log("T", "X", 900, now=1901.0))


class L:
    def __init__(self):
        self.lines = []

    def warning(self, m):
        self.lines.append(m)


lg = L()
for i in range(100):
    G.warn_throttled(lg, "KARANTİNA", "PYTHUSDT", f"satır {i}")
ok("100 tekrar -> 1 log satırı", len(lg.lines) == 1, len(lg.lines))
print(f"\n{n} kontrol geçti.")
