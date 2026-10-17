"""Bilgi Merkezi testleri (düz assert): python tests/test_knowledge_hub.py"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"
os.environ["FEED_HEALTH_NO_THREAD"] = "1"

from services.engine import knowledge_hub as K


def test_concepts_come_from_real_docstrings():
    cs = K.concepts()
    assert len(cs) == len(K.CONCEPTS), [r for r, _, _ in K.CONCEPTS if not K.docstring(r)]
    sa = next(c for c in cs if c["id"] == "scale_arms")
    assert "YENİDEN OYNATIR" in sa["body"], "metin modülün kendi açıklamasından gelir"


def test_setting_comments_inline_and_block():
    p = os.path.join(tempfile.mkdtemp(), "cfg.py")
    open(p, "w", encoding="utf-8").write("class S:\n    # blok açıklama\n    a: bool = True\n    b: float = 1.5   # satır açıklaması\n    c: int = 3\n")
    com = K.setting_comments(p)
    assert com == {"a": "blok açıklama", "b": "satır açıklaması", "c": ""}, com


def test_settings_view_has_live_values_and_snapshot_runs():
    rows = {r["name"]: r for r in K.settings_view()}
    assert rows["tr_maker_entry"]["value"] is False, "maker varsayılan KAPALI (gerçek para teyidi bekler)"
    assert "LIMIT_MAKER" in rows["tr_maker_entry"]["note"]
    s = K.snapshot()
    assert set(s) == {"live", "settings", "concepts"} and s["live"].get("trading_mode")


if __name__ == "__main__":
    fails = 0
    for k, v in list(globals().items()):
        if k.startswith("test_") and callable(v):
            try:
                v()
                print("OK  ", k)
            except AssertionError as e:
                fails += 1
                print("FAIL", k, e)
    print("hata:", fails)
    sys.exit(1 if fails else 0)
