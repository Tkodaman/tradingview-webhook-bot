"""Eski grup x rejim ayarı kalıcı ceza olmasın (düz assert): python tests/test_stale_group_adaptation.py"""
import os, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"

from routers import market_router as MR


def stamp(age_s):
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(time.time() - age_s))


def test_adaptation_freshness():
    assert MR._adaptation_fresh({"updated_at": stamp(600)}, time.time())
    assert not MR._adaptation_fresh({"updated_at": stamp(3 * 86400)}, time.time()), "3 günlük (14 Eki'den kalma) ayar uygulanmaz"
    assert not MR._adaptation_fresh({}, time.time()) and not MR._adaptation_fresh({"updated_at": "bozuk"}, time.time())
    assert not MR._adaptation_fresh({"updated_at": stamp(-3600)}, time.time()), "gelecek tarihli kayıt güvenilmez"


def test_boost_ignores_stale_group_penalty_but_keeps_fresh():
    for age, expected in ((3 * 86400, 0.0), (600, -2.0)):
        MR._darwin_weights_cache["data"] = {"regime_group_adaptations": {"NASDAQ": {"group_score_boost": -2.0, "updated_at": stamp(age)}}}
        MR._darwin_weights_cache["ts"] = time.time()
        assert MR._get_darwin_learned_boost("NVDA", "NASDAQ") == expected, age
    MR._darwin_weights_cache["data"] = {}


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
