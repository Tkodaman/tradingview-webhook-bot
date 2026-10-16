"""Zaman stopu kapsamı testleri (düz assert): python tests/test_time_stop_scope.py"""
import logging, os, sys, types
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"

from services.market_feed import live_stream as LS


def pos(**kw):
    d = dict(status="OPEN", is_paper=True, tr_live=False, is_binance_tr=False, source="OTONOM", is_manual=False)
    d.update(kw)
    return NS(**d)


def test_only_autonomous_paper_ledger_is_eligible():
    assert LS._time_stop_eligible(pos())
    assert not LS._time_stop_eligible(pos(status="SHADOW_OPEN")), "gölge arenanın kendi 24 sa kuralı var"
    assert not LS._time_stop_eligible(pos(is_paper=False)), "gerçek para"
    assert not LS._time_stop_eligible(pos(is_paper=False, tr_live=True))
    assert not LS._time_stop_eligible(pos(is_binance_tr=True)), "sahiplenilen/elle alınan TR"
    assert not LS._time_stop_eligible(pos(source="BINANCE_TR_SYNC"))
    assert not LS._time_stop_eligible(pos(source="MANUEL"))
    assert not LS._time_stop_eligible(pos(is_manual=True))


def test_age_reads_both_opened_at_formats():
    """Eski kod '%Y-%m-%d %H:%M:%S' bekliyordu; gerçek kayıtlar ISO ('...+00:00') -> ValueError, blok hiç çalışmıyordu."""
    t = datetime.now(timezone.utc) - timedelta(hours=7)
    iso = NS(opened_at=t.isoformat())
    short = NS(opened_at=t.strftime("%Y-%m-%d %H:%M UTC"))
    assert 410 <= LS._shadow_age_min(iso) <= 430 and 410 <= LS._shadow_age_min(short) <= 430


def test_ml_predict_shape_matches_unpacking():
    from services.trainer.ml_signal_predictor import ml_predictor
    r = ml_predictor.predict("X", {})
    assert len(r) == 3 and 0.0 <= float(r[0]) <= 1.0, r


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
