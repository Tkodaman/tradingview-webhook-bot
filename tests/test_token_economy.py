"""Jeton ekonomisi testleri (düz assert): python tests/test_token_economy.py"""
import os, sys, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["USE_POSTGRES"] = "false"
from services.ai import token_economy as T


def secs():
    return [T.section("çekirdek", "Kasa 100$. Pozisyon yok.", always=True),
            T.section("kâr", "KÂR ŞELALESİ: brüt -0,27 maliyet -0,35 " * 20, keywords=("kâr", "kar", "zarar", "maliyet")),
            T.section("yükselenler", "Son 2 saat: SOLUSDT +3% elendi: RSI " * 20, keywords=("yüksel", "elen", "fırsat"))]


def test_irrelevant_sections_dropped_and_savings_counted():
    txt, m = T.select_context(secs(), "merhaba nasılsın", 1200)
    assert m["kept"] == ["çekirdek"] and set(m["dropped"]) == {"kâr", "yükselenler"} and m["saved_tokens"] > 0
    txt, m = T.select_context(secs(), "neden kâr yok, maliyet mi?", 1200)
    assert "kâr" in m["kept"] and "yükselenler" not in m["kept"], m


def test_short_keyword_needs_whole_word_and_symbol_match():
    _, m = T.select_context(secs(), "karar izini göster", 1200)
    assert "kâr" not in m["kept"], "kar != karar"
    _, m = T.select_context(secs(), "SOLUSDT ne durumda", 1200)
    assert "yükselenler" in m["kept"], "bölüm metnindeki sembol eşleşmesi"


def test_budget_trims_by_whole_lines():
    big = [T.section("çekirdek", "x", always=True), T.section("kâr", "\n".join(["kâr satırı %d maliyet" % i for i in range(400)]), keywords=("kâr",))]
    txt, m = T.select_context(big, "kâr", 200)
    assert m["tokens"] <= 200 and "kırpıldı" in txt and m["kept"][-1] == "kâr*"


def test_cache_hit_skips_billing_and_errors_not_cached():
    msgs = [{"role": "user", "content": "soru-%f" % os.getpid()}]
    assert T.cache_get(msgs, 100) is None
    T.cache_put(msgs, 100, "yanıt")
    assert T.cache_get(msgs, 100) == "yanıt"
    assert T.cache_get(msgs, 100, now=__import__("time").time() + T.CACHE_TTL_S + 5) is None, "süre dolunca yeniden sorulur"
    T.cache_put(msgs, 101, "[CLAUDE_ERROR] x")
    assert T.cache_get(msgs, 101) is None


def test_meter_counts_per_caller():
    T.USAGE_PATH = os.path.join(tempfile.mkdtemp(), "u.json")
    T.meter([{"role": "user", "content": "a" * 350}], "b" * 35, caller="test.mod")
    T.meter([{"role": "user", "content": "a" * 350}], "b" * 35, cached=True, caller="test.mod")
    r = T.report()["callers"]["test.mod"]
    assert r["calls"] == 2 and r["cached"] == 1 and r["in_tokens"] == 100 and r["out_tokens"] == 10


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for f in fns:
        f(); print("OK", f.__name__)
    print(f"{len(fns)} test geçti")
