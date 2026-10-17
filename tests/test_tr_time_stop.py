"""Gerçek TR güvenlik zaman stopu testleri (düz assert): python tests/test_tr_time_stop.py"""
import os, sys
from types import SimpleNamespace as NS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"

from services.market_feed import live_stream as LS

H = 60.0


def pos(**kw):
    d = dict(id="binance_tr_1_DYDX_TRY", status="OPEN", side="BUY", is_paper=False, is_binance_tr=True, tr_live=False,
             entry_price=100.0, target_profit_price=105.0, stop_loss_price=97.0, highest_price_seen=100.5,
             trailing_stop_activated=False, partial_profit_taken=False)
    d.update(kw)
    return NS(**d)


def test_fires_when_old_and_thesis_not_working():
    r = LS.real_time_stop_reason(pos(), 99.0, 73 * H, 72.0)
    assert r and "73 sa" in r and "kâr kilidi yok" in r, r
    assert LS.real_time_stop_reason(pos(), 99.0, 72 * H, 72.0), "tam eşikte tetiklenir"


def test_not_before_deadline_or_when_disabled_or_unmeasured():
    assert LS.real_time_stop_reason(pos(), 99.0, 71 * H, 72.0) is None
    assert LS.real_time_stop_reason(pos(), 99.0, 500 * H, 0.0) is None, "0 = kapalı"
    assert LS.real_time_stop_reason(pos(), 99.0, 0.0, 72.0) is None, "yaş okunamadı (0): satılmaz"
    assert LS.real_time_stop_reason(pos(target_profit_price=0.0), 99.0, 100 * H, 72.0) is None, "hedef yok: ölçülemez"
    assert LS.real_time_stop_reason(pos(), 0.0, 100 * H, 72.0) is None, "fiyat yok"


def test_healthy_or_profit_locked_positions_untouched():
    assert LS.real_time_stop_reason(pos(trailing_stop_activated=True), 99.0, 100 * H, 72.0) is None
    assert LS.real_time_stop_reason(pos(partial_profit_taken=True), 99.0, 100 * H, 72.0) is None
    assert LS.real_time_stop_reason(pos(stop_loss_price=100.5), 101.0, 100 * H, 72.0) is None, "kâr kilidi (SL girişin üstünde)"
    assert LS.real_time_stop_reason(pos(highest_price_seen=101.5), 100.2, 100 * H, 72.0) is None, "zirve hedefe yolun %30'una vardı"


def test_scope_real_binance_tr_only():
    assert LS.real_time_stop_reason(pos(is_paper=True), 99.0, 100 * H, 72.0) is None, "kâğıt"
    assert LS.real_time_stop_reason(pos(id="SHADOW_X", is_binance_tr=False, tr_live=False), 99.0, 100 * H, 72.0) is None
    assert LS.real_time_stop_reason(pos(status="CLOSED"), 99.0, 100 * H, 72.0) is None
    assert LS.real_time_stop_reason(pos(side="SELL"), 99.0, 100 * H, 72.0) is None
    assert LS.real_time_stop_reason(pos(is_binance_tr=False, tr_live=True), 99.0, 100 * H, 72.0), "botun tr_live girişi kapsanır"


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f(); print("OK", n)
