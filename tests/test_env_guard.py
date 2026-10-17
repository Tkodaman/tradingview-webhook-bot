"""VPS .env bekçisi testleri (düz assert): python tests/test_env_guard.py"""
import importlib.util
import os
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("env_guard", os.path.join(ROOT, "tools", "env_guard.py"))
G = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(G)

GOLD = "DATABASE_URL=postgresql://real\nCLAUDE_API_KEYS=k1,k2\nPANEL_USER=admin\nPANEL_PASSWORD=pw\n"


def mk(d, env_text):
    e, g = os.path.join(d, ".env"), os.path.join(d, "gold.txt")
    open(e, "w", encoding="utf-8").write(env_text)
    open(g, "w", encoding="utf-8").write(GOLD)
    return e, g


def test_overwritten_env_is_repaired_and_other_keys_untouched():
    d = tempfile.mkdtemp()
    e, g = mk(d, "TRADING_MODE=PAPER\nDATABASE_URL=postgresql://WRONG\nGEMINI_MODEL_NAME=flash\nANTHROPIC_BASE_URL=http://x\n")
    fixed = G.repair(e, g, now=1.0)
    assert set(fixed) == {"DATABASE_URL", "CLAUDE_API_KEYS", "PANEL_USER", "PANEL_PASSWORD"}, fixed
    env = G.parse(e)
    assert env["DATABASE_URL"] == "postgresql://real" and env["CLAUDE_API_KEYS"] == "k1,k2" and env["PANEL_PASSWORD"] == "pw"
    assert env["TRADING_MODE"] == "PAPER" and env["GEMINI_MODEL_NAME"] == "flash" and env["ANTHROPIC_BASE_URL"] == "http://x", "korunmayan anahtarlar aynen"
    assert any(f.startswith("env_ezilmis_") for f in os.listdir(d)), "onarımdan önce yedek alınır"
    assert G.repair(e, g, now=2.0) == [], "ikinci tur: sorun yok, değişiklik yok"


def test_healthy_env_and_intentional_rotation_not_touched():
    d = tempfile.mkdtemp()
    ok = "DATABASE_URL=postgresql://real\nCLAUDE_API_KEYS=NEW_ROTATED\nPANEL_USER=admin2\nPANEL_PASSWORD=pw2\nOTHER=1\n"
    e, g = mk(d, ok)
    assert G.repair(e, g) == [], "anahtar yenileme (değer değişti, silinmedi) geri alınmaz; yalnız DATABASE_URL farkı onarılır"
    assert open(e, encoding="utf-8").read() == ok
    assert not any(f.startswith("env_ezilmis_") for f in os.listdir(d)), "sorun yoksa yedek/yazma yok"


def test_missing_gold_key_cannot_be_invented_and_empty_value_counts_as_missing():
    d = tempfile.mkdtemp()
    e, g = mk(d, "CLAUDE_API_KEYS=\nPANEL_USER=admin\nPANEL_PASSWORD=pw\nDATABASE_URL=postgresql://real\n")
    assert G.repair(e, g) == ["CLAUDE_API_KEYS"] and G.parse(e)["CLAUDE_API_KEYS"] == "k1,k2"
    open(g, "w", encoding="utf-8").write("PANEL_USER=admin\n")        # altın dosyada DATABASE_URL yok -> dokunulmaz
    open(e, "w", encoding="utf-8").write("DATABASE_URL=anything\nPANEL_USER=admin\n")
    assert G.repair(e, g) == [] and G.parse(e)["DATABASE_URL"] == "anything"


def test_init_gold_builds_protected_only_and_duplicates_collapse():
    d = tempfile.mkdtemp()
    e, g = os.path.join(d, ".env"), os.path.join(d, "gold.txt")
    open(e, "w", encoding="utf-8").write("TRADING_MODE=PAPER\nDATABASE_URL=u\nCLAUDE_API_KEYS=k\nPANEL_USER=a\nPANEL_PASSWORD=p\nSECRET_OTHER=zzz\n")
    assert set(G.init_gold(e, g)) == set(G.PROTECTED)
    txt = open(g, encoding="utf-8").read()
    assert "SECRET_OTHER" not in txt and "TRADING_MODE" not in txt
    open(e, "w", encoding="utf-8").write("DATABASE_URL=bad\nDATABASE_URL=bad2\n")
    G.repair(e, g)
    assert open(e, encoding="utf-8").read().count("DATABASE_URL=") == 1, "mükerrer bozuk satır tekilleşir"


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn()
            print("OK", n)
