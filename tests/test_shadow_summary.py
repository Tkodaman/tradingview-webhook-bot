"""Gölge özet istatistiği testleri (düz assert): python tests/test_shadow_summary.py"""
import os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ.setdefault("USE_POSTGRES", "false")

from routers import analytics_router as AR


def arch(sym, closed, pct, win, mkt="CRYPTO"):
    """Canlı arşiv satırı biçimi: pnl_pct BRÜT, is_win tutarsız (brüt>=0)."""
    return {"archive_id": f"ARCHIVE-{mkt}-{sym}-1", "symbol": sym, "market_group": mkt, "pnl_pct": pct, "pnl_amount": pct,
            "is_win": win, "closed_at": f"{closed} UTC"}


def mem(sym, ts, pct, win):
    return {"trade_id": f"SHADOW-{sym}-9", "symbol": sym, "pnl_pct": pct, "pnl_amount": pct, "is_win": win, "timestamp": ts}


def test_same_symbol_many_closes_are_not_collapsed():
    """Canlı hata: arşivde trade_id/timestamp yok -> anahtar 'SEMBOL_None', 621 kayıt 187'ye düşüyordu."""
    a = [arch("INJUSDT", f"2026-10-16 2{i}:10:37", 0.1, False) for i in range(3)]
    assert len(AR.merge_shadow_trades(a, [])) == 3


def test_memory_copy_of_archived_close_is_not_double_counted():
    a = [arch("INJUSDT", "2026-10-16 22:10:59", 0.35, False)]
    m = [mem("INJUSDT", "2026-10-16 22:11:02", 0.35, False),          # dakika sınırının öbür yanı: yine aynı kapanış
         mem("OLDUSDT", "2026-10-10 10:00:00", 1.0, True)]
    t = AR.merge_shadow_trades(a, m)
    assert len(t) == 2 and {x["symbol"] for x in t} == {"INJUSDT", "OLDUSDT"}, [x["symbol"] for x in t]
    assert [x["symbol"] for x in t] == ["OLDUSDT", "INJUSDT"] and t[-1]["is_shadow"], "kronolojik"


def test_summary_counts_net_wins_not_flags():
    """Arşivdeki is_win'e güvenilmez: brüt +%0.2 'kazanç' işaretli kripto işlemi maliyet (%0.4) sonrası ZARARDIR;
    zararla kapanıp is_win=True işaretli satır da kazanç sayılmaz. Eski kod ('is_win or brüt>0') burada 3/4 kazanç derdi."""
    a = [arch("A1USDT", "2026-10-16 10:00:00", 0.2, True), arch("A2USDT", "2026-10-16 11:00:00", -0.1, True),
         arch("A3USDT", "2026-10-16 12:00:00", 1.0, True), arch("NV", "2026-10-16 15:00:00", 0.3, False, "NASDAQ")]
    s = AR.summarize_shadow(AR.merge_shadow_trades(a, []))
    assert s["total_trades"] == 4 and s["win_count"] == 2, s           # A3 (1.0-0.4) ve NV (0.3-0.1)
    assert abs(s["avg_pnl_pct"] - round(((0.2 - 0.4) + (-0.1 - 0.4) + (1.0 - 0.4) + (0.3 - 0.1)) / 4, 3)) < 1e-9, s
    assert AR.summarize_shadow([])["success_index"] == 50.0


def test_market_inferred_for_memory_rows():
    assert AR._market_of({"symbol": "LINK_TRY"}) == "CRYPTO"
    assert AR._market_of({"symbol": "THYAO.IS"}) == "BIST"
    assert AR._market_of({"symbol": "NVDA"}) == "NASDAQ"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
