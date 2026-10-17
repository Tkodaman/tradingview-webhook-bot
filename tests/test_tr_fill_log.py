"""TR dolum gözlem kaydı testi (düz assert): python tests/test_tr_fill_log.py"""
import json, os, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PASSPHRASE", "test-pass")
os.environ["USE_POSTGRES"] = "false"

from services.broker.binance_bridge import append_fill_log


def test_writes_raw_and_swallows_errors():
    d = tempfile.mkdtemp()
    p = os.path.join(d, "f.jsonl")
    append_fill_log("DYDX_TRY", "SELL", {"status": "FILLED", "executed_qty": 1.0, "executed_quote": 6.0, "raw": {"fee": "0.009", "feeCoin": "TRY"}}, path=p)
    row = json.loads(open(p, encoding="utf-8").read().splitlines()[0])
    assert row["symbol"] == "DYDX_TRY" and row["raw"]["fee"] == "0.009"
    append_fill_log("X", "BUY", {}, path=os.path.join(d, "yok", "f.jsonl"))   # klasör yok: hata yutulur, emri bozmaz


if __name__ == "__main__":
    test_writes_raw_and_swallows_errors(); print("ok")
