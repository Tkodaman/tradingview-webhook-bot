"""Elle alınan pozisyon danışmanı testleri (düz assert): python tests/test_adoption_advisory.py"""
import logging, os, sys, types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
m = types.ModuleType("core.logger"); m.logger = logging.getLogger("t"); sys.modules["core.logger"] = m

from services.engine import adoption_advisory as A


def test_twin_symbol():
    assert A.twin_usdt("LINK_TRY") == "LINKUSDT"
    assert A.twin_usdt("BCHTRY") == "BCHUSDT"
    assert A.twin_usdt("ETHUSDT") == "ETHUSDT"


def test_link_try_case_warns_with_bot_knowledge():
    """16 Ekim LINK_TRY: bot ikizi karantinada tutuyordu ve rejim çöküşteydi -> iki uyarı."""
    mem = {"is_safe": False, "reason": "24 Saatlik Toksik Karantina (4 ardışık stop). Kalan bekleme: 16.9 sa."}
    w = A.collect_warnings({"regime": "PANIC_CRASH", "stance": "DEFENSE"}, mem, (False, ""))
    assert len(w) == 2 and "Toksik Karantina" in w[0] and "PANIC_CRASH" in w[1], w
    msg = A.format_message("LINK_TRY", 624.7, 593.47, w)
    assert "ELLE ALIM UYARISI" in msg and "LINK_TRY" in msg and "kararı sizin" in msg


def test_clean_asset_is_silent():
    assert A.collect_warnings({"regime": "TRENDING_BULL", "stance": "ATTACK"}, {"is_safe": True, "reason": "x"}, (False, "")) == []


def test_defense_stance_and_breaker():
    w = A.collect_warnings({"regime": "SIDEWAYS", "stance": "GUARD"}, None, (True, "SEMBOL TOKSİK KARANTİNA (BCHUSDT): 3 saat kaldı"))
    assert len(w) == 2 and "Kayıp sigortası" in w[0] and "GUARD" in w[1], w


def test_advise_never_raises_and_sends_only_when_needed():
    sent = []
    A._gather = lambda s: ({"regime": "TRENDING_BULL", "stance": "ATTACK"}, None, (False, ""))
    assert A.advise_adoption("OP_TRY", 6.8, 6.5) == []
    A._gather = lambda s: ({"regime": "PANIC_CRASH", "stance": "DEFENSE"}, None, (False, ""))
    import services.engine.telegram_notifier as T
    T.send_telegram_alert_throttled = lambda msg, key, cd: sent.append((key, msg))
    w = A.advise_adoption("LINK_TRY", 624.7, 593.47)
    import time; time.sleep(0.2)
    assert w and sent and sent[0][0] == "ADOPT_WARN_LINKUSDT", sent
    def boom(s): raise RuntimeError("x")
    A._gather = boom
    assert A.advise_adoption("X_TRY", 1, 1) == []


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
