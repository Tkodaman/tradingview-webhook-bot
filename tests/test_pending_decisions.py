"""Onay bekleyen kararlar testleri (düz assert): python tests/test_pending_decisions.py"""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"
os.environ["FEED_HEALTH_NO_THREAD"] = "1"

from services.engine import pending_decisions as PD

PD.PATH = os.path.join(tempfile.mkdtemp(), "pending_decisions.json")      # depodaki data/ kirlenmesin


def test_defaults_then_decide_is_recorded_not_executed():
    items = PD.list_items()
    assert {i["id"] for i in items} >= {"pm2_kill_timeout", "maker_orders"} and all(i["status"] == "BEKLİYOR" for i in items)
    assert not os.path.exists(PD.PATH), "yalnız okuma dosya oluşturmaz"
    it = PD.decide("maker_orders", "defer", "önce ücret ölçülsün", now=100.0)
    assert it["status"] == "ERTELENDİ" and it["history"][-1] == {"ts": 100, "action": "defer", "note": "önce ücret ölçülsün"}
    saved = json.load(open(PD.PATH, encoding="utf-8"))
    assert [i for i in saved["items"] if i["id"] == "maker_orders"][0]["status"] == "ERTELENDİ"
    PD.decide("pm2_kill_timeout", "approve")
    txt = PD.context_text()
    assert "pm2 kill_timeout" not in txt, "onaylanan bekleyenlerden çıkar"
    assert "[ERTELENDİ] Binance TR'de limit (maker) emir (GERÇEK PARA)" in txt
    PD.decide("pm2_kill_timeout", "reopen")
    assert "pm2 kill_timeout" in PD.context_text()


def test_invalid_inputs_rejected():
    for bad in (("yok", "approve"), ("maker_orders", "uygula")):
        try:
            PD.decide(*bad)
            raise AssertionError("ValueError bekleniyordu")
        except ValueError:
            pass


def test_endpoint_records_and_invalidates_cache():
    from routers import analytics_router as AR
    from services.engine import profit_insights as PI
    PI._cache["data"] = {"x": 1}
    out = AR.post_decision("claude_key_rotate", AR.DecisionRequest(action="reject", note="gerek yok"))
    assert out["item"]["status"] == "REDDEDİLDİ" and PI._cache["data"] is None
    try:
        AR.post_decision("claude_key_rotate", AR.DecisionRequest(action="sil"))
        raise AssertionError("400 bekleniyordu")
    except Exception as e:
        assert getattr(e, "status_code", None) == 400
    assert any(i["id"] == "claude_key_rotate" for i in AR.get_decisions()["items"])


def test_secret_in_note_is_scrubbed_and_applied_recorded():
    os.environ["PANEL_PASSWORD"] = "Gizli.1234"
    it = PD.decide("env_overwrite_source", "approve", "Gizli.1234")
    assert it["history"][-1]["note"] == "[gizlendi]", it["history"][-1]
    d = json.load(open(PD.PATH, encoding="utf-8"))
    d["items"][0].setdefault("history", []).append({"ts": 1, "action": "approve", "note": "x Gizli.1234"})
    json.dump(d, open(PD.PATH, "w", encoding="utf-8"))
    assert PD.scrub_history() == 1 and "Gizli" not in open(PD.PATH, encoding="utf-8").read()
    a = PD.mark_applied("pm2_kill_timeout", "kill_timeout 10 sn")
    assert a["status"] == "UYGULANDI" and a["applied"]["what"] == "kill_timeout 10 sn"
    assert "pm2 kill_timeout" not in PD.context_text(), "uygulanan bekleyenlerden çıkar"
    try:
        PD.decide("pm2_kill_timeout", "applied")
        raise AssertionError("panel 'uygulandı' diyemez")
    except ValueError:
        pass
    del os.environ["PANEL_PASSWORD"]


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("OK", n)
